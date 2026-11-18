# EKS Self-Healing Agent (Agatha) - CDK deployment (Windows)
# Mirrors deploy-all.sh.
#
# One stack: EksSelfHealingAgent-<region>. It creates a VPC, an EKS cluster with
# a PRIVATE API endpoint and a managed node group, an operator host reachable
# with Session Manager (kubectl must run inside the VPC), the agent image (CDK
# DockerImageAsset, built locally, so Docker must be running), an IRSA role with
# Bedrock InvokeModel on one model, and a Helm release of helm/agatha.
#
# Usage:
#   .\deploy-all.ps1 [-ModelId <base model id>]
#   .\deploy-all.ps1 -Destroy
# The model can also come from the MODEL_ID environment variable.
param(
    [string]$ModelId = $env:MODEL_ID,
    [switch]$Destroy
)
$ErrorActionPreference = "Stop"
$env:AWS_PAGER = ""

Write-Host "=== EKS Self-Healing Agent (Agatha) Deployment (CDK) ===" -ForegroundColor Cyan
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$repoRoot  = (Resolve-Path "$ScriptDir/../..").Path
Set-Location $ScriptDir

# 1. Shared prerequisites FIRST (AWS CLI/creds/region, Bedrock, Node/CDK, Docker).
#    Destroy uses the imageTag escape hatch, so it does not need Docker.
Write-Host "`nRunning prerequisites check..." -ForegroundColor Yellow
if ($Destroy) {
    & "$repoRoot/shared/scripts/check-prerequisites.ps1" `
        -RequiredService "bedrock" `
        -MinAwsCliVersion "2.31.13" `
        -RequireCDK
} else {
    & "$repoRoot/shared/scripts/check-prerequisites.ps1" `
        -RequiredService "bedrock" `
        -MinAwsCliVersion "2.31.13" `
        -RequireCDK `
        -RequireDocker
}
if ($LASTEXITCODE -ne 0) {
    Write-Host "Prerequisites check failed" -ForegroundColor Red
    exit 1
}

$region    = $global:AWS_REGION
$account   = $global:AWS_ACCOUNT_ID
$stackName = "EksSelfHealingAgent-$region"

function Get-StackOutput($key) {
    $value = aws cloudformation describe-stacks `
        --stack-name $stackName `
        --region $region `
        --query "Stacks[0].Outputs[?OutputKey=='$key'].OutputValue" `
        --output text 2>$null
    if ($LASTEXITCODE -ne 0) { return "" }
    return $value
}

# 2. Teardown path. The stack creates everything, so no inputs are needed.
#    No direct cdk invocation.
if ($Destroy) {
    Write-Host "`nDestroying $stackName (account: $account)" -ForegroundColor Yellow
    & "$repoRoot/shared/scripts/deploy-cdk.ps1" `
        -CdkDirectory "infrastructure/cdk" `
        -StackName $stackName `
        -DestroyStack `
        -SkipBootstrap `
        -CdkContext @("imageTag=destroy")
    if ($LASTEXITCODE -ne 0) {
        Write-Host "CDK teardown failed" -ForegroundColor Red
        exit 1
    }
    # The CDK kubectl provider Lambdas create their own log groups at runtime, so
    # CloudFormation does not delete them. Remove them so teardown leaves no orphans.
    # Log groups are regional and the stack name is per region, so this prefix only
    # matches this demo's Lambdas in this region.
    $logPrefix = "/aws/lambda/EksSelfHealingAgent-"
    $logGroups = aws logs describe-log-groups --region $region `
        --log-group-name-prefix $logPrefix `
        --query "logGroups[].logGroupName" --output text 2>$null
    if ($LASTEXITCODE -eq 0 -and $logGroups) {
        foreach ($lg in ($logGroups -split "\s+" | Where-Object { $_ })) {
            Write-Host "  Deleting log group $lg"
            aws logs delete-log-group --region $region --log-group-name $lg | Out-Null
        }
    }
    Write-Host "`nTeardown complete. The agent image stays in the shared CDK bootstrap asset repository." -ForegroundColor Green
    exit 0
}

$contextArgs = @()
if ($ModelId) { $contextArgs += "bedrockBaseModelId=$ModelId" }

Write-Host "`nDeploying $stackName (account: $account). Creating the EKS cluster takes about 20 to 30 minutes." -ForegroundColor Yellow

# 3. Deploy through the shared CDK script (handles bootstrap + deploy). Single
#    stack, so no -SkipBootstrap.
& "$repoRoot/shared/scripts/deploy-cdk.ps1" `
    -CdkDirectory "infrastructure/cdk" `
    -StackName $stackName `
    -CdkContext $contextArgs
if ($LASTEXITCODE -ne 0) {
    Write-Host "CDK deployment failed" -ForegroundColor Red
    exit 1
}

# 4. Read back CfnOutputs (no --outputs-file, no jq).
$clusterName  = Get-StackOutput "ClusterName"
$operatorId   = Get-StackOutput "OperatorHostId"
$agentRoleArn = Get-StackOutput "AgentRoleArn"
$modelIdOut   = Get-StackOutput "BedrockModelId"
$imageUri     = Get-StackOutput "ImageUri"

Write-Host "`n========================================" -ForegroundColor Green
Write-Host "  Deployment Complete!" -ForegroundColor Green
Write-Host "========================================" -ForegroundColor Green
Write-Host "  Region:        $region" -ForegroundColor Cyan
Write-Host "  Cluster:       $clusterName (private API endpoint)" -ForegroundColor Cyan
Write-Host "  Operator host: $operatorId" -ForegroundColor Cyan
Write-Host "  Agent role:    $agentRoleArn" -ForegroundColor Cyan
Write-Host "  Bedrock model: $modelIdOut" -ForegroundColor Cyan
Write-Host "  Image:         $imageUri" -ForegroundColor Cyan
Write-Host "`nThe API endpoint is private. Run kubectl from the operator host:" -ForegroundColor Yellow
Write-Host "  aws ssm start-session --target $operatorId --region $region"
Write-Host "  aws eks update-kubeconfig --name $clusterName --region $region   # on the host"
Write-Host "  kubectl get pods -l app=agatha"
Write-Host "  kubectl logs -f deployment/agatha"
Write-Host ""
Write-Host "  Next: see the README section 'Run the Demo'." -ForegroundColor Gray
Write-Host "  Teardown: .\deploy-all.ps1 -Destroy" -ForegroundColor Gray
