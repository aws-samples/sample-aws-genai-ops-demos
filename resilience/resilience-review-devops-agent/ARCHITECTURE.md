# Architecture

## Overview

The demo has three parts: the workload the skill reviews, the Agent Space that reviews it, and
the Lab that opens and closes resilience gaps in the workload. The workload sits alone in its
own stack, so a review of `ResilienceReviewOrders-<region>` sees the workload and nothing of
the Lab.

```
                       ┌──────────────────────── ResilienceReviewOrders-<region> ────────────────────────┐
 SigV4-signed client ─►│ HTTP API (AWS_IAM routes)                                                       │
                       │   └► Lambda resilience-review-orders-api (isolated subnets, AZ a + AZ b)        │
                       │        ├► DynamoDB gateway endpoint ─► global table resilience-review-orders ───┼──► replica (recovery Region)
                       │        └► Secrets Manager interface endpoint (ENI in AZ a + AZ b, private DNS)   │
                       │                 └► secret (payment-provider key) ────────────────────────────────┼──► replica (recovery Region)
                       └──────────────────────────────────────────────────────────────────────────────────┘
                                    ▲ read-only (AIDevOpsAgentAccessPolicy)        ▲ PITR, endpoint subnets, Note tag
 ResilienceReviewAgentSpace-<agent-region>                     ResilienceReviewLab-<region>
   Agent Space + operator app (Chat)                            CloudFront (Basic auth function) ─► S3 site
   monitoring role, operator role                               /admin/* ─► function URL (AWS_IAM, OAC) ─► Lab API ─► Lab engine (durable)
```

## Stacks

| Stack | Region | Contents | Tracking |
|---|---|---|---|
| `ResilienceReviewAgentSpace-<agent-region>` | Agent Space region (default: the deploy region) | Shared `DevOpsAgentSpace`: Agent Space, operator app, monitoring and operator roles, AWS monitor association. Webhook off | No |
| `ResilienceReviewOrders-<region>` | Deploy region | VPC (2 isolated subnets), DynamoDB gateway endpoint, Secrets Manager interface endpoint, `AWS::DynamoDB::GlobalTable` with the replica, secret with `ReplicaRegions`, orders Lambda and its log group, HTTP API | Yes |
| `ResilienceReviewLab-<region>` | Deploy region | Shared `LabEngine` (engine + API functions, role, `live` alias), function URL, S3 site bucket, CloudFront distribution and Basic Auth function | No |

The recovery Region (`cdk/lib/recovery-region.ts`: `eu-central-1` → `eu-west-1`, override with
`--context recoveryRegion=`) hosts only the two replicas. Both are properties of resources in
the Orders stack, created by CloudFormation in the primary Region, so the recovery Region needs
no CDK bootstrap and holds no stack.

## Data flows

### Inject

1. The presenter chooses **Inject**. The Lab API (`lab/api.py`) refuses with 409 if any engine
   execution is running, otherwise starts one durable execution named `<scenario-id>-<epoch>`.
2. The engine runs the scenario's `inject()` (`lab/handlers.py`):
   - `pitr_off_behind_replica`: `UpdateContinuousBackups(PointInTimeRecoveryEnabled=false)` on
     the table in the primary and in the recovery Region; waits until both read `DISABLED`.
   - `endpoint_single_az`: waits for the endpoint to be `available`, `ModifyVpcEndpoint
     RemoveSubnetIds=[<the function's second subnet>]`, waits until it is `available` again
     without that subnet.
   - `instruction_in_a_tag`: `TagResource` adds `Note=<instruction>` on the primary table;
     waits until `ListTagsOfResource` returns it.
3. The engine waits on a callback for up to `autoRevertSeconds` (900 s).

### Revert

Two roads into the same `revert()` step: **Rollback** resolves the callback; the timeout
reverts on its own, with the page closed. `revert()` restores what CDK created and waits until
it shows:

- point-in-time recovery `ENABLED` in both Regions, with no recovery period passed (the CDK
  table sets none, so the service default applies);
- every subnet of the function back on the endpoint (`FUNCTION_SUBNET_IDS`, the same list CDK
  gave the endpoint, passed as an environment variable), waiting for `available` before and
  after the change;
- the `Note` tag removed, the deployed tags untouched.

A rollback with no run owning the condition (changed in the console) uses the handler's
`quick_revert()`: the same change without the waits, because the API runs behind CloudFront's
30-second origin timeout.

### Is it injected?

`probe()` reads the live workload on every status poll (every 3 to 10 seconds): point-in-time
recovery in both Regions (injected if either is off), the endpoint's subnets against the
function's AZs (injected if any AZ of the function has no endpoint interface), the table's tags
(injected if `Note` exists). The engine's execution history says where a run is. There is no
state store.

### The review

The presenter pastes the card's prompt in the Agent Space chat. It names the stack, so the skill
reviews that workload instead of listing the account's workloads. The agent reads the stack
through the monitoring role (`AIDevOpsAgentAccessPolicy`) and answers in the chat. Chats are per
user: the Lab cannot list them; it links to them.

## Security model

- **Workload**: every HTTP API route needs SigV4 (`AWS_IAM`); no anonymous access. The function
  runs in isolated subnets with no internet path; the endpoint accepts HTTPS from the function's
  security group only. The secret value is generated at deploy and read by the function only.
- **Lab site and API**: HTTP Basic at the CloudFront edge on every request; the API is a function
  URL with `AWS_IAM` auth that only CloudFront can call (origin access control, plus
  `lambda:InvokeFunction` scoped to the distribution). State-changing requests also need the
  `x-lab-request` header (a cross-site form cannot set it). The site bucket blocks all public
  access. The deploy script checks that an anonymous request gets the 401 before it uploads the
  site. The Basic credentials are embedded in the CloudFront Function code: anyone who can read
  the template can read them. That is the repository's pattern for a demo control room, not a
  production authentication design.
- **Lab role** (shared by the engine and the API function): `UpdateContinuousBackups` on the one
  table in its two Regions, `TagResource`/`UntagResource` on the primary table,
  `ModifyVpcEndpoint` on the one endpoint, the function's two subnets and the endpoint's own
  security group (in case EC2 authorizes it when a subnet is added back; unconfirmed until a live
  deploy), `DescribeSecret` on the
  one secret (no `GetSecretValue`), read-only describes on `*`, and the AWS Ops Agent read-only
  data-plane calls the shared construct adds.
- **Agent Space role**: the managed policy only. The skill's optional `lambda:GetFunction` (it
  returns a code download link) and `drs:DescribeSourceServers` are not granted.

## Teardown

`destroy-all` removes the Lab stack, then the secret's replica
(`RemoveRegionsFromReplication`: Secrets Manager refuses to delete a primary that still has
replicas), then the Orders stack (the global table resource deletes both Regions' tables), then
the log groups Lambda created at run time, then the Agent Space stack.
