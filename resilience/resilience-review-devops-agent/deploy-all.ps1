# Resilience review with AWS Ops Agent: one-command deployment (PowerShell).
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
# check reads AWS_DEFAULT_REGION first: set both). Recovery Region: derived from the primary
# (cdk/lib/recovery-region.ts, e.g. eu-central-1 -> eu-west-1), or -RecoveryRegion.
# Agent Space region: DEVOPS_AGENT_REGION when the deploy region cannot host one.

param(
    [string]$RecoveryRegion = "",
    [string]$ProjectName = "resilience-review",
    [string]$LabUser = "presenter",
    # Empty: a first deploy generates one (printed at the end); a re-run reuses the Lab's current one.
    [string]$LabPassword = "",
    # The one agent type the skill declares. If the Agent Space rejects it, the skill README says
    # to choose All agents: re-run with -SkillAgentTypes GENERIC.
    [string[]]$SkillAgentTypes = @()
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$startedAt = Get-Date

$skillName = "resilience-review"
# The skill is fetched from main of the Agent Tools repository, so every deploy gets its latest version.
$skillRef = "main"
# Its own name: PowerShell variable names are case-insensitive, so "$skillAgentTypes" would
# overwrite -SkillAgentTypes. deploy-skill.ps1 takes -AgentTypes as string[].
$agentTypesToRegister = @("CHAT")
if ($SkillAgentTypes.Count -gt 0) { $agentTypesToRegister = $SkillAgentTypes }
$seedOrders = 2000

Write-Host ""
Write-Host "========================================================================" -ForegroundColor Cyan
Write-Host "  Resilience review with AWS Ops Agent" -ForegroundColor Cyan
Write-Host "========================================================================" -ForegroundColor Cyan
Write-Host "  What this deploys:  an Agent Space, a small serverless orders API (HTTP API, Lambda in"
Write-Host "                      two AZs, DynamoDB global table and a secret, both replicated to a"
Write-Host "                      recovery Region), and the Demo Lab (control room) behind CloudFront."
Write-Host "  Time to deploy:     about 15 minutes (14 measured on 2026-12-08), most of it"
Write-Host "                      the orders workload (the replicas) and the Lab (CloudFront)."
Write-Host "  Running cost:       about `$0.65 per day while deployed (Secrets Manager interface" -ForegroundColor Yellow
Write-Host "                      endpoint in 2 AZs ~`$0.58, secret + replica, DynamoDB on demand," -ForegroundColor Yellow
Write-Host "                      Lambda, CloudFront < `$0.10) plus AWS Ops Agent time at list price" -ForegroundColor Yellow
Write-Host "                      (about `$1-2.25 per review). Tear down with .\destroy-all.ps1." -ForegroundColor Yellow
Write-Host ""

# -----------------------------------------------------------------------------
# Prerequisites (shared): tooling, credentials, region, AWS Ops Agent availability
# -----------------------------------------------------------------------------
& "..\..\shared\scripts\check-prerequisites.ps1" -RequiredService "devops-agent" -MinAwsCliVersion "2.34.64" -RequireCDK -MinNodeVersion "20"
if ($LASTEXITCODE -ne 0) { exit 1 }
$region = $global:AWS_REGION
$agentRegion = $global:DEVOPS_AGENT_REGION
$accountId = $global:AWS_ACCOUNT_ID
# One region for every tool from here on: the CDK app reads AWS_DEFAULT_REGION first.
$env:AWS_REGION = $region
$env:AWS_DEFAULT_REGION = $region
Write-Host "  Deploy region: $region   Agent Space region: $agentRegion   Account: $accountId"

# DynamoDB creates its replication role the first time an account builds a global table. Through
# CloudFormation a role that new can be refused for many minutes (in a fresh Workshop Studio account
# the replica failed with AccessDenied 6 minutes after the role was created, and worked 37 minutes
# after). Create it now, so the clock starts early, and say what to do if step 2 fails.
$ErrorActionPreference = "Continue"
aws iam get-role --role-name AWSServiceRoleForDynamoDBReplication --no-cli-pager 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) {
    aws iam create-service-linked-role --aws-service-name replication.dynamodb.amazonaws.com --no-cli-pager 2>$null | Out-Null
    Write-Host "  Created the DynamoDB replication role (first global table in this account)."
}
$ErrorActionPreference = "Stop"

function Get-StackOutput([string]$StackName, [string]$Key, [string]$StackRegion = $region) {
    $value = aws cloudformation describe-stacks --stack-name $StackName --region $StackRegion `
        --query "Stacks[0].Outputs[?OutputKey=='$Key'].OutputValue" --output text --no-cli-pager
    if (-not $value -or $value -eq "None") { throw "Stack $StackName has no output $Key" }
    return $value
}

# Context every stack receives (the app synthesizes all three on each call).
$context = @("projectName=$ProjectName", "devOpsAgentRegion=$agentRegion")
if ($RecoveryRegion) { $context += "recoveryRegion=$RecoveryRegion" }

# -----------------------------------------------------------------------------
# 1. Agent Space
# -----------------------------------------------------------------------------
Write-Host ""
Write-Host "[1/5] Agent Space in $agentRegion..." -ForegroundColor Cyan
$agentSpaceStack = "ResilienceReviewAgentSpace-$agentRegion"
$env:AWS_REGION = $agentRegion      # bootstrap and deploy where the Agent Space lives
& "..\..\shared\scripts\deploy-cdk.ps1" -CdkDirectory "cdk" -StackName $agentSpaceStack -CdkContext $context
$exit = $LASTEXITCODE
$env:AWS_REGION = $region
if ($exit -ne 0) { exit 1 }
$agentSpaceId = Get-StackOutput $agentSpaceStack "AgentSpaceId" $agentRegion
Write-Host "  Agent Space: $agentSpaceId" -ForegroundColor Green
$context += "devOpsAgentSpaceId=$agentSpaceId"

# -----------------------------------------------------------------------------
# 2. Orders workload
# -----------------------------------------------------------------------------
Write-Host ""
Write-Host "[2/5] Orders workload in $region (the long step: the global table replica takes minutes)..." -ForegroundColor Cyan
$ordersStack = "ResilienceReviewOrders-$region"
if ($agentRegion -eq $region) {
    & "..\..\shared\scripts\deploy-cdk.ps1" -CdkDirectory "cdk" -StackName $ordersStack -SkipBootstrap -CdkContext $context
} else {
    & "..\..\shared\scripts\deploy-cdk.ps1" -CdkDirectory "cdk" -StackName $ordersStack -CdkContext $context
}
if ($LASTEXITCODE -ne 0) {
    Write-Host "  If the error is AccessDenied or UnrecognizedClientException on the global table and this is the" -ForegroundColor Yellow
    Write-Host "  account's first global table, DynamoDB's new replication role is not working yet. Wait about" -ForegroundColor Yellow
    Write-Host "  40 minutes, then run .\deploy-all.ps1 again: it picks up from here." -ForegroundColor Yellow
    exit 1
}
$tableName = Get-StackOutput $ordersStack "TableName"
$functionName = Get-StackOutput $ordersStack "FunctionName"
$recoveryRegionDeployed = Get-StackOutput $ordersStack "RecoveryRegion"
Write-Host "  Table $tableName (replica in $recoveryRegionDeployed), function $functionName." -ForegroundColor Green

# -----------------------------------------------------------------------------
# 3. Seed the orders (through the function: it reaches DynamoDB over the gateway endpoint)
# -----------------------------------------------------------------------------
Write-Host ""
Write-Host "[3/5] Seeding $seedOrders orders..." -ForegroundColor Cyan
# The payload goes through a file: Windows PowerShell 5.1 strips the quotes of inline JSON
# passed to a native command.
$payloadFile = [System.IO.Path]::GetTempFileName()
$seedOut = [System.IO.Path]::GetTempFileName()
Set-Content -Path $payloadFile -Value "{`"seed`": $seedOrders}" -Encoding Ascii -NoNewline
$seedError = aws lambda invoke --function-name $functionName --region $region --cli-binary-format raw-in-base64-out `
    --payload "file://$payloadFile" --query FunctionError --output text --no-cli-pager $seedOut
$invokeExit = $LASTEXITCODE
$seedResult = Get-Content $seedOut -Raw
Remove-Item $payloadFile, $seedOut -ErrorAction SilentlyContinue
if ($invokeExit -ne 0 -or ($seedError -and $seedError -ne "None")) {
    Write-Host "  ERROR: seeding failed ($seedError): $seedResult" -ForegroundColor Red
    exit 1
}
Write-Host "  $seedResult" -ForegroundColor Green

# -----------------------------------------------------------------------------
# 4. Lab: engine, API, site
# -----------------------------------------------------------------------------
Write-Host ""
Write-Host "[4/5] Demo Lab..." -ForegroundColor Cyan
$labStack = "ResilienceReviewLab-$region"

# A re-run keeps the presenter's credentials: they live only in the Lab's CloudFront Function
# (base64 of user:password), so read them back from there rather than minting new ones.
# A Lab stack with no sign-in to keep counts as new and gets a generated password: none yet, a
# failed create (ROLLBACK_COMPLETE, *_FAILED, REVIEW_IN_PROGRESS; the CDK CLI deletes a
# ROLLBACK_COMPLETE stack before creating it again), or no BasicAuthFunctionName output.
function Get-LabStackField([string]$Query) {   # JMESPath under Stacks[0] -> its value, or "" when the stack is absent
    $ErrorActionPreference = "Continue"
    $value = aws cloudformation describe-stacks --stack-name $labStack --region $region `
        --query "Stacks[0].$Query" --output text --no-cli-pager 2>$null
    if ($LASTEXITCODE -ne 0 -or -not $value -or $value -eq "None") { return "" }
    return "$value".Trim()
}
function Get-CurrentLabCredentials([string]$FunctionName) {   # -> "user:password", or ""
    $ErrorActionPreference = "Continue"
    $codeFile = [System.IO.Path]::GetTempFileName()
    try {
        aws cloudfront get-function --name $FunctionName --stage LIVE --no-cli-pager $codeFile 2>$null | Out-Null
        if ($LASTEXITCODE -ne 0) { return "" }
        $m = [regex]::Match((Get-Content -Raw $codeFile), 'var expected = "Basic ([A-Za-z0-9+/=]+)";')
        if (-not $m.Success) { return "" }
        return [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($m.Groups[1].Value))
    } finally {
        Remove-Item $codeFile -Force -ErrorAction SilentlyContinue
    }
}
if (-not $LabPassword) {
    $labStatus = Get-LabStackField "StackStatus"
    $labAuthFunction = ""
    if ($labStatus -and $labStatus -notin @("ROLLBACK_COMPLETE", "REVIEW_IN_PROGRESS") -and $labStatus -notlike "*_FAILED") {
        $labAuthFunction = Get-LabStackField "Outputs[?OutputKey=='BasicAuthFunctionName'].OutputValue"
    }
    if ($labAuthFunction) {
        $current = Get-CurrentLabCredentials $labAuthFunction
        $sep = if ($current) { $current.IndexOf(":") } else { -1 }
        if ($sep -lt 1 -or $sep -eq $current.Length - 1) {
            Write-Host "  ERROR: $labStack exists, but its current password could not be read back." -ForegroundColor Red
            Write-Host "         Re-run with -LabPassword <current password> to keep it, or with a new one to change it." -ForegroundColor Red
            exit 1
        }
        $LabPassword = $current.Substring($sep + 1)
        if (-not $PSBoundParameters.ContainsKey("LabUser")) { $LabUser = $current.Substring(0, $sep) }
        Write-Host "  Keeping the Lab's current credentials (read from its CloudFront Function)."
    } else {
        if ($labStatus) { Write-Host "  $labStack ($labStatus) has no sign-in to keep: generating a new password." }
        $alphabet = "abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # pragma: allowlist secret
        $bytes = New-Object byte[] 16
        [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
        $LabPassword = -join ($bytes | ForEach-Object { $alphabet[$_ % $alphabet.Length] })
    }
}
& "..\..\shared\scripts\deploy-cdk.ps1" -CdkDirectory "cdk" -StackName $labStack -SkipBootstrap `
    -CdkContext ($context + @("labUser=$LabUser", "labPassword=$LabPassword"))
if ($LASTEXITCODE -ne 0) { exit 1 }
$labUrl = Get-StackOutput $labStack "LabUrl"
$siteBucket = Get-StackOutput $labStack "SiteBucketName"
$distributionId = Get-StackOutput $labStack "DistributionId"
# Shown now, not only in the summary, in case a later step fails. A re-run keeps them.
Write-Host "  Lab: $labUrl   user $LabUser   password $LabPassword" -ForegroundColor Green
Write-Host "  A re-run keeps these credentials; pass -LabPassword to change them." -ForegroundColor Yellow

# The gate before the content: an anonymous request to the site and to the API must be refused
# by the Basic Auth function (401 with WWW-Authenticate). Anything else stops the deploy here.
function Test-Gate([string]$Url) {
    try {
        Invoke-WebRequest -Uri $Url -Method Get -UseBasicParsing -TimeoutSec 15 -MaximumRedirection 0 -ErrorAction Stop | Out-Null
        return $false      # an anonymous success means there is no gate
    } catch {
        $response = $_.Exception.Response
        if (-not $response) { return $false }
        $auth = ""
        try { $auth = ($response.Headers.GetValues("WWW-Authenticate") -join ",") } catch { }
        if (-not $auth) { try { $auth = "$($response.Headers['WWW-Authenticate'])" } catch { } }
        return ([int]$response.StatusCode -eq 401 -and $auth -match "^Basic")
    }
}
Write-Host "  Checking that the Lab refuses anonymous requests..."
$gateDeadline = (Get-Date).AddMinutes(5)
$gate = $false
while ((Get-Date) -lt $gateDeadline) {
    if ((Test-Gate $labUrl) -and (Test-Gate "${labUrl}admin/status")) { $gate = $true; break }
    Start-Sleep -Seconds 10
}
if (-not $gate) {
    Write-Host "  ERROR: $labUrl did not answer an anonymous request with the Basic Auth 401 within 5 minutes." -ForegroundColor Red
    Write-Host "         The site is not uploaded. Check the CloudFront function of $labStack, then re-run." -ForegroundColor Red
    exit 1
}
Write-Host "  Anonymous requests get 401 (site and API)." -ForegroundColor Green

# Native commands write warnings to stderr; under "Stop", Windows PowerShell 5.1 turns a redirected
# stderr line into a terminating error. Run them under "Continue" and judge them by $LASTEXITCODE
# (the pattern shared/scripts/deploy-cdk.ps1 uses).
$frontendLog = Join-Path $PSScriptRoot "frontend-build.log"
$ErrorActionPreference = "Continue"
Push-Location frontend
try {
    if (Test-Path "package-lock.json") { $installVerb = "ci" } else { $installVerb = "install" }
    npm $installVerb --no-audit --no-fund *> $frontendLog
    $buildExit = $LASTEXITCODE
    if ($buildExit -eq 0) {
        npm run build *>> $frontendLog
        $buildExit = $LASTEXITCODE
    }
} finally { Pop-Location }
$ErrorActionPreference = "Stop"
if ($buildExit -ne 0) {
    Write-Host "  ERROR: the Lab site build failed (npm $installVerb or npm run build). Last lines of ${frontendLog}:" -ForegroundColor Red
    Get-Content $frontendLog -Tail 25
    exit 1
}
aws s3 sync frontend/dist "s3://$siteBucket" --delete --region $region --no-cli-pager | Out-Null
if ($LASTEXITCODE -ne 0) { Write-Host "  ERROR: uploading the Lab site to s3://$siteBucket failed." -ForegroundColor Red; exit 1 }
aws cloudfront create-invalidation --distribution-id $distributionId --paths "/*" --no-cli-pager | Out-Null
if ($LASTEXITCODE -ne 0) { Write-Host "  ERROR: the CloudFront invalidation for $distributionId failed." -ForegroundColor Red; exit 1 }
Write-Host "  Site published." -ForegroundColor Green

# -----------------------------------------------------------------------------
# 5. Skill: stays in the Agent Tools repository; fetched from main, packaged and registered in
#    the Agent Space through the Asset API for the agent type it declares (Chat).
# -----------------------------------------------------------------------------
Write-Host ""
Write-Host "[5/5] Skill $skillName from $skillRef..." -ForegroundColor Cyan
& "..\..\shared\devops-agent\agent-tools\deploy-skill.ps1" -Skill $skillName -Ref $skillRef `
    -AgentSpaceId $agentSpaceId -AgentSpaceRegion $agentRegion -AgentTypes $agentTypesToRegister
if ($LASTEXITCODE -ne 0) { exit 1 }

# -----------------------------------------------------------------------------
# Summary
# -----------------------------------------------------------------------------
$elapsed = [int]((Get-Date) - $startedAt).TotalMinutes
Write-Host ""
Write-Host "========================================" -ForegroundColor Green
Write-Host "  Deployment Complete! ($elapsed min)" -ForegroundColor Green
Write-Host "========================================" -ForegroundColor Green
Write-Host "  Demo Lab:         $labUrl" -ForegroundColor Cyan
Write-Host "  Sign in:          user $LabUser   password $LabPassword" -ForegroundColor Cyan
Write-Host "  Agent Space:      https://$agentSpaceId.aidevops.global.app.aws/  (id $agentSpaceId, $agentRegion)" -ForegroundColor Cyan
Write-Host "  Workload:         $ordersStack (table $tableName, $seedOrders orders)" -ForegroundColor Cyan
Write-Host "  Region:           $region   (recovery Region $recoveryRegionDeployed)" -ForegroundColor Cyan
Write-Host ""
Write-Host "  Skill:            $skillName registered in the Agent Space (agent types $($agentTypesToRegister -join ','))," -ForegroundColor Cyan
Write-Host "                    latest version, fetched from $skillRef" -ForegroundColor Cyan
Write-Host ""
Write-Host "  Next: open the Lab, inject a scenario, and ask in the Agent Space chat:" -ForegroundColor Yellow
Write-Host "        Our orders API runs in $region from the CloudFormation stack $ordersStack." -ForegroundColor Yellow
Write-Host "        How ready are we for a disaster, and where do we start?" -ForegroundColor Yellow
Write-Host ""
Write-Host "  Running cost about `$0.65/day. Tear down: .\destroy-all.ps1" -ForegroundColor Yellow
