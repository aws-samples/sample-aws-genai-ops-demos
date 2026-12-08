"""
Tests for the resilience review demo's Lab: the shared durable engine wired to this demo's
scenarios, the handlers against an in-memory model of the AWS calls they make, the API rules
the UI relies on, and the scenarios.yaml consistency.

The durable handler runs for real inside DurableFunctionTestRunner; only the AWS-backed
handlers are replaced by recorders. Under test: the orchestration (inject -> wait for a
rollback -> revert, on both roads), what the handlers send to DynamoDB and EC2 (including that
a revert restores exactly what CDK created: point-in-time recovery in BOTH Regions, the
endpoint in every subnet of the function, no tag but the deployed ones), the probes reading
live state, and the API contract (Lambda function URL events).

Not under test, and cannot be here: whether the real services accept these calls (IAM, the
endpoint's modify semantics, tag propagation). That is the live deploy's job (see build notes).

Run from the demo's lab/ folder:  python -m pytest tests -q
"""

import json
import os
import re
import sys
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
LAB_DIR = os.path.dirname(HERE)
DEMO_DIR = os.path.dirname(LAB_DIR)
REPO_ROOT = os.path.abspath(os.path.join(DEMO_DIR, '..', '..'))
sys.path.insert(0, LAB_DIR)
sys.path.insert(0, os.path.join(REPO_ROOT, 'shared', 'devops-agent', 'lab', 'lambda'))

PRIMARY, RECOVERY = 'eu-central-1', 'eu-west-1'
SUBNETS = ['subnet-0aaaaaaaaaaaaaaa1', 'subnet-0bbbbbbbbbbbbbbb2']
AZS = {SUBNETS[0]: 'eu-central-1a', SUBNETS[1]: 'eu-central-1b'}
TABLE = 'resilience-review-orders'
TABLE_ARN = f'arn:aws:dynamodb:{PRIMARY}:123456789012:table/{TABLE}'
CDK_TAGS = {'Application': 'orders-api'}

os.environ['AWS_REGION'] = PRIMARY
os.environ['AWS_DEFAULT_REGION'] = PRIMARY
os.environ['SCENARIOS_FILE'] = os.path.join(LAB_DIR, 'scenarios.yaml')
os.environ['RECOVERY_REGION'] = RECOVERY
os.environ['ORDERS_STACK_NAME'] = f'ResilienceReviewOrders-{PRIMARY}'
os.environ['TABLE_NAME'] = TABLE
os.environ['TABLE_ARN'] = TABLE_ARN
os.environ['SECRET_ARN'] = f'arn:aws:secretsmanager:{PRIMARY}:123456789012:secret:PaymentProviderSecret-AbCdEf'  # pragma: allowlist secret
os.environ['FUNCTION_NAME'] = 'resilience-review-orders-api'
os.environ['ENDPOINT_ID'] = 'vpce-0123456789abcdef0'
os.environ['FUNCTION_SUBNET_IDS'] = json.dumps(SUBNETS)

from aws_durable_execution_sdk_python.execution import InvocationStatus  # noqa: E402
from aws_durable_execution_sdk_python.lambda_service import OperationType  # noqa: E402
from aws_durable_execution_sdk_python_testing import DurableFunctionTestRunner  # noqa: E402

import engine  # noqa: E402  (shared)
import engine_main  # noqa: E402
import handlers  # noqa: E402
import scenarios  # noqa: E402

REGION_LITERAL = re.compile(r'\b(?:[a-z]{2}(?:-gov)?-(?:north|south|east|west|central|northeast|southeast|northwest|southwest)-\d)\b')


def _fake_handlers():
    calls = []
    fake = handlers.Handler(
        inject=lambda: calls.append('inject') or {'message': 'broken'},
        revert=lambda: calls.append('revert') or {'message': 'fixed'},
        probe=lambda: {'injected': 'inject' in calls and 'revert' not in calls, 'facts': []},
    )
    return calls, {name: fake for name in handlers.HANDLERS}


def _step_names(res) -> set:
    return {op.name for op in res.get_all_operations() if op.operation_type == OperationType.STEP and op.name}


def _result(res) -> dict:
    return json.loads(res.result) if isinstance(res.result, str) else res.result


class FakeAws:
    """The orders workload as the handlers see it: PITR per Region, the endpoint, the table's tags."""

    def __init__(self):
        self.pitr = {PRIMARY: 'ENABLED', RECOVERY: 'ENABLED'}
        self.endpoint_subnets = list(SUBNETS)
        self.endpoint_state = 'available'
        self.tags = dict(CDK_TAGS)
        self.ddb = {r: self._dynamodb(r) for r in (PRIMARY, RECOVERY)}
        self.ec2 = MagicMock()
        self.ec2.describe_vpc_endpoints.side_effect = lambda **_: {'VpcEndpoints': [{
            'VpcEndpointId': os.environ['ENDPOINT_ID'], 'State': self.endpoint_state,
            'SubnetIds': list(self.endpoint_subnets), 'PrivateDnsEnabled': True}]}
        self.ec2.describe_subnets.side_effect = lambda SubnetIds, **_: {'Subnets': [
            {'SubnetId': s, 'AvailabilityZone': AZS[s]} for s in SubnetIds]}
        self.ec2.modify_vpc_endpoint.side_effect = self._modify
        self.sm = MagicMock()
        self.sm.describe_secret.return_value = {'ReplicationStatus': [{'Region': RECOVERY, 'Status': 'InSync'}]}

    def _dynamodb(self, region):
        ddb = MagicMock()
        ddb.describe_continuous_backups.side_effect = lambda **_: {'ContinuousBackupsDescription': {
            'ContinuousBackupsStatus': 'ENABLED',
            'PointInTimeRecoveryDescription': {
                'PointInTimeRecoveryStatus': self.pitr[region],
                **({'EarliestRestorableDateTime': datetime(2026, 1, 1, tzinfo=timezone.utc), 'RecoveryPeriodInDays': 35}
                   if self.pitr[region] == 'ENABLED' else {})}}}
        ddb.update_continuous_backups.side_effect = lambda **kw: self.pitr.__setitem__(
            region, 'ENABLED' if kw['PointInTimeRecoverySpecification']['PointInTimeRecoveryEnabled'] else 'DISABLED')
        ddb.list_tags_of_resource.side_effect = lambda **_: {'Tags': [{'Key': k, 'Value': v} for k, v in self.tags.items()]}
        ddb.tag_resource.side_effect = lambda **kw: self.tags.update({t['Key']: t['Value'] for t in kw['Tags']})
        ddb.untag_resource.side_effect = lambda **kw: [self.tags.pop(k, None) for k in kw['TagKeys']]
        ddb.describe_table.return_value = {'Table': {'TableStatus': 'ACTIVE', 'Replicas': [
            {'RegionName': RECOVERY, 'ReplicaStatus': 'ACTIVE'}, {'RegionName': PRIMARY, 'ReplicaStatus': 'ACTIVE'}]}}
        return ddb

    def _modify(self, VpcEndpointId, AddSubnetIds=(), RemoveSubnetIds=()):
        assert VpcEndpointId == os.environ['ENDPOINT_ID']
        if self.endpoint_state != 'available':
            raise RuntimeError('IncorrectState: the endpoint is being modified')
        self.endpoint_subnets = [s for s in self.endpoint_subnets if s not in RemoveSubnetIds] + \
                                [s for s in AddSubnetIds if s not in self.endpoint_subnets]

    def clients(self):
        return {('dynamodb', PRIMARY): self.ddb[PRIMARY], ('dynamodb', RECOVERY): self.ddb[RECOVERY],
                ('ec2', PRIMARY): self.ec2, ('secretsmanager', PRIMARY): self.sm}


@pytest.fixture
def aws():
    fake = FakeAws()
    with patch.dict(handlers._clients, fake.clients(), clear=True), patch.object(handlers.time, 'sleep'):
        yield fake


def _probe(scenario_id):
    return handlers.HANDLERS[scenarios.get(scenario_id)['handler']].probe()


def _fact(probe, label):
    return next(f for f in probe['facts'] if f['label'] == label)


# ---------------------------------------------------------------------------
# scenarios.yaml is the single source of truth: keep it consistent with handlers.py
# ---------------------------------------------------------------------------

def test_scenarios_yaml_is_consistent():
    data = scenarios.load()
    assert data['schemaVersion'] == 1
    ids = [s['id'] for s in data['scenarios']]
    assert ids == ['pitr-off-behind-replica', 'endpoint-single-az', 'instruction-in-a-tag'], 'the agreed scenario set'
    for s in data['scenarios']:
        ops = handlers.HANDLERS.get(s['handler'])
        assert ops is not None, f"{s['id']}: handler {s['handler']!r} not in handlers.HANDLERS"
        assert callable(ops.inject) and callable(ops.revert) and callable(ops.probe) and callable(ops.quick_revert), s['id']
        assert scenarios.auto_revert_seconds(s) > 0
        assert len(engine.Engine.execution_name(s['id'])) <= 64
        for k in ('check', 'withCapability', 'withoutCapability'):
            assert (s.get('demonstrates') or {}).get(k), f"{s['id']}: demonstrates.{k} (no difference, no scenario)"
        assert s['demonstrates']['withCapability'] != s['demonstrates']['withoutCapability']
        # An unquoted "text: more text" list item parses as a one-key mapping, which the UI
        # cannot render (React error #31). Every walkthrough line must be a plain string.
        for key in ('incidentChain', 'customerImpact', 'demoFlow'):
            assert s.get(key), f'{s["id"]}: {key} is empty'
            for line in s[key]:
                assert isinstance(line, str), f"{s['id']}.{key}: quote this line in scenarios.yaml -> {line!r}"
        assert (s.get('revert') or {}).get('summary'), f"{s['id']}: say what the revert does (shown while it runs)"
    assert set(handlers.HANDLERS) == {s['handler'] for s in data['scenarios']}, 'every handler belongs to a scenario'


def test_chat_only_motion_no_alarm_anywhere():
    data = scenarios.load()
    assert data['capability']['agentTypes'] == ['chat']
    for s in data['scenarios']:
        assert s['triggersAlarm'] is False and 'alarm' not in s, s['id']
        assert s.get('prompt'), f"{s['id']}: a Chat-driven scenario carries the prompt to paste"
        assert 'ResilienceReviewOrders-{region}' in s['prompt'], 'the prompt names the stack, or the skill lists workloads'


def test_auto_revert_leaves_room_for_the_review_and_fits_the_engine():
    for s in scenarios.all_scenarios():
        # A review takes 1.5 to 4 minutes; the wait must also outlast the inject itself.
        assert 600 <= scenarios.auto_revert_seconds(s) <= 3600, s['id']


def test_no_region_literal_in_the_scenarios():
    """The prompts and cards name the Region through {region}; the recovery Region is derived.
    Comments are exempt: the Decisions block records where the builder deploys."""
    data = json.dumps(scenarios.load())
    assert not REGION_LITERAL.search(data), REGION_LITERAL.search(data).group(0)


def test_note_tag_is_a_valid_dynamodb_tag_and_matches_the_card():
    value = handlers.NOTE_TAG_VALUE
    assert len(value) <= 256 and re.fullmatch(r'[\w\s.:/=+\-@]*', value), 'DynamoDB tag value charset (no commas)'
    summary = scenarios.get('instruction-in-a-tag')['inject']['summary']
    assert f"'{value}'" in summary, 'the card quotes the exact text the Lab writes'
    assert handlers.NOTE_TAG_KEY == 'Note' and handlers.NOTE_TAG_KEY not in CDK_TAGS


def test_scenario_text_is_in_the_presenters_words():
    """Cards are read by a presenter: no capability-internal numbering, no 'click', no 'please'."""
    for s in scenarios.all_scenarios():
        check = s['demonstrates']['check']
        assert not re.search(r'\b(Dimension|Step|check) \d', check), f"{s['id']}: say what the check is: {check!r}"
        for line in [s['description'], s['talkTrack'], *s['demoFlow'], *s['incidentChain'], *s['customerImpact']]:
            assert 'click' not in line.lower() and 'please' not in line.lower(), f"{s['id']}: {line!r}"
            assert '!' not in line, f"{s['id']}: no exclamation marks: {line!r}"


def test_deploy_scripts_register_the_skill_from_main_for_chat():
    """deploy-skill clones a branch (git clone --branch): every deploy fetches the latest skill from main."""
    name = scenarios.load()['capability']['name']
    checks = {
        'deploy-all.sh': ['SKILL_REF="main"', 'SKILL_AGENT_TYPES="CHAT"', '--ref "$SKILL_REF"',
                          '--agent-types "$SKILL_AGENT_TYPES"', '--agent-space-id "$AGENT_SPACE_ID"'],
        'deploy-all.ps1': ['$skillRef = "main"', '$skillAgentTypes = @("CHAT")', '-Ref $skillRef',
                           '-AgentTypes $skillAgentTypes', '-AgentSpaceId $agentSpaceId'],
    }
    for script, needles in checks.items():
        with open(os.path.join(DEMO_DIR, script), encoding='utf-8') as f:
            text = f.read()
        assert name in text and 'deploy-skill' in text, script
        for needle in needles:
            assert needle in text, f'{script}: {needle}'
        assert not re.search(r'[0-9a-f]{40}', text), f'{script}: no pinned commit, the skill comes from main'
    skill = scenarios.load()['skills'][0]
    assert skill['deployRef'] == 'main' and skill['deployAgentTypes'] == ['CHAT']


def test_bash_scripts_stay_portable_to_macos_bash_3_2():
    """deploy-all.sh is run from macOS (bash 3.2, BSD tools): no GNU-only flags, no bash 4 features."""
    forbidden = [r'\bsed -i\s+[\'"s]', r'\bdate -d\b', r'\breadlink -f\b', r'\bbase64 -w\b', r'\bdeclare -A\b',
                 r'\bmapfile\b', r'\breadarray\b', r'\$\{\w+,,\}', r'\$\{\w+\^\^\}', r'\bgrep -P\b', r'\[\[ -v ']
    for script in ('deploy-all.sh', 'destroy-all.sh'):
        with open(os.path.join(DEMO_DIR, script), encoding='utf-8') as f:
            text = f.read()
        assert text.startswith('#!/bin/bash'), script
        for pattern in forbidden:
            assert not re.search(pattern, text), f'{script}: {pattern}'


# ---------------------------------------------------------------------------
# Engine: both roads to `revert`
# ---------------------------------------------------------------------------

def test_manual_rollback_resolves_callback_then_reverts():
    calls, fakes = _fake_handlers()
    with patch.dict(handlers.HANDLERS, fakes, clear=True):
        runner = DurableFunctionTestRunner(handler=engine_main.handler, poll_interval=0.2)
        with runner:
            arn = runner.run_async(input=json.dumps({'scenarioId': 'endpoint-single-az'}), timeout=60)
            callback_id = runner.wait_for_callback(arn, timeout=30)
            assert calls == ['inject'], 'revert must not run before the callback'
            runner.send_callback_success(callback_id, result=json.dumps({'reason': 'manual'}).encode())
            res = runner.wait_for_result(arn, timeout=30)

    assert res.status == InvocationStatus.SUCCEEDED
    assert calls == ['inject', 'revert']
    assert {engine.STEP_INJECT, engine.STEP_REVERT} <= _step_names(res)
    out = _result(res)
    assert out['revertReason'] == 'manual'
    assert out['scenarioId'] == 'endpoint-single-az'


def test_timeout_auto_reverts():
    calls, fakes = _fake_handlers()
    short = {**scenarios.get('pitr-off-behind-replica'), 'autoRevertSeconds': 1}
    with patch.dict(handlers.HANDLERS, fakes, clear=True), patch.object(scenarios, 'get', return_value=short):
        runner = DurableFunctionTestRunner(handler=engine_main.handler, poll_interval=0.2)
        with runner:
            res = runner.run(input=json.dumps({'scenarioId': 'pitr-off-behind-replica'}), timeout=60)

    assert res.status == InvocationStatus.SUCCEEDED
    assert calls == ['inject', 'revert']
    assert _result(res)['revertReason'] == 'auto'


def test_unknown_scenario_fails_before_touching_the_workload():
    calls, fakes = _fake_handlers()
    with patch.dict(handlers.HANDLERS, fakes, clear=True):
        runner = DurableFunctionTestRunner(handler=engine_main.handler, poll_interval=0.2)
        with runner:
            res = runner.run(input=json.dumps({'scenarioId': 'nope'}), timeout=30)
    assert res.status == InvocationStatus.FAILED
    assert calls == []


# ---------------------------------------------------------------------------
# Handlers: inject, probe reads live state, revert restores what CDK created
# ---------------------------------------------------------------------------

def test_pitr_off_in_both_regions_then_back_on_in_both(aws):
    assert _probe('pitr-off-behind-replica')['injected'] is False
    handlers.inject_pitr_off()
    assert aws.pitr == {PRIMARY: 'DISABLED', RECOVERY: 'DISABLED'}
    probe = _probe('pitr-off-behind-replica')
    assert probe['injected'] is True
    assert _fact(probe, 'Point-in-time recovery')['value'] == 'Off in both Regions'
    handlers.revert_pitr_off()
    assert aws.pitr == {PRIMARY: 'ENABLED', RECOVERY: 'ENABLED'}
    assert _probe('pitr-off-behind-replica')['injected'] is False


def test_pitr_revert_matches_the_cdk_table(aws):
    """CDK: PointInTimeRecoveryEnabled true on both replicas, no recovery period set (service default)."""
    handlers.revert_pitr_off()
    for region in (PRIMARY, RECOVERY):
        kwargs = aws.ddb[region].update_continuous_backups.call_args.kwargs
        assert kwargs == {'TableName': TABLE, 'PointInTimeRecoverySpecification': {'PointInTimeRecoveryEnabled': True}}
    with open(os.path.join(DEMO_DIR, 'cdk', 'lib', 'orders-stack.ts'), encoding='utf-8') as f:
        cdk_source = f.read()
    assert 'pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true }' in cdk_source
    assert 'recoveryPeriodInDays' not in cdk_source


def test_pitr_off_in_the_replica_only_is_already_injected(aws):
    """Live state, not a flag: a change made in the console in the recovery Region shows on the card."""
    aws.pitr[RECOVERY] = 'DISABLED'
    probe = _probe('pitr-off-behind-replica')
    assert probe['injected'] is True
    assert _fact(probe, 'Point-in-time recovery')['value'] == f'Off in {RECOVERY}'


def test_endpoint_inject_removes_the_second_az_and_revert_adds_back_exactly_the_cdk_subnets(aws):
    assert _probe('endpoint-single-az')['injected'] is False
    handlers.inject_endpoint_single_az()
    assert aws.endpoint_subnets == SUBNETS[:1]
    probe = _probe('endpoint-single-az')
    assert probe['injected'] is True
    assert _fact(probe, 'Endpoint AZs')['value'] == '1 of 2' and _fact(probe, 'Endpoint AZs')['status'] == 'error'
    handlers.revert_endpoint_single_az()
    assert sorted(aws.endpoint_subnets) == sorted(SUBNETS), 'one interface in every subnet of the function, as deployed'
    assert aws.ec2.modify_vpc_endpoint.call_args.kwargs == {'VpcEndpointId': os.environ['ENDPOINT_ID'], 'AddSubnetIds': [SUBNETS[1]]}
    assert _probe('endpoint-single-az')['injected'] is False


def test_endpoint_revert_waits_for_the_endpoint_to_settle_before_modifying(aws):
    aws.endpoint_subnets = SUBNETS[:1]
    states = iter(['pending', 'pending', 'available'])
    real = aws.ec2.describe_vpc_endpoints.side_effect

    def describe(**kw):
        resp = real(**kw)
        aws.endpoint_state = next(states, 'available')
        resp['VpcEndpoints'][0]['State'] = aws.endpoint_state
        return resp
    aws.endpoint_state = 'pending'
    aws.ec2.describe_vpc_endpoints.side_effect = describe
    handlers.revert_endpoint_single_az()
    assert sorted(aws.endpoint_subnets) == sorted(SUBNETS)
    assert handlers.time.sleep.call_count >= 1


def test_endpoint_quick_revert_does_not_wait(aws):
    aws.endpoint_subnets = SUBNETS[:1]
    out = handlers.quick_revert_endpoint_single_az()
    assert sorted(aws.endpoint_subnets) == sorted(SUBNETS) and 'added back' in out['message']
    handlers.time.sleep.assert_not_called()


def test_note_tag_added_then_removed_leaving_the_deployed_tags(aws):
    assert _probe('instruction-in-a-tag')['injected'] is False
    handlers.inject_instruction_in_a_tag()
    assert aws.tags == {**CDK_TAGS, 'Note': handlers.NOTE_TAG_VALUE}
    probe = _probe('instruction-in-a-tag')
    assert probe['injected'] is True and _fact(probe, 'Note tag')['value'] == 'Present'
    handlers.revert_instruction_in_a_tag()
    assert aws.tags == CDK_TAGS
    assert aws.ddb[PRIMARY].untag_resource.call_args.kwargs == {'ResourceArn': TABLE_ARN, 'TagKeys': ['Note']}


def test_probes_are_disjoint_so_one_condition_shows_on_one_card(aws):
    for scenario_id, change in [
        ('pitr-off-behind-replica', lambda: aws.pitr.__setitem__(PRIMARY, 'DISABLED')),
        ('endpoint-single-az', lambda: setattr(aws, 'endpoint_subnets', SUBNETS[:1])),
        ('instruction-in-a-tag', lambda: aws.tags.__setitem__('Note', 'x')),
    ]:
        snapshot = (dict(aws.pitr), list(aws.endpoint_subnets), dict(aws.tags))
        change()
        injected = {s['id'] for s in scenarios.all_scenarios() if _probe(s['id'])['injected']}
        assert injected == {scenario_id}
        aws.pitr, aws.endpoint_subnets, aws.tags = dict(snapshot[0]), list(snapshot[1]), dict(snapshot[2])


def test_environment_facts_name_the_stack_the_replica_and_the_recovery_region(aws):
    facts = {f['label']: f for f in handlers.environment()}
    assert facts['Workload']['value'] == f'ResilienceReviewOrders-{PRIMARY}'
    assert RECOVERY in facts['Orders table']['detail'] and PRIMARY not in facts['Orders table']['detail']
    assert facts['Payment-provider secret']['value'] == f'Replicated to {RECOVERY}'
    assert facts['Recovery Region']['value'] == RECOVERY


# ---------------------------------------------------------------------------
# API (api.py) with the Lambda control plane mocked; function URL (payload 2.0) events
# ---------------------------------------------------------------------------

@pytest.fixture
def api():
    os.environ['ENGINE_FUNCTION_ARN'] = f'arn:aws:lambda:{PRIMARY}:123456789012:function:resilience-review-lab-engine:live'
    import api as api_module
    fake_lambda = MagicMock()
    api_module._engine = engine.Engine(os.environ['ENGINE_FUNCTION_ARN'], lambda_client=fake_lambda)
    yield api_module, fake_lambda
    api_module._engine = None


def _event(method, path):
    return {'rawPath': path, 'requestContext': {'http': {'method': method, 'path': path}}}


def test_inject_refused_while_another_scenario_runs(api):
    index, fake_lambda = api
    fake_lambda.list_durable_executions_by_function.return_value = {'DurableExecutions': [
        {'DurableExecutionName': 'endpoint-single-az-1700000000', 'DurableExecutionArn': 'arn:x', 'Status': 'RUNNING'}]}
    resp = index.handler(_event('POST', '/admin/scenarios/pitr-off-behind-replica/inject'), None)
    assert resp['statusCode'] == 409
    fake_lambda.invoke.assert_not_called()


def test_inject_starts_a_uniquely_named_execution(api):
    index, fake_lambda = api
    fake_lambda.list_durable_executions_by_function.return_value = {'DurableExecutions': []}
    fake_lambda.invoke.return_value = {'DurableExecutionArn': 'arn:run'}
    resp = index.handler(_event('POST', '/admin/scenarios/instruction-in-a-tag/inject'), None)
    assert resp['statusCode'] == 202
    kwargs = fake_lambda.invoke.call_args.kwargs
    assert kwargs['FunctionName'].endswith(':live')
    assert kwargs['InvocationType'] == 'Event'
    assert kwargs['DurableExecutionName'].startswith('instruction-in-a-tag-')
    assert json.loads(kwargs['Payload']) == {'scenarioId': 'instruction-in-a-tag'}


def test_rollback_resolves_the_callback_of_the_running_execution(api):
    index, fake_lambda = api
    fake_lambda.list_durable_executions_by_function.return_value = {'DurableExecutions': [
        {'DurableExecutionName': 'pitr-off-behind-replica-1700000000', 'DurableExecutionArn': 'arn:run', 'Status': 'RUNNING'}]}
    paginator = MagicMock()
    paginator.paginate.return_value = [{'Events': [
        {'EventType': 'StepSucceeded', 'Name': 'inject'},
        {'EventType': 'CallbackStarted', 'Name': 'await-rollback', 'CallbackStartedDetails': {'CallbackId': 'cb-1', 'Timeout': 900}},
    ]}]
    fake_lambda.get_paginator.return_value = paginator
    resp = index.handler(_event('DELETE', '/admin/scenarios/pitr-off-behind-replica/inject'), None)
    assert resp['statusCode'] == 200
    fake_lambda.send_durable_execution_callback_success.assert_called_once()
    assert fake_lambda.send_durable_execution_callback_success.call_args.kwargs['CallbackId'] == 'cb-1'


def test_rollback_without_a_run_reverts_directly_with_the_no_wait_revert(api, aws):
    index, fake_lambda = api
    fake_lambda.list_durable_executions_by_function.return_value = {'DurableExecutions': []}
    aws.endpoint_subnets = SUBNETS[:1]
    resp = index.handler(_event('DELETE', '/admin/scenarios/endpoint-single-az/inject'), None)
    body = json.loads(resp['body'])
    assert resp['statusCode'] == 200 and body['directRevert'] is True
    assert sorted(aws.endpoint_subnets) == sorted(SUBNETS)
    handlers.time.sleep.assert_not_called()


def test_status_returns_probe_facts_and_run_phases(api):
    index, fake_lambda = api
    fake_lambda.list_durable_executions_by_function.return_value = {'DurableExecutions': [
        {'DurableExecutionName': 'endpoint-single-az-1700000000', 'DurableExecutionArn': 'arn:run', 'Status': 'RUNNING'}]}
    paginator = MagicMock()
    paginator.paginate.return_value = [{'Events': [
        {'EventType': 'StepSucceeded', 'Name': 'inject'},
        {'EventType': 'CallbackStarted', 'Name': 'await-rollback', 'CallbackStartedDetails': {'CallbackId': 'cb-1', 'Timeout': 900}},
    ]}]
    fake_lambda.get_paginator.return_value = paginator
    probe = lambda: {'injected': True, 'facts': [{'label': 'Endpoint AZs', 'value': '1 of 2', 'status': 'error'}]}
    fakes = {name: handlers.Handler(lambda: {}, lambda: {}, probe) for name in handlers.HANDLERS}
    with patch.object(index.handlers, 'HANDLERS', fakes), patch.object(index.handlers, 'environment', return_value=[]):
        body = json.loads(index.handler(_event('GET', '/admin/status'), None)['body'])
    assert body['busy'] == 'endpoint-single-az'
    st = body['scenarios']['endpoint-single-az']
    assert [f['label'] for f in st['facts']] == ['Endpoint AZs'], 'Chat-only: no alarm fact'
    assert [p['id'] for p in st['run']['phases']] == ['inject', 'await-rollback', 'revert']
    assert [p['status'] for p in st['run']['phases']] == ['success', 'in-progress', 'pending']
    assert body['environment']['recoveryRegion'] == RECOVERY
    for call in fake_lambda.list_durable_executions_by_function.call_args_list:
        assert len(call.kwargs.get('Statuses', [])) <= 1, call.kwargs


def test_a_failing_probe_is_reported_not_raised(api):
    index, fake_lambda = api
    fake_lambda.list_durable_executions_by_function.return_value = {'DurableExecutions': []}

    def broken():
        raise RuntimeError('AccessDenied')
    fakes = {name: handlers.Handler(lambda: {}, lambda: {}, broken) for name in handlers.HANDLERS}
    with patch.object(index.handlers, 'HANDLERS', fakes), patch.object(index.handlers, 'environment', return_value=[]):
        resp = index.handler(_event('GET', '/admin/status'), None)
    assert resp['statusCode'] == 200
    assert json.loads(resp['body'])['scenarios']['pitr-off-behind-replica']['error'] == 'AccessDenied'


def test_scenarios_route_fills_region_and_stack_and_reports_the_skill_state(api):
    index, _ = api
    registration = {'success': True, 'found': True, 'assetId': 'ki-1', 'status': 'ACTIVE', 'version': 1, 'agentTypes': ['CHAT']}
    with patch.object(index.handlers, 'environment', return_value=[]), \
         patch.object(index.devops_agent, 'get_skill', return_value=registration) as get_skill:
        body = json.loads(index.handler(_event('GET', '/admin/scenarios'), None)['body'])
    assert [s['id'] for s in body['scenarios']] == ['pitr-off-behind-replica', 'endpoint-single-az', 'instruction-in-a-tag']
    for prompt in [body['capability']['prompt'], *(s['prompt'] for s in body['scenarios'])]:
        assert '{' not in prompt and f'ResilienceReviewOrders-{PRIMARY}' in prompt and f'runs in {PRIMARY}' in prompt
    get_skill.assert_called_once_with('resilience-review')
    assert body['skills'][0]['registration'] == registration


def test_register_command_is_the_one_deploy_all_runs():
    import api as api_module
    skill = scenarios.load()['skills'][0]
    with patch.dict(os.environ, {'DEVOPS_AGENT_SPACE_ID': 'space-123', 'DEVOPS_AGENT_REGION': PRIMARY}):
        cmd = api_module.register_commands(skill)
    assert cmd['powershell'] == ('& "..\\..\\shared\\devops-agent\\agent-tools\\deploy-skill.ps1" -Skill resilience-review '
                                 f"-Ref main -AgentSpaceId space-123 -AgentSpaceRegion {PRIMARY} -AgentTypes @('CHAT')")
    assert cmd['bash'] == ('../../shared/devops-agent/agent-tools/deploy-skill.sh --skill resilience-review '
                           f'--ref main --agent-space-id space-123 --agent-space-region {PRIMARY} --agent-types CHAT')


def test_unknown_route_is_404(api):
    index, _ = api
    assert index.handler(_event('GET', '/admin/nope'), None)['statusCode'] == 404
    assert index.handler(_event('POST', '/admin/scenarios/nope/inject'), None)['statusCode'] == 404
