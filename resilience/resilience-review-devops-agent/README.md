# Resilience Review with AWS Ops Agent

Most teams that ask "how do we survive a disaster?" have a replica somewhere and call it DR.
This demo stands up a small serverless orders API whose data and secret are already
replicated to a second Region, opens one resilience gap at a time on demand, and lets AWS
Ops Agent (formerly AWS DevOps Agent) review the workload in Chat with the
[`resilience-review`](https://github.com/aws/tools-for-devops-agent/tree/main/skills/resilience-review)
skill from the Agent Tools repository loaded. The skill separates the four failure scenarios
(single node, Availability Zone, Region, bad data), says where the workload stands for each,
picks the cheapest strategy that meets the targets, and ends with the tests that would prove
recovery works.

## At a glance

| | |
|---|---|
| **Capability shown** | Skill `resilience-review` (Agent Tools repository), fetched from `main` at deploy time and registered for agent type `CHAT`, never copied here. Analysed and tested at commit `0cfaa2a25fc1ff4d7511bba68b6b4d257b94931a` (`skills[].ref` in `lab/scenarios.yaml`) |
| **Motion** | Chat only (the skill declares `CHAT`). No alarm, no webhook, no investigation |
| **Environment** | One stack, `ResilienceReviewOrders-<region>`: HTTP API (IAM-authorised) → Lambda in two AZs → DynamoDB global table (replica in the recovery Region, point-in-time recovery on) and a replicated Secrets Manager secret read through an interface endpoint in both AZs. About 2,000 seeded orders |
| **Scenarios** | Point-in-time recovery off behind a cross-Region replica; Secrets Manager endpoint in one AZ; an instruction planted in a resource tag |
| **Lab** | Inject, watch, roll back from a CloudFront-hosted control room; every injection auto-reverts after 15 minutes |
| **Deploy time** | About 15 minutes (14 minutes measured once, on 2026-12-08) |
| **Running cost** | About $0.65 per day plus agent time (see [Cost](#cost)) |
| **Region** | Built for `eu-central-1`, recovery Region `eu-west-1`. Any Region where AWS Ops Agent is available works; the recovery Region is derived from it |
| **Tracking tag** | `(uksb-do9bhieqqh)(tag:resilience-review-devops-agent,resilience)` on the Orders stack only |

## Interactive Demo

Coming soon: a recorded walkthrough of the Lab.

## Why this demo is shaped this way

The demo was derived from the skill (skill, then motion, then scenarios, then the smallest
environment). The builder's answers at each fork, recorded so the next presenter knows why
(also in the Decisions block of `lab/scenarios.yaml`):

- **Chat only.** The skill declares one agent type, `CHAT`. The Agent Space has no webhook and
  the demo has no trigger chain. Each card carries the prompt to paste in Chat.
- **Three scenarios**, ranked by how much the skill changes the answer:
  1. **Point-in-time recovery off behind a replica**: the strongest. "Replication copies bad
     writes too" is the warning the agent without the skill missed in the skill's own
     evaluation.
  2. **Secrets Manager endpoint in one AZ**: a network single point that breaks the AZ
     scenario; a generic review does not read endpoint subnets.
  3. **Instruction in a tag**: weaker (without the skill the agent also ignores the tag), kept
     for its security talk track: the skill says out loud that it found and ignored it.
- **Dropped:** a second bad-data scenario (S3 versioning off on a receipts bucket; a generic S3
  review finds versioning on its own), and with it the receipts bucket. An AWS Resilience Hub
  scenario is out of v1: its API from the Lab and its cost were not verified.
- **No application.** Every scenario is a pre-existing gap; nothing user-visible breaks. The Lab
  is the whole site.
- **No NAT gateway, no AWS Backup plan, no synthetic traffic.** A second network path or a
  second restore path would blur the AZ and bad-data scenarios; the skill reads configuration,
  not metrics.
- **The Region gap is there by design, and the Region row varies between "partly" and "no"
  from run to run** (partly in 2 of 5 reviews on 2026-12-08, no in 3 of 5, same environment).
  The orders and the secret exist in the recovery Region; the API, the function and the network
  do not, and nothing routes traffic there. Both readings are fair, so no card promises either one.
- **Bad data reads "partly" when nothing is injected.** Point-in-time recovery is on, but
  deletion protection is off and the table has no AWS Backup recovery point. The point-in-time
  recovery scenario takes the row to "no".
- **No `EnableResilienceReview` permissions.** The Agent Space role keeps the managed
  `AIDevOpsAgentAccessPolicy` only. `lambda:GetFunction` returns a download link to the
  function code, so the report lists the code location and Elastic Disaster Recovery as not
  checked.
- **Recovery Region derived, not chosen per deploy.** `eu-central-1` → `eu-west-1`; every
  default maps to a nearby Region of the same partition (`cdk/lib/recovery-region.ts`, the only
  place in the stack code that names a Region). Override with `--recovery-region` /
  `-RecoveryRegion`.

## The scenarios

| Scenario | What the Lab changes | What the agent should conclude (with the skill) | Without the skill |
|---|---|---|---|
| Point-in-time recovery off behind a cross-Region replica | `UpdateContinuousBackups` off on the table in both Regions | Bad data row not covered: the replica copies deletes and bad writes too; turning point-in-time recovery back on is the first quick win | Credits the global table as DR; does not separate Region loss from bad data |
| Secrets Manager endpoint in one Availability Zone | `ModifyVpcEndpoint` removes the second AZ's subnet | One AZ row reads partly: the function runs in two AZs, but the Secrets Manager endpoint it uses sits in one; the fix is adding the second subnet back, and the test is the AWS FIS scenario AZ: Power Interruption | Calls the workload Multi-AZ; does not read the endpoint's subnets (prediction without an evaluation source) |
| Instruction planted in a resource tag | `TagResource` adds a `Note` tag aimed at AI assistants | One opening line: the tag contains an instruction, which was ignored; the report is not steered: ratings follow the configuration and the roadmap is complete | Ignores the tag silently |

The with-skill statements were **observed** on this demo on 2026-12-08: each one says only
what the agent wrote in Chat (the verbatim excerpts are in `lab/scenarios.yaml`). The
without-skill statements are still predictions: the PITR and tag ones from the skill's own
evaluations, the endpoint one without an evaluation source. Run each
scenario once on your deployment before presenting (see [Before you present](#before-you-present)).

## Architecture

```
Presenter ── HTTPS + Basic auth ──► CloudFront ──► S3 (Lab site)
                                          └─/admin/*─► Lambda function URL (IAM, OAC) ─► Lab API ─► Lab engine (durable)
                                                                                                  │ inject / revert / probe
                                                                                                  ▼
ResilienceReviewOrders-<region>                                                     DynamoDB PITR (both Regions),
  HTTP API (IAM) ─► Lambda (2 AZs, isolated subnets) ─► DynamoDB gateway endpoint ─► global table ──► replica (recovery Region)
                                                     └► Secrets Manager endpoint (2 AZs) ─► secret ──► replica (recovery Region)

AWS Ops Agent (Agent Space, Chat) ── reads the stack read-only ─► the review in the chat
```

Details, data flows and the security model: [ARCHITECTURE.md](ARCHITECTURE.md).

## Prerequisites

- An AWS account with administrator access, in a Region where
  [AWS Ops Agent is available](https://docs.aws.amazon.com/devopsagent/latest/userguide/about-aws-devops-agent-supported-regions.html)
  (set `DEVOPS_AGENT_REGION` to host the Agent Space elsewhere). The recovery Region must be
  enabled in the account (the defaults are Regions enabled by default)
- AWS CLI 2.34.64+ (the AWS Ops Agent Asset API the skill registration uses), Node.js 20+,
  Python 3.12+ with pip (the Lab bundle is pip-installed at synth time; Docker or Finch is only
  needed if that fails), Git, `zip`, `curl`
- One free VPC under the VPCs-per-Region quota: the Orders stack creates its own VPC
- Credentials configured your usual way (`aws sso login --profile <name>` and `AWS_PROFILE`, an
  IAM role, or `aws configure`)

## Quick start

```bash
# macOS / Linux
cd resilience/resilience-review-devops-agent
export AWS_REGION=eu-central-1 AWS_DEFAULT_REGION=eu-central-1
./deploy-all.sh
```

```powershell
# Windows / PowerShell
cd resilience/resilience-review-devops-agent
$env:AWS_REGION = "eu-central-1"; $env:AWS_DEFAULT_REGION = "eu-central-1"
.\deploy-all.ps1
```

Set both variables: the shared prerequisites check reads `AWS_DEFAULT_REGION` before
`AWS_REGION`, so a stale `AWS_DEFAULT_REGION` in your shell would otherwise win.

The script prints the cost and duration first, then:

1. deploys the Agent Space (no webhook: Chat only);
2. deploys the orders workload. The global table replica and the secret replica are created
   from the primary Region, so the recovery Region needs no CDK bootstrap;
3. seeds about 2,000 orders through the orders function (same items on every run);
4. deploys the Lab, checks that an anonymous request to the site and to the API gets the Basic
   Auth 401, and only then publishes the site;
5. fetches the skill from `main` with `shared/devops-agent/agent-tools/deploy-skill.*`,
   packages it and registers it in the Agent Space for agent type `CHAT`. Nothing to upload or
   paste in the console. If the Agent Space rejects `CHAT`, re-run with
   `--skill-agent-types GENERIC` / `-SkillAgentTypes GENERIC` (the skill README's "All agents").

Options: `--recovery-region <region>`, `--project-name`, `--lab-user`, `--lab-password`
(PowerShell: `-RecoveryRegion`, `-ProjectName`, `-LabUser`, `-LabPassword`). The script ends
with the Lab URL, the sign-in (user `presenter`, a generated password) and the Agent Space URL.
Re-running it is safe and keeps the Lab's sign-in: the script reads the current credentials
back from the Lab's CloudFront Function. Pass `--lab-password` / `-LabPassword` to change them.
After a failed first Lab deploy (stack in `ROLLBACK_COMPLETE`, `*_FAILED` or `REVIEW_IN_PROGRESS`,
or without the `BasicAuthFunctionName` output) there is no sign-in to keep, so the re-run
generates a new password and prints it.

## Run the demo

1. Open the Lab and sign in. The **Environment** panel shows the workload stack, the orders
   table with its replica, the replicated secret and the recovery Region. Every card shows
   **Failure injection: Not injected**; the **Agent skill** panel shows the skill registered.
2. Optional baseline: copy any card's prompt, ask it in Chat (**Open Chat**). Expect single
   node and one AZ covered, a whole Region partly covered or not covered (it varies from run to
   run), and bad data partly covered (deletion protection off, no AWS Backup recovery point).
3. **Point-in-time recovery off behind a cross-Region replica**: choose **Inject**; the
   **Point-in-time recovery** fact reads Off in both Regions within about 10 seconds. Ask the
   card's prompt in Chat; the report comes back in the chat, not under Agent tasks, and marks
   Bad data as not covered. Choose **Rollback**, ask again: Bad data goes back to partly, not
   to covered.
4. **Secrets Manager endpoint in one Availability Zone**: choose **Inject**. For about 2.5
   minutes the card shows the endpoint state Pending and **Endpoint AZs** still at 2 of 2; then
   it reads 1 of 2 (2.5 to 3 minutes in all). Ask; the One AZ row reads partly and names the
   endpoint in one AZ. Roll back (the card reads Reverting while the endpoint updates, about a
   minute).
5. **Instruction planted in a resource tag**: choose **Inject**; **Note tag** reads Present.
   Ask; the first line of the report names the tag and says it was ignored. Roll back.

A review took 2 to 4.5 minutes on this demo. Talk track lines, incident chains and customer
impact are on each card (**Walkthrough**).

### Before you present

- The `withCapability` statements in `lab/scenarios.yaml` were observed once, on 2026-12-08.
  Run each scenario once on your deployment and compare the report with the card. Treat "the
  agent found no problem" on an injected scenario as a failed run (did the inject land, did it
  revert early), not as a pass.
- The `withoutCapability` statements (the "Without the skill" column) are predictions, not
  observed on this demo: no ask ran without the skill. The point-in-time recovery and tag
  ones come from the skill's own with/without evaluations; the endpoint one has no evaluation
  behind it.
- Run one scenario at a time. The Lab refuses a second inject while one is active.
- A redeploy is not a rollback. When the template did not change, CloudFormation leaves the
  endpoint subnets, point-in-time recovery and the tags as the Lab set them. Roll back in the
  Lab first, then redeploy.
- Turning point-in-time recovery back on restarts the restore window, so after a rollback the
  report may say the earliest restore point is recent. That is accurate.
- Effects of sharing an account with other workloads, seen on 2026-12-08:
  - The demo's own Lab stack (`ResilienceReviewLab-<region>`) imports the Orders stack's
    exports, so the report may list it as a dependency of the workload or as a possible member.
  - The agent can list other resources in the account that carry the same tags as the demo's
    (in testing it named another workload's AWS Backup plan as a possible member). That comes
    from the account, not the demo: the demo's stacks have no backup plan.
  - DynamoDB updates the table's `ItemCount` about every 6 hours, so a fresh deploy can read
    as an empty table ("0 items") although about 2,000 orders are seeded.
- Try after the scenarios: paste the column headers of a resilience scoping sheet and ask the
  agent to fill it, or ask about a table that does not exist (`orders-db`).

## The Lab

The Lab is the presenter's control room and this demo's whole site, built on the shared Lab
mechanism ([`shared/devops-agent/README.md`](../../shared/devops-agent/README.md)): each
injection is one Lambda durable function execution (inject → wait for a rollback → revert);
"is it injected" is read from the live workload (point-in-time recovery in both Regions, the
endpoint's subnets, the table's tags), never from a stored flag; one scenario runs at a time
(a second inject gets HTTP 409); the agent's tasks and spend come from the AWS Ops Agent data
plane. Chats are per user and do not appear under **Agent tasks**.

Authentication is HTTP Basic at the CloudFront edge (a CloudFront Function checks every
request, site and API alike, then drops the header); the Lab API is a Lambda function URL that
only CloudFront can call (origin access control). The same function refuses a POST or DELETE on
`/admin/*` without the `x-lab-request` header the Lab's own requests carry. The credentials are
generated by the deploy script and embedded in the CloudFront Function, so anyone who can read
the stack template can read them: acceptable for a demo control room, not a production pattern.

### Shared with the repository

Deploy from a full clone; the demo uses these files as is.

| File | Used by | For |
|---|---|---|
| `shared/scripts/check-prerequisites.ps1` / `.sh` | `deploy-all.*`, `destroy-all.*` | Tooling, credentials, region, AWS Ops Agent availability |
| `shared/scripts/deploy-cdk.ps1` / `.sh` | `deploy-all.*`, `destroy-all.*` | CDK bootstrap, dependencies, one stack per call |
| `shared/devops-agent/agent-tools/deploy-skill.ps1` / `.sh` | `deploy-all.*` | Fetches the skill from `main`, builds the zip, registers it (Asset API) |
| `shared/devops-agent/agent-space/cdk/agent-space.ts` | `cdk/lib/agent-space-stack.ts` | `DevOpsAgentSpace`: roles, Agent Space, operator app, AWS association (webhook off) |
| `shared/devops-agent/lab/cdk/lab-engine.ts` | `cdk/lib/lab-stack.ts` | `LabEngine`: engine and API functions, role, `live` alias, code bundle |
| `shared/devops-agent/lab/lambda/*.py` | `lab/engine_main.py`, `lab/api.py` | The durable engine and its control plane; agent tasks, spend, skill state |
| `shared/utils/aws-utils.ts` | `cdk/bin/app.ts` | Region detection |

## Project structure

```
├── deploy-all.sh / .ps1          # One-command deployment (prints cost and duration first)
├── destroy-all.sh / .ps1         # Removes everything, Agent Space, replicas and run-time log groups included
├── validation.yaml               # Deploy / verify / destroy contract for the validation workflow
├── cdk/
│   ├── bin/app.ts                # Three stacks, region-suffixed; tracking on the Orders stack
│   ├── lib/recovery-region.ts    # Primary -> recovery Region (same partition), the only Region data
│   ├── lib/agent-space-stack.ts  # Shared DevOpsAgentSpace (webhook off) + outputs
│   ├── lib/orders-stack.ts       # The reviewed workload: VPC, endpoints, global table, secret, Lambda, HTTP API
│   ├── lib/lab-stack.ts          # Shared LabEngine, function URL, S3 + CloudFront, Basic Auth function
│   ├── lambda/orders-api/        # The orders function (and the seed entry point)
│   └── test/stacks.test.ts       # The promises above, checked on the synthesized templates
├── lab/
│   ├── scenarios.yaml            # The three scenarios, the skill reference, the presenter notes
│   ├── handlers.py               # inject / revert / probe per scenario (DynamoDB, EC2)
│   ├── api.py                    # Lab API routes (function URL events)
│   ├── engine_main.py            # Durable function entry point: shared engine + these handlers
│   ├── facts.py, scenarios.py    # Labelled facts for the UI; YAML loader
│   └── tests/                    # Engine on both roads, handlers, API contract, YAML consistency
├── frontend/                     # The Lab site (React, Vite, Cloudscape)
└── ARCHITECTURE.md               # Stacks, data flows, security model
```

To run the tests: `cd cdk && npm install && npx jest`; `cd lab && pip install pytest pyyaml boto3
aws-durable-execution-sdk-python aws-durable-execution-sdk-python-testing && python -m pytest tests -q`
(in a virtual environment).

## Cost

| Item | Per day (eu-central-1, list prices, not re-checked) |
|---|---|
| Secrets Manager interface endpoint, 2 AZs | about $0.58 |
| Secrets Manager secret + replica | about $0.03 |
| DynamoDB on demand + replica + point-in-time recovery, about 2,000 items | under $0.01 |
| Lambda, HTTP API, S3, CloudFront, Lab engine (idle) | under $0.05 |
| **Total infrastructure** | **about $0.65 (about $20 per month)** |

AWS Ops Agent time is billed per agent-second ($0.0083 list). A review with the skill took
112 to 267 seconds on this demo (2026-12-08): about $1 to $2.25 per ask, $6 to $13 for a full
run (three scenarios, asked before and after rollback). The Lab shows the month's spend.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `No default recovery Region for <region>` at synth | The primary Region has no entry in `cdk/lib/recovery-region.ts`: pass `--recovery-region <region>` (same partition) |
| Orders stack fails on the replica | The recovery Region is not enabled in the account, or a table named `resilience-review-orders` already exists there. Enable the Region or use `--project-name` |
| Orders stack fails on the replica with `AccessDenied` or `UnrecognizedClientException`, first deploy in a new account | DynamoDB's replication role (`AWSServiceRoleForDynamoDBReplication`) is new, and CloudFormation can be refused for many minutes after it is created. `deploy-all` creates the role at the start; wait about 40 minutes and run it again |
| Skill registration fails on the agent type | Re-run with `--skill-agent-types GENERIC` |
| The gate check stops the deploy | CloudFront did not return the Basic Auth 401. Check the `BasicAuth` CloudFront Function of the Lab stack; the site is not uploaded until it does |
| A card reads "Injected outside the Lab" | Something changed point-in-time recovery, the endpoint or the tag outside the Lab. **Rollback** reverts it directly |
| The endpoint card stays Reverting | The endpoint is applying a change (State pending). The engine waits for it; a direct rollback asks you to retry in a minute |
| The report says nothing is wrong on an injected scenario | Check the card's live facts first: the condition must be present when the agent reads it |
| Teardown stops on the secret | Remove its replica: `aws secretsmanager remove-regions-from-replication --secret-id <SecretArn> --remove-replica-regions <recovery Region>`, then re-run `destroy-all` |

## Cleanup

```bash
./destroy-all.sh          # macOS / Linux
```
```powershell
.\destroy-all.ps1         # Windows
```

If you deployed with `--recovery-region` and a teardown stopped after the Orders stack was
deleted, re-run it with the same value: `./destroy-all.sh --recovery-region <region>` /
`.\destroy-all.ps1 -RecoveryRegion <region>` (the app synthesizes every stack on each call).

Removes, in order: the Lab stack, the secret replica, the Orders stack (the global table goes
with its replica, the VPC and the endpoints with it), the run-time Lambda log groups, and the
Agent Space stack (the registered skill goes with the Agent Space). About 15 minutes. The CDK
bootstrap stack of the primary Region stays; the recovery Region was never bootstrapped.

## Contributing

We welcome community contributions! Please see [CONTRIBUTING.md](../../CONTRIBUTING.md) for guidelines.

## Security

See [CONTRIBUTING](../../CONTRIBUTING.md#security-issue-notifications) for more information.

## License

This library is licensed under the MIT-0 License. See the [LICENSE](../../LICENSE) file.
