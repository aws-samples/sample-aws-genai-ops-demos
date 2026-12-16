#!/bin/bash
# Resilience review with AWS Ops Agent: one-command deployment.
#
#   1. Agent Space (AWS Ops Agent), in the Agent Space region
#   2. Orders workload: HTTP API -> Lambda in two AZs -> DynamoDB global table (replica in the
#      recovery Region) and a replicated secret, VPC endpoints, no NAT. Both replicas are created
#      from the primary Region: the recovery Region needs no CDK bootstrap.
#   3. About 2,000 orders seeded through the orders function (idempotent: same items each run)
#   4. Lab: engine + API + CloudFront site (HTTP Basic authentication); the gate is checked
#      (an anonymous request must get 401) before the site is uploaded
#   5. Skill resilience-review, fetched from the Agent Tools repository (main) and registered in
#      the Agent Space for Chat
#
# Region: AWS_DEFAULT_REGION / AWS_REGION / aws configure, in that order (the shared prerequisites
# check reads AWS_DEFAULT_REGION first: set both, e.g. AWS_REGION=eu-central-1 AWS_DEFAULT_REGION=eu-central-1). Recovery Region: derived from the
# primary (cdk/lib/recovery-region.ts, e.g. eu-central-1 -> eu-west-1), or --recovery-region.
# Agent Space region: DEVOPS_AGENT_REGION when the deploy region cannot host one.
#
# Portable to macOS: bash 3.2, BSD tools; needs the AWS CLI, Node.js 20+, python3, curl, git, zip.
#
# Usage: ./deploy-all.sh [--recovery-region <region>] [--project-name resilience-review]
#                        [--lab-user presenter] [--lab-password <generated, then kept>] [--skill-agent-types CHAT]

set -e
cd "$(dirname "$0")"
STARTED_AT=$(date +%s)

PROJECT_NAME="resilience-review"
RECOVERY_REGION_OVERRIDE=""
LAB_USER="presenter"
LAB_USER_SET=false
# Empty: a first deploy generates one; a re-run reuses the one the Lab already has.
LAB_PASSWORD=""
SKILL_NAME="resilience-review"
# The skill is fetched from main of the Agent Tools repository, so every deploy gets its latest version.
SKILL_REF="main"
# The one agent type the skill declares. If the Agent Space rejects it, the skill README says
# to choose All agents: re-run with --skill-agent-types GENERIC.
SKILL_AGENT_TYPES="CHAT"
SEED_ORDERS=2000

usage() {
    echo "Usage: $0 [--recovery-region <region>] [--project-name <name>] [--lab-user <user>] [--lab-password <password>] [--skill-agent-types CHAT|GENERIC]"
}
while [ $# -gt 0 ]; do
    case $1 in
        --recovery-region) RECOVERY_REGION_OVERRIDE="$2"; shift 2 ;;
        --project-name) PROJECT_NAME="$2"; shift 2 ;;
        --lab-user) LAB_USER="$2"; LAB_USER_SET=true; shift 2 ;;
        --lab-password) LAB_PASSWORD="$2"; shift 2 ;;
        --skill-agent-types) SKILL_AGENT_TYPES="$2"; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown option: $1"; usage; exit 1 ;;
    esac
done

CYAN='\033[0;36m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; RED='\033[0;31m'; NC='\033[0m'

echo ""
echo -e "${CYAN}========================================================================${NC}"
echo -e "${CYAN}  Resilience review with AWS Ops Agent${NC}"
echo -e "${CYAN}========================================================================${NC}"
echo "  What this deploys:  an Agent Space, a small serverless orders API (HTTP API, Lambda in"
echo "                      two AZs, DynamoDB global table and a secret, both replicated to a"
echo "                      recovery Region), and the Demo Lab (control room) behind CloudFront."
echo "  Time to deploy:     about 15 minutes (14 measured on 2026-12-08), most of it"
echo "                      the orders workload (the replicas) and the Lab (CloudFront)."
echo -e "${YELLOW}  Running cost:       about \$0.65 per day while deployed (Secrets Manager interface${NC}"
echo -e "${YELLOW}                      endpoint in 2 AZs ~\$0.58, secret + replica, DynamoDB on demand,${NC}"
echo -e "${YELLOW}                      Lambda, CloudFront < \$0.10) plus AWS Ops Agent time at list price${NC}"
echo -e "${YELLOW}                      (about \$1-2.25 per review). Tear down with ./destroy-all.sh.${NC}"
echo ""

# -----------------------------------------------------------------------------
# Prerequisites (shared): tooling, credentials, region, AWS Ops Agent availability
# -----------------------------------------------------------------------------
source ../../shared/scripts/check-prerequisites.sh --required-service devops-agent --min-aws-cli-version 2.34.64 --require-cdk --min-node-version 20
REGION="$AWS_REGION"
AGENT_REGION="$DEVOPS_AGENT_REGION"
# One region for every tool from here on: the CDK app reads AWS_DEFAULT_REGION first.
export AWS_REGION="$REGION"
export AWS_DEFAULT_REGION="$REGION"
for TOOL in curl git zip python3; do
    if ! command -v "$TOOL" > /dev/null 2>&1; then echo -e "${RED}ERROR: $TOOL is required${NC}"; exit 1; fi
done
echo "  Deploy region: $REGION   Agent Space region: $AGENT_REGION   Account: $AWS_ACCOUNT_ID"

# DynamoDB creates its replication role the first time an account builds a global table. Through
# CloudFormation a role that new can be refused for many minutes (in a fresh Workshop Studio account
# the replica failed with AccessDenied 6 minutes after the role was created, and worked 37 minutes
# after). Create it now, so the clock starts early, and say what to do if step 2 fails.
if ! aws iam get-role --role-name AWSServiceRoleForDynamoDBReplication --no-cli-pager > /dev/null 2>&1; then
    aws iam create-service-linked-role --aws-service-name replication.dynamodb.amazonaws.com --no-cli-pager > /dev/null || true
    echo "  Created the DynamoDB replication role (first global table in this account)."
fi

stack_output() {   # stack key [region]
    local value
    value=$(aws cloudformation describe-stacks --stack-name "$1" --region "${3:-$REGION}" \
        --query "Stacks[0].Outputs[?OutputKey=='$2'].OutputValue" --output text --no-cli-pager)
    if [ -z "$value" ] || [ "$value" = "None" ]; then echo -e "${RED}Stack $1 has no output $2${NC}" >&2; exit 1; fi
    echo "$value"
}

# Context every stack receives (the app synthesizes all three on each call).
CONTEXT=(--cdk-context "projectName=$PROJECT_NAME" --cdk-context "devOpsAgentRegion=$AGENT_REGION")
if [ -n "$RECOVERY_REGION_OVERRIDE" ]; then
    CONTEXT+=(--cdk-context "recoveryRegion=$RECOVERY_REGION_OVERRIDE")
fi

# -----------------------------------------------------------------------------
# 1. Agent Space
# -----------------------------------------------------------------------------
echo ""
echo -e "${CYAN}[1/5] Agent Space in $AGENT_REGION...${NC}"
AGENT_SPACE_STACK="ResilienceReviewAgentSpace-$AGENT_REGION"
AWS_REGION="$AGENT_REGION" ../../shared/scripts/deploy-cdk.sh --cdk-directory cdk --stack-name "$AGENT_SPACE_STACK" "${CONTEXT[@]}"
AGENT_SPACE_ID=$(stack_output "$AGENT_SPACE_STACK" AgentSpaceId "$AGENT_REGION")
echo -e "${GREEN}  Agent Space: $AGENT_SPACE_ID${NC}"
CONTEXT+=(--cdk-context "devOpsAgentSpaceId=$AGENT_SPACE_ID")

# The Agent Space call bootstrapped its own region; the workload region needs it once too.
BOOTSTRAP_FLAG=(--skip-bootstrap)
if [ "$AGENT_REGION" != "$REGION" ]; then BOOTSTRAP_FLAG=(); fi

# -----------------------------------------------------------------------------
# 2. Orders workload
# -----------------------------------------------------------------------------
echo ""
echo -e "${CYAN}[2/5] Orders workload in $REGION (the long step: the global table replica takes minutes)...${NC}"
ORDERS_STACK="ResilienceReviewOrders-$REGION"
deploy_orders() {
    if [ ${#BOOTSTRAP_FLAG[@]} -gt 0 ]; then
        ../../shared/scripts/deploy-cdk.sh --cdk-directory cdk --stack-name "$ORDERS_STACK" "${BOOTSTRAP_FLAG[@]}" "${CONTEXT[@]}"
    else
        ../../shared/scripts/deploy-cdk.sh --cdk-directory cdk --stack-name "$ORDERS_STACK" "${CONTEXT[@]}"
    fi
}
if ! deploy_orders; then
    echo -e "${YELLOW}  If the error is AccessDenied or UnrecognizedClientException on the global table and this is the"
    echo -e "  account's first global table, DynamoDB's new replication role is not working yet. Wait about"
    echo -e "  40 minutes, then run ./deploy-all.sh again: it picks up from here.${NC}"
    exit 1
fi
TABLE_NAME=$(stack_output "$ORDERS_STACK" TableName)
FUNCTION_NAME=$(stack_output "$ORDERS_STACK" FunctionName)
RECOVERY_REGION=$(stack_output "$ORDERS_STACK" RecoveryRegion)
echo -e "${GREEN}  Table $TABLE_NAME (replica in $RECOVERY_REGION), function $FUNCTION_NAME.${NC}"

# -----------------------------------------------------------------------------
# 3. Seed the orders (through the function: it reaches DynamoDB over the gateway endpoint)
# -----------------------------------------------------------------------------
echo ""
echo -e "${CYAN}[3/5] Seeding $SEED_ORDERS orders...${NC}"
SEED_OUT=$(mktemp "${TMPDIR:-/tmp}/rr-seed.XXXXXX")
SEED_ERROR=$(aws lambda invoke --function-name "$FUNCTION_NAME" --region "$REGION" \
    --cli-binary-format raw-in-base64-out --payload "{\"seed\": $SEED_ORDERS}" \
    --query FunctionError --output text --no-cli-pager "$SEED_OUT")
if [ -n "$SEED_ERROR" ] && [ "$SEED_ERROR" != "None" ]; then
    echo -e "${RED}  ERROR: seeding failed ($SEED_ERROR):${NC}"; cat "$SEED_OUT"; echo ""; rm -f "$SEED_OUT"; exit 1
fi
echo -e "${GREEN}  $(cat "$SEED_OUT")${NC}"
rm -f "$SEED_OUT"

# -----------------------------------------------------------------------------
# 4. Lab: engine, API, site
# -----------------------------------------------------------------------------
echo ""
echo -e "${CYAN}[4/5] Demo Lab...${NC}"
LAB_STACK="ResilienceReviewLab-$REGION"

# >>> lab-password (run by lab/tests/test_lab.py under /bin/bash with a fake aws)
# A re-run keeps the presenter's credentials: they live only in the Lab's CloudFront Function
# (base64 of user:password), so read them back from there rather than minting new ones.
# A Lab stack with no sign-in to keep counts as new and gets a generated password: none yet, a
# failed create (ROLLBACK_COMPLETE, *_FAILED, REVIEW_IN_PROGRESS; the CDK CLI deletes a
# ROLLBACK_COMPLETE stack before creating it again), or no BasicAuthFunctionName output.
lab_stack_field() {   # JMESPath under Stacks[0] -> its value, or nothing when the stack is absent
    aws cloudformation describe-stacks --stack-name "$LAB_STACK" --region "$REGION" \
        --query "Stacks[0].$1" --output text --no-cli-pager 2>/dev/null || true
}
current_lab_credentials() {   # function name -> "user:password" on stdout, or nothing
    local code_file encoded=""
    code_file=$(mktemp "${TMPDIR:-/tmp}/rr-edge.XXXXXX")
    if aws cloudfront get-function --name "$1" --stage LIVE --no-cli-pager "$code_file" > /dev/null 2>&1; then
        encoded=$(sed -n 's/.*var expected = "Basic \([A-Za-z0-9+\/=]*\)";.*/\1/p' "$code_file" | head -n 1)
    fi
    rm -f "$code_file"
    if [ -n "$encoded" ]; then
        python3 -c 'import base64, sys; print(base64.b64decode(sys.argv[1]).decode())' "$encoded" 2>/dev/null || true
    fi
}
if [ -z "$LAB_PASSWORD" ]; then
    LAB_STATUS=$(lab_stack_field StackStatus)
    LAB_AUTH_FUNCTION=""
    case "$LAB_STATUS" in
        ""|None|ROLLBACK_COMPLETE|REVIEW_IN_PROGRESS|*_FAILED) ;;
        *) LAB_AUTH_FUNCTION=$(lab_stack_field "Outputs[?OutputKey=='BasicAuthFunctionName'].OutputValue")
           if [ "$LAB_AUTH_FUNCTION" = "None" ]; then LAB_AUTH_FUNCTION=""; fi ;;
    esac
    if [ -n "$LAB_AUTH_FUNCTION" ]; then
        CURRENT_CREDENTIALS=$(current_lab_credentials "$LAB_AUTH_FUNCTION")
        case "$CURRENT_CREDENTIALS" in
            *:?*)
                LAB_PASSWORD="${CURRENT_CREDENTIALS#*:}"
                if [ "$LAB_USER_SET" != true ]; then LAB_USER="${CURRENT_CREDENTIALS%%:*}"; fi
                echo "  Keeping the Lab's current credentials (read from its CloudFront Function)."
                ;;
            *)
                echo -e "${RED}  ERROR: $LAB_STACK exists, but its current password could not be read back.${NC}"
                echo -e "${RED}         Re-run with --lab-password <current password> to keep it, or with a new one to change it.${NC}"
                exit 1
                ;;
        esac
    else
        case "$LAB_STATUS" in
            ""|None) ;;
            *) echo "  $LAB_STACK ($LAB_STATUS) has no sign-in to keep: generating a new password." ;;
        esac
        LAB_PASSWORD=$(LC_ALL=C tr -dc 'abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789' < /dev/urandom | head -c 16)  # pragma: allowlist secret
    fi
fi
# <<< lab-password
../../shared/scripts/deploy-cdk.sh --cdk-directory cdk --stack-name "$LAB_STACK" --skip-bootstrap "${CONTEXT[@]}" \
    --cdk-context "labUser=$LAB_USER" --cdk-context "labPassword=$LAB_PASSWORD"
LAB_URL=$(stack_output "$LAB_STACK" LabUrl)
SITE_BUCKET=$(stack_output "$LAB_STACK" SiteBucketName)
DISTRIBUTION_ID=$(stack_output "$LAB_STACK" DistributionId)
# Shown now, not only in the summary, in case a later step fails. A re-run keeps them.
echo -e "${GREEN}  Lab: $LAB_URL   user $LAB_USER   password $LAB_PASSWORD${NC}"
echo -e "${YELLOW}  A re-run keeps these credentials; pass --lab-password to change them.${NC}"

# The gate before the content: an anonymous request to the site and to the API must be refused
# by the Basic Auth function (401 with WWW-Authenticate). Anything else stops the deploy here.
echo "  Checking that the Lab refuses anonymous requests..."
gate_ok() {   # url -> 0 when the answer is the gate's 401
    local headers
    headers=$(curl -s -o /dev/null -D - --max-time 15 "$1" 2>/dev/null || true)
    echo "$headers" | head -n 1 | grep -q ' 401' && echo "$headers" | grep -qi '^www-authenticate: Basic'
}
GATE_DEADLINE=$(( $(date +%s) + 300 ))
GATE=false
while [ "$(date +%s)" -lt "$GATE_DEADLINE" ]; do
    if gate_ok "$LAB_URL" && gate_ok "${LAB_URL}admin/status"; then GATE=true; break; fi
    sleep 10
done
if [ "$GATE" != true ]; then
    echo -e "${RED}  ERROR: $LAB_URL did not answer an anonymous request with the Basic Auth 401 within 5 minutes.${NC}"
    echo -e "${RED}         The site is not uploaded. Check the CloudFront function of $LAB_STACK, then re-run.${NC}"
    exit 1
fi
echo -e "${GREEN}  Anonymous requests get 401 (site and API).${NC}"

FRONTEND_LOG="$(pwd)/frontend-build.log"
if ! (
    cd frontend
    if [ -f package-lock.json ]; then npm ci --no-audit --no-fund; else npm install --no-audit --no-fund; fi
    npm run build
) > "$FRONTEND_LOG" 2>&1; then
    echo -e "${RED}  ERROR: the Lab site build failed (npm install or npm run build). Last lines of $FRONTEND_LOG:${NC}"
    tail -n 25 "$FRONTEND_LOG"
    exit 1
fi
if ! aws s3 sync frontend/dist "s3://$SITE_BUCKET" --delete --region "$REGION" --no-cli-pager > /dev/null; then
    echo -e "${RED}  ERROR: uploading the Lab site to s3://$SITE_BUCKET failed (see the AWS CLI error).${NC}"
    exit 1
fi
if ! aws cloudfront create-invalidation --distribution-id "$DISTRIBUTION_ID" --paths "/*" --no-cli-pager > /dev/null; then
    echo -e "${RED}  ERROR: the CloudFront invalidation on $DISTRIBUTION_ID failed (see the AWS CLI error).${NC}"
    exit 1
fi
echo -e "${GREEN}  Site published.${NC}"

# -----------------------------------------------------------------------------
# 5. Skill: stays in the Agent Tools repository; fetched from main, packaged and registered in
#    the Agent Space through the Asset API for the agent type it declares (Chat).
# -----------------------------------------------------------------------------
echo ""
echo -e "${CYAN}[5/5] Skill $SKILL_NAME from $SKILL_REF...${NC}"
../../shared/devops-agent/agent-tools/deploy-skill.sh --skill "$SKILL_NAME" --ref "$SKILL_REF" \
    --agent-space-id "$AGENT_SPACE_ID" --agent-space-region "$AGENT_REGION" --agent-types "$SKILL_AGENT_TYPES"

# -----------------------------------------------------------------------------
# Summary
# -----------------------------------------------------------------------------
ELAPSED=$(( ( $(date +%s) - STARTED_AT ) / 60 ))
echo ""
echo -e "${GREEN}========================================${NC}"
echo -e "${GREEN}  Deployment Complete! ($ELAPSED min)${NC}"
echo -e "${GREEN}========================================${NC}"
echo -e "${CYAN}  Demo Lab:         $LAB_URL${NC}"
echo -e "${CYAN}  Sign in:          user $LAB_USER   password $LAB_PASSWORD${NC}"
echo -e "${CYAN}  Agent Space:      https://$AGENT_SPACE_ID.aidevops.global.app.aws/  (id $AGENT_SPACE_ID, $AGENT_REGION)${NC}"
echo -e "${CYAN}  Workload:         $ORDERS_STACK (table $TABLE_NAME, $SEED_ORDERS orders)${NC}"
echo -e "${CYAN}  Region:           $REGION   (recovery Region $RECOVERY_REGION)${NC}"
echo ""
echo -e "${CYAN}  Skill:            $SKILL_NAME registered in the Agent Space (agent types $SKILL_AGENT_TYPES),${NC}"
echo -e "${CYAN}                    latest version, fetched from $SKILL_REF${NC}"
echo ""
echo -e "${YELLOW}  Next: open the Lab, inject a scenario, and ask in the Agent Space chat:${NC}"
echo -e "${YELLOW}        Our orders API runs in $REGION from the CloudFormation stack $ORDERS_STACK.${NC}"
echo -e "${YELLOW}        How ready are we for a disaster, and where do we start?${NC}"
echo ""
echo -e "${YELLOW}  Running cost about \$0.65/day. Tear down: ./destroy-all.sh${NC}"
