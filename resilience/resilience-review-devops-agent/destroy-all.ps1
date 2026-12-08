# Removes everything deploy-all.ps1 created, Agent Space included (a demo that cannot be
# destroyed fails validation). Order: the Lab, the orders workload (the global table goes with
# its replica in the recovery Region; the secret replica is removed first, since Secrets Manager
# refuses to delete a primary that still has replicas), the run-time Lambda log groups, then the
# Agent Space in its own region (the registered skill goes with it).

param(
    # Only needed when the deploy used -RecoveryRegion AND the orders stack is already gone (a
    # re-run after a partial teardown): the app synthesizes every stack on each call, and for a
    # primary Region with no default recovery Region the synth needs the value.
    [string]$RecoveryRegion = "",
    [string]$ProjectName = "resilience-review"
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

& "..\..\shared\scripts\check-prerequisites.ps1" -RequiredService "devops-agent" -MinAwsCliVersion "2.34.64" -RequireCDK
if ($LASTEXITCODE -ne 0) { exit 1 }
$region = $global:AWS_REGION
$agentRegion = $global:DEVOPS_AGENT_REGION
$env:AWS_REGION = $region
$env:AWS_DEFAULT_REGION = $region
$ordersStack = "ResilienceReviewOrders-$region"
$labStack = "ResilienceReviewLab-$region"

function Get-StackOutputOrEmpty([string]$StackName, [string]$Key) {
    $ErrorActionPreference = "Continue"
    $value = aws cloudformation describe-stacks --stack-name $StackName --region $region `
        --query "Stacks[0].Outputs[?OutputKey=='$Key'].OutputValue" --output text --no-cli-pager 2>$null
    if ($LASTEXITCODE -ne 0 -or -not $value -or $value -eq "None") { return "" }
    return $value
}

# The recovery Region the workload was deployed with: the app synthesizes with it, and the
# secret replica lives there. The orders stack's output wins; -RecoveryRegion is the fallback
# once that stack is gone.
# (PowerShell names are case-insensitive: $recoveryRegion would be the parameter itself.)
$deployedRecoveryRegion = Get-StackOutputOrEmpty $ordersStack "RecoveryRegion"
if (-not $deployedRecoveryRegion) {
    $deployedRecoveryRegion = $RecoveryRegion
} elseif ($RecoveryRegion -and $RecoveryRegion -ne $deployedRecoveryRegion) {
    Write-Host "  $ordersStack was deployed with recovery Region ${deployedRecoveryRegion}: using it, not -RecoveryRegion $RecoveryRegion." -ForegroundColor Yellow
}
$secretArn = Get-StackOutputOrEmpty $ordersStack "SecretArn"
$context = @("projectName=$ProjectName", "devOpsAgentRegion=$agentRegion")
if ($deployedRecoveryRegion) { $context += "recoveryRegion=$deployedRecoveryRegion" }

Write-Host ""
Write-Host "Destroying the resilience review demo in $region (recovery Region $deployedRecoveryRegion, Agent Space in $agentRegion)..." -ForegroundColor Yellow
Write-Host "  The orders table is deleted in both Regions with its point-in-time recovery history; about 15 minutes."

Write-Host ""
Write-Host "Removing $labStack..." -ForegroundColor Cyan
& "..\..\shared\scripts\deploy-cdk.ps1" -CdkDirectory "cdk" -StackName $labStack -DestroyStack -SkipBootstrap -CdkContext $context
if ($LASTEXITCODE -ne 0) { exit 1 }

if ($secretArn -and $deployedRecoveryRegion) {
    $ErrorActionPreference = "Continue"
    $replicas = aws secretsmanager describe-secret --secret-id $secretArn --region $region `
        --query "ReplicationStatus[].Region" --output text --no-cli-pager 2>$null
    if ($LASTEXITCODE -eq 0 -and $replicas -and $replicas -ne "None") {
        Write-Host "  Removing the secret replica in $replicas..."
        $regions = $replicas -split "\s+" | Where-Object { $_ }
        aws secretsmanager remove-regions-from-replication --secret-id $secretArn --region $region `
            --remove-replica-regions $regions --no-cli-pager | Out-Null
    }
    $ErrorActionPreference = "Stop"
}

Write-Host ""
Write-Host "Removing $ordersStack..." -ForegroundColor Cyan
& "..\..\shared\scripts\deploy-cdk.ps1" -CdkDirectory "cdk" -StackName $ordersStack -DestroyStack -SkipBootstrap -CdkContext $context
if ($LASTEXITCODE -ne 0) { exit 1 }

Write-Host ""
Write-Host "Removing run-time log groups..." -ForegroundColor Cyan
# Log groups Lambda creates at run time (not stack resources): the Lab's two functions and the
# S3 auto-delete provider of the Lab stack. The orders function's log group is a stack resource.
$ErrorActionPreference = "Continue"
$logGroups = @("/aws/lambda/$ProjectName-lab-engine", "/aws/lambda/$ProjectName-lab-api")
$providerGroups = aws logs describe-log-groups --log-group-name-prefix "/aws/lambda/$labStack-" --region $region `
    --query "logGroups[].logGroupName" --output text --no-cli-pager 2>$null
if ($LASTEXITCODE -eq 0 -and $providerGroups -and $providerGroups -ne "None") { $logGroups += ($providerGroups -split "\s+" | Where-Object { $_ }) }
foreach ($name in $logGroups) {
    aws logs delete-log-group --log-group-name $name --region $region --no-cli-pager 2>$null | Out-Null
    if ($LASTEXITCODE -eq 0) { Write-Host "  deleted $name" }
}
$ErrorActionPreference = "Stop"

Write-Host ""
Write-Host "Removing ResilienceReviewAgentSpace-$agentRegion..." -ForegroundColor Cyan
$env:AWS_REGION = $agentRegion
& "..\..\shared\scripts\deploy-cdk.ps1" -CdkDirectory "cdk" -StackName "ResilienceReviewAgentSpace-$agentRegion" -DestroyStack -SkipBootstrap -CdkContext $context
$exit = $LASTEXITCODE
$env:AWS_REGION = $region
if ($exit -ne 0) { exit 1 }

Write-Host ""
Write-Host "========================================" -ForegroundColor Green
Write-Host "  Teardown Complete" -ForegroundColor Green
Write-Host "========================================" -ForegroundColor Green
Write-Host "  Removed: the Lab, the orders workload (table and replica, secret and replica, VPC), the Agent Space and the skill in it." -ForegroundColor Cyan
Write-Host "  Not removed: the CDK bootstrap stack of $region (the recovery Region was never bootstrapped)." -ForegroundColor Cyan
