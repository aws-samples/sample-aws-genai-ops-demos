#!/bin/bash
# EKS Self-Healing Agent (Agatha) - CDK deployment (macOS/Linux)
# Mirrors deploy-all.ps1.
#
# One stack: EksSelfHealingAgent-<region>. It creates a VPC, an EKS cluster with
# a PRIVATE API endpoint and a managed node group, an operator host reachable
# with Session Manager (kubectl must run inside the VPC), the agent image (CDK
# DockerImageAsset, built locally, so Docker must be running), an IRSA role with
# Bedrock InvokeModel on one model, and a Helm release of helm/agatha.
#
# Usage:
#   ./deploy-all.sh [--model-id <base model id>]
#   ./deploy-all.sh --destroy
# The model can also come from the MODEL_ID environment variable.
set -e  # Exit on error
export AWS_PAGER=""
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
cd "${SCRIPT_DIR}"
MODEL_ID="${MODEL_ID:-}"
DESTROY=false
while [[ $# -gt 0 ]]; do
    case $1 in
        --model-id) MODEL_ID="$2"; shift 2 ;;
        --destroy)  DESTROY=true; shift ;;
        *)
            echo "Unknown option: $1"
            echo "Usage: $0 [--model-id <id>] [--destroy]"
            exit 1
            ;;
    esac
done
echo -e "\033[0;36m=== EKS Self-Healing Agent (Agatha) Deployment (CDK) ===\033[0m"
# 1. Shared prerequisites FIRST (AWS CLI/creds/region, Bedrock, Node/CDK, Docker).
#    Destroy uses the imageTag escape hatch, so it does not need Docker.
echo -e "\n\033[0;33mRunning prerequisites check...\033[0m"
if [ "${DESTROY}" = true ]; then
    source "${REPO_ROOT}/shared/scripts/check-prerequisites.sh" \
        --required-service "bedrock" \
        --min-aws-cli-version "2.31.13" \
        --require-cdk
else
    source "${REPO_ROOT}/shared/scripts/check-prerequisites.sh" \
        --required-service "bedrock" \
        --min-aws-cli-version "2.31.13" \
        --require-cdk \
        --require-docker
fi
region="${AWS_REGION}"
account="${AWS_ACCOUNT_ID}"
stack_name="EksSelfHealingAgent-${region}"
get_output() {
    aws cloudformation describe-stacks \
        --stack-name "${stack_name}" \
        --region "${region}" \
        --query "Stacks[0].Outputs[?OutputKey=='$1'].OutputValue" \
        --output text 2>/dev/null || true
}
# 2. Teardown path. The stack creates everything, so no inputs are needed.
#    Removes the Helm release, the cluster, the VPC, the IAM role and the image
#    reference. No direct cdk invocation.
if [ "${DESTROY}" = true ]; then
    echo -e "\n\033[0;33mDestroying ${stack_name} (account: ${account})\033[0m"
    "${REPO_ROOT}/shared/scripts/deploy-cdk.sh" \
        --cdk-directory "infrastructure/cdk" \
        --stack-name "${stack_name}" \
        --destroy \
        --skip-bootstrap \
        --cdk-context "imageTag=destroy"
    # The CDK kubectl provider Lambdas create their own log groups at runtime, so
    # CloudFormation does not delete them. Remove them so teardown leaves no orphans.
    # Log groups are regional and the stack name is per region, so this prefix only
    # matches this demo's Lambdas in this region.
    log_prefix="/aws/lambda/EksSelfHealingAgent-"
    for lg in $(aws logs describe-log-groups --region "${region}" \
            --log-group-name-prefix "${log_prefix}" \
            --query "logGroups[].logGroupName" --output text 2>/dev/null); do
        echo "  Deleting log group ${lg}"
        aws logs delete-log-group --region "${region}" --log-group-name "${lg}" || true
    done
    echo -e "\n\033[0;32mTeardown complete. The agent image stays in the shared CDK bootstrap asset repository.\033[0m"
    exit 0
fi
CONTEXT_ARGS=()
[ -z "${MODEL_ID}" ] || CONTEXT_ARGS+=(--cdk-context "bedrockBaseModelId=${MODEL_ID}")
echo -e "\n\033[0;33mDeploying ${stack_name} (account: ${account}). Creating the EKS cluster takes about 20 to 30 minutes.\033[0m"
# 3. Deploy through the shared CDK script (it owns bootstrap + deploy). Single
#    stack, so no --skip-bootstrap.
"${REPO_ROOT}/shared/scripts/deploy-cdk.sh" \
    --cdk-directory "infrastructure/cdk" \
    --stack-name "${stack_name}" \
    "${CONTEXT_ARGS[@]}"
if [ $? -ne 0 ]; then
    echo -e "\033[0;31mCDK deployment failed\033[0m"
    exit 1
fi
# 4. Read back CfnOutputs (no --outputs-file, no jq).
cluster_name="$(get_output ClusterName)"
operator_id="$(get_output OperatorHostId)"
agent_role_arn="$(get_output AgentRoleArn)"
model_id_out="$(get_output BedrockModelId)"
image_uri="$(get_output ImageUri)"
echo -e "\n\033[0;32m========================================\033[0m"
echo -e "\033[0;32m  Deployment Complete!\033[0m"
echo -e "\033[0;32m========================================\033[0m"
echo -e "\033[0;36m  Region:        ${region}\033[0m"
echo -e "\033[0;36m  Cluster:       ${cluster_name} (private API endpoint)\033[0m"
echo -e "\033[0;36m  Operator host: ${operator_id}\033[0m"
echo -e "\033[0;36m  Agent role:    ${agent_role_arn}\033[0m"
echo -e "\033[0;36m  Bedrock model: ${model_id_out}\033[0m"
echo -e "\033[0;36m  Image:         ${image_uri}\033[0m"
echo -e "\n\033[0;33mThe API endpoint is private. Run kubectl from the operator host:\033[0m"
echo "  aws ssm start-session --target ${operator_id} --region ${region}"
echo "  aws eks update-kubeconfig --name ${cluster_name} --region ${region}   # on the host"
echo "  kubectl get pods -l app=agatha"
echo "  kubectl logs -f deployment/agatha"
echo ""
echo -e "\033[0;90m  Next: see the README section 'Run the Demo'.\033[0m"
echo -e "\033[0;90m  Teardown: ./deploy-all.sh --destroy\033[0m"
