#!/bin/bash
# Removes everything deploy-all.sh created, Agent Space included (a demo that cannot be
# destroyed fails validation). Order: the Lab (CloudFront takes a few minutes), the orders
# workload (the global table goes with its replica in the recovery Region; the secret replica
# is removed first, since Secrets Manager refuses to delete a primary that still has replicas),
# the run-time Lambda log groups, then the Agent Space in its own region (the registered skill
# goes with it). Each stack goes through the shared deploy-cdk script.
#
# Portable to macOS: bash 3.2, BSD tools.
#
# Usage: ./destroy-all.sh [--recovery-region <region>] [--project-name resilience-review]
#
# --recovery-region: only needed when the deploy used --recovery-region AND the orders stack is
# already gone (a re-run after a partial teardown). The app synthesizes every stack on each
# call, and for a primary Region with no default recovery Region the synth needs the value.

set -e
cd "$(dirname "$0")"

PROJECT_NAME="resilience-review"
RECOVERY_REGION_OVERRIDE=""
while [ $# -gt 0 ]; do
    case $1 in
        --recovery-region) RECOVERY_REGION_OVERRIDE="$2"; shift 2 ;;
        --project-name) PROJECT_NAME="$2"; shift 2 ;;
        *) echo "Unknown option: $1"; echo "Usage: $0 [--recovery-region <region>] [--project-name <name>]"; exit 1 ;;
    esac
done

GREEN='\033[0;32m'; YELLOW='\033[1;33m'; CYAN='\033[0;36m'; NC='\033[0m'

source ../../shared/scripts/check-prerequisites.sh --required-service devops-agent --min-aws-cli-version 2.34.64 --require-cdk
REGION="$AWS_REGION"
AGENT_REGION="$DEVOPS_AGENT_REGION"
export AWS_REGION="$REGION"
export AWS_DEFAULT_REGION="$REGION"
ORDERS_STACK="ResilienceReviewOrders-$REGION"
LAB_STACK="ResilienceReviewLab-$REGION"

stack_output_or_empty() {   # stack key
    local value
    value=$(aws cloudformation describe-stacks --stack-name "$1" --region "$REGION" \
        --query "Stacks[0].Outputs[?OutputKey=='$2'].OutputValue" --output text --no-cli-pager 2>/dev/null || echo "")
    if [ "$value" = "None" ]; then value=""; fi
    echo "$value"
}

# The recovery Region the workload was deployed with (an override may have chosen it): the
# app synthesizes with it, and the secret replica lives there. The orders stack's output wins;
# --recovery-region is the fallback once that stack is gone.
RECOVERY_REGION=$(stack_output_or_empty "$ORDERS_STACK" RecoveryRegion)
if [ -z "$RECOVERY_REGION" ]; then
    RECOVERY_REGION="$RECOVERY_REGION_OVERRIDE"
elif [ -n "$RECOVERY_REGION_OVERRIDE" ] && [ "$RECOVERY_REGION_OVERRIDE" != "$RECOVERY_REGION" ]; then
    echo -e "${YELLOW}  $ORDERS_STACK was deployed with recovery Region $RECOVERY_REGION: using it, not --recovery-region $RECOVERY_REGION_OVERRIDE.${NC}"
fi
SECRET_ARN=$(stack_output_or_empty "$ORDERS_STACK" SecretArn)
CONTEXT=(--cdk-context "projectName=$PROJECT_NAME" --cdk-context "devOpsAgentRegion=$AGENT_REGION")
if [ -n "$RECOVERY_REGION" ]; then CONTEXT+=(--cdk-context "recoveryRegion=$RECOVERY_REGION"); fi

echo ""
echo -e "${YELLOW}Destroying the resilience review demo in $REGION (recovery Region ${RECOVERY_REGION:-unknown}, Agent Space in $AGENT_REGION)...${NC}"
echo "  The orders table is deleted in both Regions with its point-in-time recovery history; about 15 minutes."

echo ""
echo -e "${CYAN}Removing $LAB_STACK...${NC}"
../../shared/scripts/deploy-cdk.sh --cdk-directory cdk --stack-name "$LAB_STACK" --destroy --skip-bootstrap "${CONTEXT[@]}"

if [ -n "$SECRET_ARN" ] && [ -n "$RECOVERY_REGION" ]; then
    REPLICAS=$(aws secretsmanager describe-secret --secret-id "$SECRET_ARN" --region "$REGION" \
        --query "ReplicationStatus[].Region" --output text --no-cli-pager 2>/dev/null || echo "")
    if [ -n "$REPLICAS" ] && [ "$REPLICAS" != "None" ]; then
        echo "  Removing the secret replica in $REPLICAS..."
        # shellcheck disable=SC2086  # one argument per Region
        aws secretsmanager remove-regions-from-replication --secret-id "$SECRET_ARN" --region "$REGION" \
            --remove-replica-regions $REPLICAS --no-cli-pager > /dev/null
    fi
fi

echo ""
echo -e "${CYAN}Removing $ORDERS_STACK...${NC}"
../../shared/scripts/deploy-cdk.sh --cdk-directory cdk --stack-name "$ORDERS_STACK" --destroy --skip-bootstrap "${CONTEXT[@]}"

echo ""
echo -e "${CYAN}Removing run-time log groups...${NC}"
# Log groups Lambda creates at run time (not stack resources): the Lab's two functions and the
# S3 auto-delete provider of the Lab stack. The orders function's log group is a stack resource.
LOG_GROUPS="/aws/lambda/$PROJECT_NAME-lab-engine /aws/lambda/$PROJECT_NAME-lab-api"
PROVIDER_GROUPS=$(aws logs describe-log-groups --log-group-name-prefix "/aws/lambda/$LAB_STACK-" --region "$REGION" \
    --query "logGroups[].logGroupName" --output text --no-cli-pager 2>/dev/null || echo "")
if [ "$PROVIDER_GROUPS" = "None" ]; then PROVIDER_GROUPS=""; fi
for NAME in $LOG_GROUPS $PROVIDER_GROUPS; do
    if aws logs delete-log-group --log-group-name "$NAME" --region "$REGION" --no-cli-pager > /dev/null 2>&1; then
        echo "  deleted $NAME"
    fi
done

echo ""
echo -e "${CYAN}Removing ResilienceReviewAgentSpace-$AGENT_REGION...${NC}"
AWS_REGION="$AGENT_REGION" ../../shared/scripts/deploy-cdk.sh --cdk-directory cdk --stack-name "ResilienceReviewAgentSpace-$AGENT_REGION" --destroy --skip-bootstrap "${CONTEXT[@]}"

echo ""
echo -e "${GREEN}========================================${NC}"
echo -e "${GREEN}  Teardown Complete${NC}"
echo -e "${GREEN}========================================${NC}"
echo -e "${CYAN}  Removed: the Lab, the orders workload (table and replica, secret and replica, VPC), the Agent Space and the skill in it.${NC}"
echo -e "${CYAN}  Not removed: the CDK bootstrap stack of $REGION (the recovery Region was never bootstrapped).${NC}"
