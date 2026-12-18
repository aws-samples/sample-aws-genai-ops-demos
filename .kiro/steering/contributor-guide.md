---
inclusion: always
---

# Contributor Guide

## Mission

Build deployable code samples demonstrating practical GenAI applications for cloud operations. Every demo must work in any AWS account and region without modification.

## Operational Pillars

All demos align with one of five pillars:

- **operations-automation/** — Lifecycle tracking, model migrations, legacy system automation
- **security/** — Shift-left security, compliance automation, vulnerability detection
- **cost-optimization/** — GenAI spend control, cost visibility, budget management
- **observability/** — Incident analysis, anomaly detection, postmortems
- **resilience/** — Failure detection, recovery automation, capacity management

---

## Technology Stack

### GenAI Services

| Service | When to Use |
|---|---|
| **Amazon Bedrock** | All demos requiring GenAI capabilities |
| **Amazon Nova Models** | Default model choice (Lite/Pro/Premier) |
| **Amazon Bedrock AgentCore** | Multi-step workflows, tool integration, agent orchestration |
| **AWS Transform** | Documentation generation, code analysis, migration assessments |
| **MCP Servers** | Tool integration, Kiro Powers |

### Bedrock Model IDs

**NEVER hardcode region-prefixed model IDs** (e.g., `us.anthropic.claude-sonnet-4-6`). Use the shared utility to get the correct cross-region inference (CRIS) prefix for the deployment region:

```python
from shared.utils.aws_utils import get_bedrock_model_id

MODEL_ID = get_bedrock_model_id()  # Auto-prefixes based on region
```

For Lambdas, compute the model ID in the CDK stack and pass it as an environment variable:

```python
environment={"MODEL_ID": get_bedrock_model_id()}
```

See `shared/README.md` for full documentation on the region-to-prefix mapping.

### Infrastructure as Code

**AWS CDK is required** — TypeScript (preferred) or Python. No Terraform-only or CloudFormation-only demos.

Why CDK:
- Stack outputs enable deployment scripts to retrieve dynamic URLs
- Higher-level abstractions reduce boilerplate
- Consistency across all existing demos

#### Optional: a Terraform path on top of CDK

A demo MAY ship a Terraform deployment **in addition to** its CDK one (examples: `observability/saas-status-mcp`, `operations-automation/ai-dataset-training-audit`). CDK stays the primary, documented-first path; Terraform is a mirror for teams that standardize on it. If you ship one:

- **Layout**: a single root module next to the CDK code (`terraform/` or `infrastructure/terraform/`), one `.tf` file per CDK stack, plus `variables.tf`, `outputs.tf` and a committed `terraform.tfvars.example`. State, lock file, `terraform.tfvars` and any staging/zip directories go in `.gitignore`.
- **Scripts**: `deploy-all-terraform.ps1` and `deploy-all-terraform.sh` (or `<custom-name>-terraform.*` matching the CDK script name). Same rules as every deploy script: call the shared prerequisites script first, take the region from it (never hardcode), end with the same user-friendly summary as the CDK script.
- **Same result**: same resource names, same IAM boundaries, same outputs consumed by the frontend/scripts. Document that the two paths cannot be deployed side by side in one account and region.
- **No `cdk bootstrap` dependency**: the Terraform path must not need the CDK toolkit stack or CDK assets.
- **Teardown**: `terraform destroy` must remove everything the path created (manage Lambda log groups explicitly, `force_destroy` on demo buckets). Same rule as CDK: a path that leaves orphans fails validation.
- **Solution adoption tracking**: mandatory, see `solution-adoption-tracking.md`, "Terraform path". Terraform resources are invisible to the adoption dashboard; the path must create a zero-cost CloudFormation marker stack carrying the same tracking code and tags as the CDK main stack, with an `enable_deployment_metrics` opt-out.
- **What may stay CDK-only**: features built on CloudFormation-native constructs (StackSets, custom resource providers, CDK Pipelines). Say so in the README rather than half-porting them.
- **README**: Quick Start shows both paths ("Two IaC options — CDK (default) or Terraform. Both produce the same result."), plus Terraform-specific prerequisites, manual run and cleanup.

### Scripting & Deployment

- **PowerShell + Bash**: Must provide both for every demo
- **Python 3.12+**: Backend services, agents, data processing
- **TypeScript/Node.js 20+**: CDK infrastructure, frontend apps

### Frontend Technologies

- **React**: Complex interactive UIs
- **Vanilla JavaScript**: Simple portals and demos
- **Cloudscape Design System**: AWS-native UI components
- **Classic Stylesheets**: Retro-themed demos (see `classic-stylesheets-implementation-guide.md`)

---

## Project Structure

### Repository Layout

```
sample-genai-ops-demos/
├── [pillar-name]/
│   └── [demo-name]/
│       ├── README.md
│       ├── ARCHITECTURE.md
│       ├── deploy-all.ps1
│       ├── deploy-all.sh
│       ├── infrastructure/
│       │   └── cdk/
│       │       ├── app.py | app.ts      # Tracking goes here
│       │       ├── lib/
│       │       ├── requirements.txt | package.json
│       │       └── cdk.json
│       ├── frontend/                    # If applicable
│       ├── src/
│       └── power/                       # If Kiro Power
├── shared/
│   ├── scripts/
│   │   ├── check-prerequisites.ps1
│   │   ├── check-prerequisites.sh
│   │   ├── deploy-cdk.ps1
│   │   └── deploy-cdk.sh
│   └── utils/
│       ├── aws_utils.py
│       ├── aws-utils.ts
│       └── aws-utils.sh
└── .kiro/
    ├── steering/
    └── hooks/
```

### Naming Conventions

| Type | Convention | Examples |
|---|---|---|
| Demo directories | kebab-case | `ai-password-reset-chatbot`, `ai-chaos-engineering-with-fis` |
| Python files | snake_case | `data_extractor.py`, `aws_utils.py` |
| TypeScript files | kebab-case | `api-stack.ts`, `aws-utils.ts` |
| CDK Stack IDs | PascalCase + region | `PasswordResetInfra-${region}` |
| CDK Construct IDs | PascalCase | `PasswordResetInfra`, `LifecycleTrackerRuntime` |

### Required Files for Every Demo

1. `README.md` — deployment instructions, prerequisites, cost estimate
2. `ARCHITECTURE.md` — architecture diagram and design (at demo root or in `docs/`)
3. `deploy-all.ps1` — PowerShell deployment (or custom name for operational tools)
4. `deploy-all.sh` — Bash deployment (or matching custom name)
5. Solution adoption tracking in CDK app file
6. `.gitignore` including `cdk.out*`

**Keep the catalog in sync.** When you add, rename, or remove a demo, update the demo catalog in both `llms.txt` (the repo's LLM-friendly index) and `README.md` so they don't drift from the actual set of demos.

### Deploy Script Exemption (`.no-deploy`)

Demos that are local tools with no AWS infrastructure to deploy may opt out of deployment scripts by placing a `.no-deploy` file at the demo root. The file must contain a one-line explanation of why scripts aren't needed.

**Valid use cases:**
- MCP servers installed via `uvx` or `pip`
- Local CLI tools that don't deploy AWS resources
- Kiro Powers with no cloud infrastructure

**Not valid for:**
- Demos that deploy CDK/CloudFormation resources (these always need scripts)
- Demos with AWS infrastructure of any kind

The CI workflow will flag PRs using `.no-deploy` with a `deploy-exempt` label for maintainer review. All other required files (README, ARCHITECTURE, tracking) still apply.

---

## Demo Validation (`validation.yaml`)

Every deployable demo SHOULD ship a `validation.yaml` at its **demo root**. This file
teaches the internal demo-validation system how to deploy, verify, and destroy the demo
in a test AWS account. Demos exempted via `.no-deploy` do not need one.

**How it's used:** a maintainer manually triggers the `demo-cdk-validation.yml` GitHub
Actions workflow with a demo's folder path. The workflow runs on GitHub-hosted runners
using OIDC, reads that demo's `validation.yaml`, and drives an end-to-end
**deploy → verify → destroy** cycle against a test AWS account.

A starter template is available at `shared/templates/validation.yaml.example` — copy it
into your demo folder and edit the values.

### Schema

| Key | Type | Required | Default | Description |
|---|---|---|---|---|
| `deploy_command` | list | ✅ | — | The demo's own deploy command argv, run from the demo folder (e.g. `["./deploy-all.sh"]`) |
| `setup_commands` | list of lists | ❌ | — | Command argv(s) run from the demo folder **before** `deploy_command`, to establish prerequisites the deploy path can't be trusted to establish itself (see "Python CDK demos" below) |
| `destroy_command` | list | ❌ | `["npx", "-y", "cdk", "destroy", "--force", "--no-cli-pager"]` | Teardown command argv |
| `destroy_subdir` | string | ❌ | `"infrastructure/cdk"` | Subdirectory (under the demo folder) to run the destroy command from |
| `stacks` | list | ✅ (for deterministic verify) | — | CloudFormation stack name(s) to confirm deployed, then confirm destroyed. Use the region-suffixed stack IDs already required elsewhere in this guide |
| `region` | string | ❌ | ambient region | Region the demo deploys to |
| `pythonpath_repo_root` | bool | ❌ | `false` | Set `true` when the CDK `app.py` imports the repo's `shared/` package, so the direct-`cdk destroy` path (which bypasses the shared scripts) can still import `shared` — see "Python CDK demos" below |
| `verify` | string | ❌ | `"deterministic"` | `"deterministic"` or `"agent"` — see below |
| `notes` | string | ❌ | — | Gotchas for maintainers (e.g. "needs Bedrock Claude access enabled") |

### Choosing a `verify` mode

- **`deterministic`** — use when whether the demo "really works" depends on something
  CI cannot drive itself (a manually enabled Bedrock model, a Slack webhook, AWS Ops Agent
  registration, AWS Transform). The only reliable signal here is that the demo **deployed
  and destroyed cleanly** — the stack(s) in `stacks` reach `CREATE_COMPLETE` and are later
  confirmed gone.
- **`agent`** — use for self-contained demos where functional success is checkable, but
  too demo-specific to hardcode into the validation system. An agent reads the demo's
  README and performs functional checks beyond "did the stack deploy."

  > **Note:** `agent` verification is a planned capability. Until it exists, `verify: agent`
  > falls back to the same deterministic deploy/destroy check as above.

### Python CDK demos: declare your own deps (failure-derived)

If a demo deploys via the shared `shared/scripts/deploy-cdk.sh`, add a `setup_commands`
entry installing the demo's own `infrastructure/cdk/requirements.txt` **before**
`deploy_command` runs:

```yaml
setup_commands:
  - ["pip", "install", "-r", "infrastructure/cdk/requirements.txt"]
```

This is **not** redundant with the shared script's own install. That script installs the
Python CDK deps under `set +e` with both attempts silenced:

```bash
set +e
pip3 install -r requirements.txt -q 2>/dev/null
if [ $? -ne 0 ]; then
    pip3 install -r requirements.txt -q --break-system-packages 2>/dev/null
fi
set -e
...
echo -e "...OK: Python CDK dependencies installed"
```

Because both `pip3` attempts pipe stderr to `/dev/null` and the block runs under `set +e`,
a failed install is invisible and non-fatal — the script prints `OK: Python CDK
dependencies installed` and proceeds to `cdk deploy` regardless. On a clean runner that
leaves `aws_cdk` uninstalled, and `cdk deploy` (which synths via `python3 app.py`) then
fails with `ModuleNotFoundError: No module named 'aws_cdk'`.

This is **failure-derived knowledge**: you cannot infer it by reading the demo, because the
script reports success even when the install failed. It surfaces only by running the deploy
on a clean runner. So the dependency must be **declared** in `setup_commands` rather than
assumed to be handled by the deploy path.

Relatedly, set `pythonpath_repo_root: true` for any demo whose CDK `app.py` imports the
repo's `shared/` package (e.g. `from shared.utils import get_region`). The deploy path is
fine — `deploy-cdk.sh` exports `PYTHONPATH="$REPO_ROOT"` before `cdk deploy` — but the
`destroy` step runs `npx cdk destroy` directly, bypassing the shared scripts, and re-synths
`app.py` with no `PYTHONPATH`; without the flag that import fails with `ModuleNotFoundError:
No module named 'shared'` and destroy fails even though deploy succeeded.

### Example

`security/ai-incident-response-playbook-builder/validation.yaml`:

```yaml
deploy_command: ["./build-playbooks.sh"]
stacks:
  - "PlaybookBuilderStack-<region>"
verify: deterministic
notes: "Needs Bedrock Claude model access enabled in the test account before running."
```

### Teardown is first-class

Cleanup is not optional. A demo that deploys successfully but **cannot be cleanly
destroyed is treated as a failed validation** — not a partial pass. Before shipping a
`validation.yaml`, confirm that `cdk destroy` (or your custom `destroy_command`) actually
removes every resource the deploy created. A demo that leaves orphaned resources behind
fails validation even if the deploy itself succeeded.

---

## Implementation Patterns

### Region Detection

**NEVER hardcode regions.** Use shared utilities everywhere.

Priority order (matches AWS CLI):
1. `AWS_DEFAULT_REGION` or `AWS_REGION` environment variable
2. `aws configure get region`
3. Fallback to `us-east-1` only if nothing configured

**Python** (`shared/utils/aws_utils.py`):
```python
from shared.utils import get_region, get_account_id
region = get_region()
```

**TypeScript** (`shared/utils/aws-utils.ts`):
```typescript
import { getRegion, getAccountId } from '../../../../shared/utils/aws-utils';
const region = getRegion();
```

**PowerShell** (via shared prerequisites):
```powershell
& "..\..\shared\scripts\check-prerequisites.ps1"
# Region available in $global:AWS_REGION
```

**Bash** (via shared prerequisites):
```bash
source ../../shared/scripts/check-prerequisites.sh
# Region available in $AWS_REGION
```

**Global services follow the partition, not a literal region.** AWS Health, AWS Support, IAM and similar have one endpoint per partition; writing `region_name="us-east-1"` for them is still a hardcoded region (it breaks in GovCloud and China). Derive the endpoint from the deployment region's partition:

```python
partition = boto3.session.Session().get_partition_for_region(region)
health = session.client("health", region_name=f"{partition}-global")            # pseudo-region resolved by botocore
SUPPORT_HOME = {"aws": "us-east-1", "aws-cn": "cn-north-1", "aws-us-gov": "us-gov-west-1"}
support = session.client("support", region_name=SUPPORT_HOME.get(partition, region))
```

### CDK Stack Naming

**MUST include region suffix** in all stack IDs to prevent global resource conflicts:

```python
# Python
MyStack(app, f"MyStack-{region}", env={"region": region})
```

```typescript
// TypeScript
new MyStack(app, `MyStack-${region}`, { env: { region } });
```

### Solution Adoption Tracking

**Tracking ID**: `uksb-do9bhieqqh`. Add it to the CDK **app file** (`app.py` or `app.ts`), on the **main stack only** (one tracked stack per demo, never in a stack class constructor), as `description="Brief description (uksb-do9bhieqqh)(tag:kebab-case-demo-name,pillar-name)"`.

`solution-adoption-tracking.md` is the source of truth for tracking: it carries the app-file examples, the common mistakes, the current demo tags, and the Terraform marker-stack path. Follow it for anything beyond the one-liner above rather than duplicating its rules here.

### Import Patterns

**Python**:
```python
# Standard library
import json
import os

# Third-party
import boto3
from aws_cdk import Stack, aws_lambda as lambda_

# Shared utilities (clean package-style)
from shared.utils import get_region, get_account_id

# Local
from .constructs import MyConstruct
```

- ✅ `from shared.utils import get_region`
- ❌ `sys.path.insert()` or path manipulation
- CDK deployment scripts set `PYTHONPATH` automatically

#### Agent containers: the shared-utils exception

Code that runs **inside an AgentCore/Docker container** (e.g. `agent.py` and its
helpers) cannot import from `shared/utils/` — the shared module lives outside the
image build context, so `from shared.utils import ...` fails at runtime in the
container.

For container code only, the sanctioned pattern is:

1. Ship a **container-local copy** named `aws_utils.py` at the demo/agent root so
   it is inside the build context.
2. Keep it in sync with `shared/utils/aws_utils.py` (same function names and
   behavior). When you fix a bug in one, fix it in the other.
3. `sys.path` manipulation to import that local copy **is allowed here** — this is
   the one exception to the "no `sys.path.insert()`" rule above, which otherwise
   still applies to CDK and deployment code.

This keeps "use shared utilities everywhere" intact for CDK/deploy code while
giving container code a documented, consistent path instead of per-demo
precedent. Existing examples: `ai-password-reset-chatbot/agent/aws_utils.py`,
`ai-load-test-generation-with-dlt/aws_utils.py`.

> Note: hand-copied files can drift (an APAC CRIS-prefix bug once diverged
> between copies). Until a build-time copy mechanism exists, treat syncing these
> copies as part of any change to the shared util.

**TypeScript**:
```typescript
import * as cdk from 'aws-cdk-lib';
import { Construct } from 'constructs';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import { getRegion, getAccountId } from '../../../../shared/utils/aws-utils';
```

### Deployment Scripts

**Naming:**
- `deploy-all.ps1` / `deploy-all.sh` — infrastructure deployment demos (user deploys, then interacts)
- Custom descriptive names (`generate-docs.ps1`, `assess-graviton.ps1`) — deploy-and-run tools that execute an operation

**Shared prerequisites** (always call first):
```powershell
& "..\..\shared\scripts\check-prerequisites.ps1" -RequiredService "agentcore" -MinAwsCliVersion "2.31.13"
```

```bash
source ../../shared/scripts/check-prerequisites.sh agentcore 2.31.13
```

#### Container engine — Docker or Finch (`--require-docker` / `-RequireDocker`)

A demo that builds a container image locally (a CDK `DockerImageAsset`, a Terraform-path `docker build`/`docker push`, or `sam build --use-container`) must pass `--require-docker` (`-RequireDocker` on PowerShell) to the shared prerequisites check. That check accepts **either Docker or Finch** as the running engine — it probes `docker info`, then `finch info`.

**Finch caveat (failure-derived):** CDK and SAM shell out to a binary literally named `docker`, so a running Finch engine alone is enough for the prerequisites check but not for the *build* step. On a Finch-only machine the user must also point the tooling at Finch for the deploy:

- **CDK**: `export CDK_DOCKER=finch` (bash) / `$env:CDK_DOCKER = "finch"` (PowerShell), or a `docker`→`finch` shim on `PATH`.
- The prerequisites check prints this hint when it detects Finch rather than Docker.

Demos that build the image **in the cloud** (CodeBuild → ECR, as several demos do) need no local engine at all and should not pass `--require-docker`.

**Docker-free `cdk destroy`.** `cdk destroy` re-synthesizes the app, which re-evaluates a `DockerImageAsset` and can trigger a local image build on teardown. Give the stack an `imageTag` context escape hatch (reference an existing ECR image when `-c imageTag=<tag>` is set, build the asset otherwise) and run destroy with `-c imageTag=destroy`. Do **not** use `-c aws:cdk:bundling-stacks=[]`: the current CDK CLI rejects user-provided `aws:`-prefixed context keys (`User-provided context cannot use keys prefixed with 'aws:'`), which aborts the destroy.

**Shared CDK deployment** (always, one call per stack). Never call `cdk deploy`, `cdk bootstrap` or `cdk destroy` directly from a demo script:
```powershell
& "..\..\shared\scripts\deploy-cdk.ps1" -CdkDirectory "infrastructure/cdk" -StackName "MyStack-$region"
if ($LASTEXITCODE -ne 0) { exit 1 }
```

```bash
../../shared/scripts/deploy-cdk.sh --cdk-directory "infrastructure/cdk" --stack-name "MyStack-$region"
```

The shared script owns dependency install, the `import aws_cdk` check, `PYTHONPATH` for `shared/`, bootstrap, `--no-cli-pager`, `--context` forwarding and exit codes. Reimplementing any of that in a demo is how platform bugs ship: the IAM assistant (#165) hardcoded `.venv/bin/python3 app.py` in `cdk.json` and never deployed on Windows, where a venv has `Scripts\python.exe` and no `bin/`. Subsequent stacks use `-SkipBootstrap` / `--skip-bootstrap`; teardown is `-DestroyStack` / `--destroy`.

**`cdk.json` `app` is platform-neutral**: `python3 app.py` (Python) or `npx ts-node --prefer-ts-exts bin/app.ts` (TypeScript). Never a virtualenv path, never a `.venv` the demo creates itself; the shared script installs the CDK deps into the interpreter that `python3` resolves to. Read stack outputs back with `aws cloudformation describe-stacks --query "Stacks[0].Outputs[?OutputKey=='Key'].OutputValue" --output text` (no `--outputs-file`, no `jq`).

**Deployment output** — every script MUST end with a user-friendly summary:
```powershell
Write-Host "========================================" -ForegroundColor Green
Write-Host "  Deployment Complete!" -ForegroundColor Green
Write-Host "========================================" -ForegroundColor Green
Write-Host "  Open the demo: $websiteUrl" -ForegroundColor Cyan
Write-Host "  Region:        $region" -ForegroundColor Cyan
```

**SkipSetup flag** — ONLY for deploy-and-run operational tools (not `deploy-all` scripts):
- PowerShell: `[switch]$SkipSetup` parameter
- Bash: `-s|--skip-setup` flag
- Purpose: skip deployment on subsequent runs, only execute the operation

**Optional stacks take their inputs from `--context`, never from `cdk.json`.** Account ids, organization root/OU ids or any deployment-specific value must not be committed. The shared `deploy-cdk` scripts forward them:
```powershell
& "..\..\shared\scripts\deploy-cdk.ps1" -CdkDirectory "cdk" -StackName "MyDemoOrg-$region" -SkipBootstrap -CdkContext "orgTargets=$OrgTargets"
```
```bash
../../shared/scripts/deploy-cdk.sh --cdk-directory "cdk" --stack-name "MyDemoOrg-$region" --skip-bootstrap --cdk-context "orgTargets=$ORG_TARGETS"
```
In `app.ts` / `app.py`, instantiate the optional stack only when its context key is present, so the default synth never depends on it.

### Multi-Account Deployments (hub-and-spoke)

Single-account is always the default: a user deploying into one account must not have to know that multi-account exists. When a demo can also work across an AWS Organization, follow the pattern established by the lifecycle tracker, now maintained at [awslabs/support-solutions-aws](https://github.com/awslabs/support-solutions-aws/tree/main/Operations/service-lifecycle-tracker) (#143, #144):

1. **Opt-in flag**: `deploy-all.ps1 -MultiAccount [-OrgTargets r-...,ou-...]` / `deploy-all.sh --multi-account [--org-targets ...]`. Not `-SkipSetup`, not a second script.
2. **Preflight first, read-only**: call `shared/scripts/check-org-access.ps1|.sh` and branch on its exit code. `0`: deploy the rollout stack. `3`: deploy the hub, skip the rollout, print the one command a management-account admin runs. `2`: stop with the fix it printed and point to the manual account list. It prints the exact management-account commands; never try to fix org-level settings from a deploy script.
3. **Hub and spoke**: the account you deploy into is the hub. It lists accounts with AWS Organizations and assumes one **read-only spoke role** with a fixed name in each member account. Scan/read actions live in one file (`cdk/lib/scan-permissions.ts`-style single source) used by both the hub role and the spoke role so they cannot drift.
4. **Spoke trust**: trust the hub *account root* with an `aws:PrincipalArn` condition on the hub role's fixed name (optional `sts:ExternalId`). Trusting the role ARN directly fails when the hub role does not exist yet, and would break when it is recreated.
5. **Rollout = StackSet, one source of truth**: an `Org` stack with a service-managed, auto-deploying `CfnStackSet` targeting the root/OUs (hub excluded with `accountFilterType: DIFFERENCE`), whose `TemplateBody` is the Spoke stack synthesized in-process. Synthesize Spoke (and Org) with `cdk.BootstraplessSynthesizer()`: plain IAM, no `cdk bootstrap` in member accounts. Accept `--context hubAccountId=` so the management account can run the Org stack on behalf of a hub that is not a StackSets delegated administrator.
6. **Tracking**: Spoke and Org stacks carry **no** tracking tag; the main stack of the demo keeps the only one.
7. **Blast radius**: per-account work is one unit (durable step, map cell) per (account, region, unit). One unreachable account fails its own units only and is reported (`accounts_failed`), never the run; never delete/reconcile data of a scope that was not processed successfully.
8. **Data model**: rows carry `account_id` / `account_name`; keys include the account and the region (`<kind>#<account>#<region>#<id>`), otherwise the same identifier in two accounts overwrites itself.
9. **Manual fallback**: document how to deploy the Spoke stack by hand in each account and configure an explicit account list, for users without Organizations access or with a handful of accounts.

### Frontend Configuration

**Never hardcode** API endpoints or environment-specific values.

**Option 1: Vite** (React/complex apps) — generate `.env.production.local` at deployment
**Option 2: Runtime config** (vanilla JS) — generate `config.js` at deployment:
```powershell
$configContent = @"
window.APP_CONFIG = { apiBaseUrl: '$apiEndpoint' };
"@
$configContent | Out-File -FilePath "frontend/config.js" -Encoding UTF8
```

---

## Technical Constraints

### Cross-Platform Compatibility
- **Must work on Windows** (PowerShell primary shell)
- Provide both `.ps1` and `.sh` deployment scripts
- Use `python` (not `python3`) in PowerShell scripts
- Test on Windows before considering complete

### Security Requirements
- No hardcoded credentials or account-specific values
- No hardcoded regions
- No hardcoded API endpoints
- Use Secrets Manager or environment variables for sensitive data

#### Placeholder & example-secret convention

When a demo needs to *show* where a secret, token, or webhook goes — in a README,
config sample, seed script, or comment — the placeholder MUST NOT be shaped like a
real credential. Secret scanners (detect-secrets, git-secrets) flag on the **value's
shape** (a provider URL, a high-entropy string, a known token prefix), not on the
surrounding words. A realistic-looking fake is therefore indistinguishable from a
leak: it trips the scanner *and* trains readers to paste real secrets in that exact
spot.

Rules:

- **Use an angle-bracket, UPPER_SNAKE_CASE token for the secret itself:**
  `<SLACK_WEBHOOK_URL>`, `<API_TOKEN>`, `<DB_PASSWORD>`, `<GITHUB_TOKEN>`. Angle
  brackets + uppercase carry no entropy and read unambiguously as "fill this in."
- **Never embed a fake secret inside a real provider URL or real value shape.** Not
  `https://hooks.slack.com/services/T00/B00/xxx`, not `xoxb-...`, not `sk-...`, not a
  40-char hex/base64 blob. Those are exactly the patterns scanners hunt for. Write the
  whole thing as the token instead: `slackWebhookUrl: "<SLACK_WEBHOOK_URL>"`.
- **For env/config, prefer an environment-variable reference** over any literal:
  `${SLACK_WEBHOOK_URL}` (shell) / `process.env.SLACK_WEBHOOK_URL` (code).
- **Illustrative hostnames/emails** should use the RFC-2606 reserved domains
  (`example.com`, `example.org`, `user@example.com`) — these are already
  scanner-safe.

If a genuine false positive still slips through (e.g. a test fixture that must contain
a value-shaped string), audit it, then add `# pragma: allowlist secret` (or
`// pragma: allowlist secret`) at the end of that line. Files that can't carry a
comment (docs) get a rule + path entry under `global_settings.suppressions` in
`.ash/.ash.yaml`, with a reason; never a line-number entry, which breaks when code
moves. Do not silence it by disabling a detect-secrets plugin or excluding a path,
which would blind the scanner to real secrets of that type going forward.

#### Package references

- Install a demo's own package from the repository (a local path, `--from .`, or a pinned source reference), never by registry name. An unregistered name can be claimed by anyone.
- Sample code is not published to public registries. Set the `Private :: Do not Upload` classifier in `pyproject.toml` and `"private": true` in `package.json`.
- Every third-party package name in configs, scripts and docs must resolve on its registry. CI checks this.

#### Security scan and merge gate

A PR can't merge if it adds a **new** high or critical finding (any scanner except
Checkov) or a new secret; existing findings never block. Each one shows as an
annotation on the changed line. Fix it, or add the scanner's inline comment with a
reason:

| Scanner | Comment |
|---|---|
| Bandit | `# nosec B310 - reason` |
| detect-secrets | `# pragma: allowlist secret` |
| Semgrep / Opengrep | `# nosemgrep: <full.rule.id>` (reason in a separate comment) |
| Checkov | `# checkov:skip=CKV_AWS_116: reason` |

Each comment silences its own scanner only. Reviewers check the reason in the diff.

### Cross-Account Compatibility
- Must work in any AWS account without modification
- Must work in any AWS region (where services are available)
- Use CDK `this.region` and `this.account` for dynamic values

### Code Quality
- Demo-quality: safe and deployable, not production-grade
- Basic error handling and logging
- Clear documentation and comments
- AWS security best practices
- Include troubleshooting guidance
- Cost documentation with estimates
- **Say what was not checked.** When a result depends on something per account (a Support plan for the Health API, an opt-in, a quota), record the per-account outcome and show it next to the result, so an empty badge reads "not checked" and not "nothing found". Example: the Health cross-check needs a Business-tier plan *in the account being checked*; the lifecycle tracker (now maintained upstream) infers each account's Support tier the way AWS documents it (ceiling of `support:DescribeSeverityLevels`: exception → Basic, `normal` → Developer, `urgent` → Business tier, `critical` → Enterprise tier) and displays it with an (i) explaining why.

---

## README Standardization

All demo READMEs must end with these sections (exact wording):

```markdown
## Contributing

We welcome community contributions! Please see [CONTRIBUTING.md](../../CONTRIBUTING.md) for guidelines.

## Security

See [CONTRIBUTING](../../CONTRIBUTING.md#security-issue-notifications) for more information.

## License

This library is licensed under the MIT-0 License. See the [LICENSE](../../LICENSE) file.
```

Never create separate CONTRIBUTING.md or LICENSE files in demo directories.

---

## Writing (user-facing copy)

Applies to any string a user sees: welcome bubbles, chat prompts, button labels, input placeholders, empty-state messages, error messages, tooltips, in-app help, and README examples that quote UI copy. These rules apply to app and UI copy only. Deploy-script console output (for example, the `Deployment Complete!` banner) follows the Deployment Scripts section instead. For component choices, see the [Cloudscape components](https://github.com/cloudscape-design/components) repository.

### Do

- **Use sentence case** for headings, labels, and buttons. `Analyze findings`, not `Analyze Findings`.
- **Use imperative voice on prompts and buttons.** `Choose a suggestion`, `Ask a question`, `Save changes`.
- **Refer to the AI as a "generative AI assistant"** and to its outputs as "responses" (not "answers", not "AI", not "the model").
- **Use Cloudscape `Icon`, `StatusIndicator`, `Badge`, or `Alert`** for anything that conveys state or emphasis. These are localized, themed, and accessible by default.
- **Describe location structurally, not directionally.** `In the suggestions row`, not `below`. `On the toolbar`, not `above`.

### Don't

- **No exclamation marks.** `Deployment complete`, not `Deployment complete!`. `Your IAM posture is clean` reads confident enough without the mark; on a false-clean state (see #171) it reads as misleading enthusiasm.
- **No "click".** It's device-dependent — assistive tech, mobile, keyboard-only users. Use `choose`, `select`, or the imperative form of the action (`Save`, `Delete`, `Open`).
- **No directional words in copy.** `above`, `below`, `left`, `right`, `here` all break for screen-reader users and for anyone whose layout differs (responsive breakpoints, RTL locales). Refer to the element by name (`the Data sources row`) or by role (`the toolbar`).
- **No "please".** It reads as apologetic, adds no information, and often signals a message that could just say what's needed. `Try again` beats `Please try again`. `Sign in to continue` beats `Please sign in to continue`.
- **No terminal punctuation on placeholders.** Input placeholders are prompts, not sentences. `Ask a question`, not `Ask a question.` or `Ask a question…`.
- **No emoji or glyphs in copy.** `✓`, `⚠`, `⛔`, `🔒`, `🎉`, `👉` — all of them. Use a Cloudscape component that carries the same meaning (`<StatusIndicator type="success|warning|error|info">`, `<Icon name="lock-private" />`, `<Alert type="info">`). These are announced correctly by screen readers; glyphs are either announced as their Unicode name or skipped entirely.
- **No "we"/"our"/"us" for the product.** The assistant is a tool, not a team. Say what happens, not who does it. `Findings are saved to S3`, not `We save your findings to S3`.

### Terminology quick reference

| Prefer | Avoid |
|--------|-------|
| generative AI assistant | AI, chatbot, the model, the bot |
| response | answer, reply |
| sign in / sign out | login / logout / log in |
| choose / select | click, tap, press |
| Data sources row | the row below / the pill row above |

### When you're not sure

- The Cloudscape docs have a searchable component library — if you're writing a status label, a badge, a form control, a callout, there is almost certainly a Cloudscape component that carries the right accessibility and localization semantics. Prefer it over a hand-rolled `<div style={{…}}>` with plain text.
- Read the string out loud. If it sounds like something a customer would want to skip (`Please note that…`), delete the throat-clearing. If it sounds like something that needs a `!` to be a valid sentence, the sentence needs a rewrite.

---

## Anti-Patterns

❌ **Don't:**
- Hardcode region names anywhere
- Use stack IDs without region suffix
- Hardcode API endpoints in frontend code
- Put solution tracking in stack classes (use app files)
- Ship a Terraform-only or CloudFormation-only demo (CDK is the primary path; Terraform may only be added on top of it)
- Ship a Terraform path without the CloudFormation tracking marker stack (the deployment would be invisible to adoption metrics)
- Commit `cdk.out*` directories
- Call `cdk deploy` / `cdk bootstrap` / `cdk destroy` directly from a demo script (use `shared/scripts/deploy-cdk`)
- Create a demo-local `.venv` for CDK, or point `cdk.json` `app` at a virtualenv interpreter
- Duplicate region detection logic
- Add `-SkipSetup` to `deploy-all` scripts
- End deployment scripts silently without showing outputs
- Use `python3` in PowerShell scripts (Windows uses `python`)
- Create separate CONTRIBUTING.md or LICENSE in demo directories
- Hardcode `us-east-1` for global services (derive the endpoint from the partition)
- Commit account or organization ids in `cdk.json` (pass them with `-CdkContext` / `--cdk-context`)
- Make multi-account the default, or require `cdk bootstrap` in member accounts
- Put a tracking tag on Spoke/Org stacks
- Write example secrets/webhooks in a real value shape (e.g. `hooks.slack.com/services/T00/B00/x`) — use an angle-bracket token like `<SLACK_WEBHOOK_URL>`
- Silence a scanner false positive by disabling a detect-secrets plugin or excluding a path (blinds it to real secrets) — audit it and add an inline `pragma: allowlist secret` comment instead
- Suppress a finding by line number in `.ash/.ash.yaml` (breaks as soon as code moves) — use an inline comment, or rule + path for docs
- Run `uvx`, `pipx run`, `npx` or `pip install` on a package name the repo does not publish and own (use a local path, `--from .`, or a pinned source reference)
- Write user-facing copy with exclamation marks, "click", directional words ("below"/"above"), or "please" (see Writing section)
- Put emoji or Unicode glyphs (✓, ⚠, ⛔, 🔒, 🎉) in UI copy — use a Cloudscape `StatusIndicator` / `Icon` / `Alert` instead

✅ **Do:**
- Use shared utilities for region/account detection
- Include region suffix in CDK stack IDs
- Generate frontend configuration at deployment
- Place tracking in CDK app files only
- Gitignore all CDK output directories
- Use shared prerequisites scripts
- Deploy every stack through `shared/scripts/deploy-cdk.ps1` / `.sh` and check its exit code
- End scripts with user-friendly deployment summary
- Test on Windows before submitting
- Gate multi-account behind `-MultiAccount` / `--multi-account` and run `check-org-access` first
- Keep hub and spoke permissions in one source file
- Report per-account outcomes ("not checked" vs "nothing found")
- Use angle-bracket `<UPPER_SNAKE>` tokens (or `${ENV_VAR}` refs) for example secrets, and `example.com` for illustrative hosts
- Write imperative, no-terminal-punctuation prompts (`Ask a question`, `Choose a suggestion`) and use Cloudscape `StatusIndicator` / `Icon` / `Alert` for status and emphasis
