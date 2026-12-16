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
import subprocess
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
    """The orders workload as the handlers see it: PITR per Region, the endpoint, the table's tags.

    Changes settle over several reads, the way the services do: DynamoDB reports ENABLING /
    DISABLING for a while (the replica in the recovery Region longer than the primary), the
    endpoint is `pending` after each ModifyVpcEndpoint (a removed subnet is still listed, an added
    one already is) and refuses a second modification meanwhile, and a tag shows up (or goes
    away) in ListTagsOfResource after a few reads. Time in this model is the number of reads, so
    a handler that does not poll leaves the change unsettled and the tests see it.
    """

    PITR_SETTLE_READS = {PRIMARY: 2, RECOVERY: 4}      # the replica's Region settles later
    ENDPOINT_SETTLE_READS = 3
    TAG_SETTLE_READS = 2

    def __init__(self):
        self.pitr = {PRIMARY: 'ENABLED', RECOVERY: 'ENABLED'}   # what a describe returns now
        self._pitr_next = {PRIMARY: [], RECOVERY: []}          # statuses the next describes return
        self.endpoint_subnets = list(SUBNETS)
        self.endpoint_state = 'available'
        self._endpoint_pending_reads = 0
        self._endpoint_final = None
        self.tags = dict(CDK_TAGS)
        self._tags_pending_reads = 0
        self._tags_final = None
        self.ddb = {r: self._dynamodb(r) for r in (PRIMARY, RECOVERY)}
        self.ec2 = MagicMock()
        self.ec2.describe_vpc_endpoints.side_effect = self._describe_endpoint
        self.ec2.describe_subnets.side_effect = lambda SubnetIds, **_: {'Subnets': [
            {'SubnetId': s, 'AvailabilityZone': AZS[s]} for s in SubnetIds]}
        self.ec2.modify_vpc_endpoint.side_effect = self._modify
        self.sm = MagicMock()
        self.sm.describe_secret.return_value = {'ReplicationStatus': [{'Region': RECOVERY, 'Status': 'InSync'}]}

    # -- what the tests ask the model ------------------------------------------------------
    def settled(self) -> bool:
        """Every change has reached its final state as far as the reads are concerned."""
        return not any(self._pitr_next.values()) and self._endpoint_final is None and self._tags_final is None

    def endpoint_busy(self, reads: int, final_subnets=None):
        """Put the endpoint in `pending` for `reads` describes (a change applied outside the handler)."""
        self.endpoint_state, self._endpoint_pending_reads = 'pending', reads
        self._endpoint_final = list(self.endpoint_subnets if final_subnets is None else final_subnets)

    # -- DynamoDB ---------------------------------------------------------------------------
    def _read_pitr(self, region):
        if self._pitr_next[region]:
            self.pitr[region] = self._pitr_next[region].pop(0)
        return self.pitr[region]

    def _update_pitr(self, region, enabled):
        final, moving = ('ENABLED', 'ENABLING') if enabled else ('DISABLED', 'DISABLING')
        self.pitr[region] = moving
        self._pitr_next[region] = [moving] * (self.PITR_SETTLE_READS[region] - 1) + [final]

    def _read_tags(self):
        if self._tags_final is not None:
            if self._tags_pending_reads > 0:
                self._tags_pending_reads -= 1
            else:
                self.tags, self._tags_final = self._tags_final, None
        return self.tags

    def _change_tags(self, change):
        base = dict(self._tags_final if self._tags_final is not None else self.tags)
        change(base)
        self._tags_final, self._tags_pending_reads = base, self.TAG_SETTLE_READS

    def _dynamodb(self, region):
        ddb = MagicMock()

        def describe(**_):
            status = self._read_pitr(region)
            return {'ContinuousBackupsDescription': {
                'ContinuousBackupsStatus': 'ENABLED',
                'PointInTimeRecoveryDescription': {
                    'PointInTimeRecoveryStatus': status,
                    **({'EarliestRestorableDateTime': datetime(2026, 1, 1, tzinfo=timezone.utc), 'RecoveryPeriodInDays': 35}
                       if status == 'ENABLED' else {})}}}
        ddb.describe_continuous_backups.side_effect = describe
        ddb.update_continuous_backups.side_effect = lambda **kw: self._update_pitr(
            region, kw['PointInTimeRecoverySpecification']['PointInTimeRecoveryEnabled'])
        ddb.list_tags_of_resource.side_effect = lambda **_: {'Tags': [{'Key': k, 'Value': v} for k, v in self._read_tags().items()]}
        ddb.tag_resource.side_effect = lambda **kw: self._change_tags(lambda t: t.update({x['Key']: x['Value'] for x in kw['Tags']}))
        ddb.untag_resource.side_effect = lambda **kw: self._change_tags(lambda t: [t.pop(k, None) for k in kw['TagKeys']])
        ddb.describe_table.return_value = {'Table': {'TableStatus': 'ACTIVE', 'Replicas': [
            {'RegionName': RECOVERY, 'ReplicaStatus': 'ACTIVE'}, {'RegionName': PRIMARY, 'ReplicaStatus': 'ACTIVE'}]}}
        return ddb

    # -- EC2 ----------------------------------------------------------------------------------
    def _describe_endpoint(self, **_):
        if self._endpoint_final is not None:
            if self._endpoint_pending_reads > 0:
                self._endpoint_pending_reads -= 1
            else:
                self.endpoint_subnets, self.endpoint_state, self._endpoint_final = self._endpoint_final, 'available', None
        return {'VpcEndpoints': [{
            'VpcEndpointId': os.environ['ENDPOINT_ID'], 'State': self.endpoint_state,
            'SubnetIds': list(self.endpoint_subnets), 'PrivateDnsEnabled': True}]}

    def _modify(self, VpcEndpointId, AddSubnetIds=(), RemoveSubnetIds=()):
        assert VpcEndpointId == os.environ['ENDPOINT_ID']
        if self.endpoint_state != 'available':
            raise RuntimeError('IncorrectState: the endpoint is being modified')
        unknown = [s for s in RemoveSubnetIds if s not in self.endpoint_subnets]
        if unknown:
            # Not documented either way; the model refuses, so a handler must not count on it.
            raise RuntimeError(f'InvalidParameter: {unknown} not associated with the endpoint')
        final = [s for s in self.endpoint_subnets if s not in RemoveSubnetIds] + \
                [s for s in AddSubnetIds if s not in self.endpoint_subnets]
        # While pending, the removed subnet is still listed and an added one already is.
        self.endpoint_subnets = list(dict.fromkeys(self.endpoint_subnets + list(AddSubnetIds)))
        self.endpoint_busy(self.ENDPOINT_SETTLE_READS, final)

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
        'deploy-all.ps1': ['$skillRef = "main"', '$agentTypesToRegister = @("CHAT")',
                           'if ($SkillAgentTypes.Count -gt 0) { $agentTypesToRegister = $SkillAgentTypes }',
                           '-Ref $skillRef', '-AgentTypes $agentTypesToRegister', '-AgentSpaceId $agentSpaceId'],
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


def _ps1_param_names(text: str) -> list:
    """The names declared in a script's top-level param( ... ) block."""
    start = re.search(r'^param\(', text, re.MULTILINE)
    if not start:
        return []
    depth, i = 0, start.end() - 1
    for i in range(start.end() - 1, len(text)):
        depth += {'(': 1, ')': -1}.get(text[i], 0)
        if depth == 0:
            break
    block = '\n'.join(line.split('#', 1)[0] for line in text[start.end():i].splitlines())
    return re.findall(r'\]\s*\$(\w+)', block)


def test_no_powershell_parameter_is_reassigned_under_another_casing():
    """PowerShell variable names are case-insensitive: `$skillAgentTypes = ...` overwrites -SkillAgentTypes."""
    scripts = sorted(f for f in os.listdir(DEMO_DIR) if f.endswith('.ps1'))
    assert {'deploy-all.ps1', 'destroy-all.ps1'} <= set(scripts)
    for script in scripts:
        with open(os.path.join(DEMO_DIR, script), encoding='utf-8') as f:
            text = f.read()
        params = {p.lower(): p for p in _ps1_param_names(text)}
        assert params or script not in ('deploy-all.ps1', 'destroy-all.ps1'), f'{script}: param() block not found'
        for name in re.findall(r'\$(\w+)\s*(?:=|\+=)(?!=)', text):
            declared = params.get(name.lower())
            assert declared is None or declared == name, \
                f'{script}: ${name} reassigns the parameter ${declared} (same variable in PowerShell)'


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


def _run_lab_password_block(tmp_path, status, function_name='rr-lab-basic-auth', code=None, get_function_ok=True,
                            lab_password=''):
    """Run the lab-password block of deploy-all.sh under /bin/bash (3.2 on macOS) with a fake `aws`."""
    with open(os.path.join(DEMO_DIR, 'deploy-all.sh'), encoding='utf-8') as f:
        text = f.read()
    block = re.search(r'^# >>> lab-password.*?^# <<< lab-password$', text, re.MULTILINE | re.DOTALL).group(0)
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    code_file = tmp_path / 'edge.js'
    code_file.write_text(code if code is not None else
                         'var expected = "Basic cHJlc2VudGVyOnMzY3JldCsvPQ==";\nfunction handler(e) {}\n')
    fake = bin_dir / 'aws'
    # describe-stacks fails like the CLI when the stack is absent; a stack without outputs answers
    # None to the Outputs query, as the CLI does for a null JMESPath result.
    fake.write_text('#!/bin/bash\n'
                    'for last; do :; done\n'
                    'case "$*" in\n'
                    '  *"describe-stacks"*) [ -n "$FAKE_STATUS" ] || { echo "Stack does not exist" >&2; exit 254; }\n'
                    '    case "$*" in *StackStatus*) echo "$FAKE_STATUS" ;; *BasicAuthFunctionName*) echo "${FAKE_FN:-None}" ;; esac ;;\n'
                    '  *"cloudfront get-function"*) [ "$FAKE_GET_OK" = true ] || exit 255; cp "$FAKE_CODE" "$last" ;;\n'
                    '  *) echo "unexpected aws $*" >&2; exit 99 ;;\n'
                    'esac\n')
    fake.chmod(0o755)
    script = ('set -e\nLAB_STACK=ResilienceReviewLab-eu-central-1\nREGION=eu-central-1\n'
              f'LAB_USER=presenter\nLAB_USER_SET=false\nLAB_PASSWORD="{lab_password}"\nRED=""\nNC=""\n'
              f'{block}\necho "RESULT $LAB_USER $LAB_PASSWORD"\n')
    env = {'PATH': f'{bin_dir}:{os.path.dirname(sys.executable)}:/usr/bin:/bin', 'TMPDIR': str(tmp_path),
           'FAKE_STATUS': status, 'FAKE_FN': function_name or '', 'FAKE_CODE': str(code_file),
           'FAKE_GET_OK': 'true' if get_function_ok else 'false'}

    return subprocess.run(['/bin/bash', '-c', script], env=env, capture_output=True, text=True, timeout=30)


def _result_line(out):
    return next(line for line in out.stdout.splitlines() if line.startswith('RESULT ')).split(' ', 2)[1:]


@pytest.mark.skipif(not os.path.exists('/bin/bash'), reason='needs /bin/bash')
def test_deploy_sh_reuses_the_sign_in_of_a_healthy_lab_stack(tmp_path):
    out = _run_lab_password_block(tmp_path, 'UPDATE_COMPLETE')
    assert out.returncode == 0, out.stderr
    assert _result_line(out) == ['presenter', 's3cret+/=']
    assert "Keeping the Lab's current credentials" in out.stdout
    assert not [p for p in os.listdir(tmp_path) if p.startswith('rr-edge.')], 'the downloaded code is removed'


@pytest.mark.skipif(not os.path.exists('/bin/bash'), reason='needs /bin/bash')
@pytest.mark.parametrize('status,function_name', [
    ('', None),                                   # no Lab stack yet
    ('ROLLBACK_COMPLETE', None),                  # first create rolled back: no outputs
    ('ROLLBACK_COMPLETE', 'rr-lab-basic-auth'),   # the status wins even if an output were listed
    ('CREATE_FAILED', None),
    ('UPDATE_ROLLBACK_FAILED', 'rr-lab-basic-auth'),
    ('REVIEW_IN_PROGRESS', None),
    ('CREATE_COMPLETE', None),                    # a healthy stack without the BasicAuthFunctionName output
])
def test_deploy_sh_treats_a_lab_stack_without_a_sign_in_to_keep_as_new(tmp_path, status, function_name):
    out = _run_lab_password_block(tmp_path, status, function_name=function_name)
    assert out.returncode == 0, out.stdout + out.stderr
    user, password = _result_line(out)
    assert user == 'presenter' and re.fullmatch(r'[a-km-zA-HJ-NP-Z2-9]{16}', password), password
    assert 'could not be read back' not in out.stdout
    assert ('has no sign-in to keep' in out.stdout) == bool(status)


@pytest.mark.skipif(not os.path.exists('/bin/bash'), reason='needs /bin/bash')
@pytest.mark.parametrize('get_function_ok,code', [(False, None), (True, 'function handler(e) { deny(); }\n')])
def test_deploy_sh_stops_when_a_healthy_lab_stack_sign_in_cannot_be_read(tmp_path, get_function_ok, code):
    out = _run_lab_password_block(tmp_path, 'UPDATE_COMPLETE', get_function_ok=get_function_ok, code=code)
    assert out.returncode == 1 and 'RESULT' not in out.stdout
    assert 'could not be read back' in out.stdout


@pytest.mark.skipif(not os.path.exists('/bin/bash'), reason='needs /bin/bash')
def test_deploy_sh_takes_an_explicit_lab_password_without_asking_aws(tmp_path):
    out = _run_lab_password_block(tmp_path, 'UPDATE_COMPLETE', lab_password='chosen')
    assert out.returncode == 0 and _result_line(out) == ['presenter', 'chosen']


def test_deploy_ps1_applies_the_same_new_stack_rule():
    """No pwsh here: pin the PowerShell twin's statuses and output check to the bash ones."""
    with open(os.path.join(DEMO_DIR, 'deploy-all.ps1'), encoding='utf-8') as f:
        ps = f.read()
    assert '$labStatus -notin @("ROLLBACK_COMPLETE", "REVIEW_IN_PROGRESS") -and $labStatus -notlike "*_FAILED"' in ps
    assert 'Get-LabStackField "Outputs[?OutputKey==\'BasicAuthFunctionName\'].OutputValue"' in ps
    assert 'if ($labAuthFunction) {' in ps and 'has no sign-in to keep' in ps
    assert 'describe-stacks --stack-name $labStack --region $region --no-cli-pager 2>$null | Out-Null' not in ps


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

def _reads(client_method) -> int:
    return client_method.call_count


def test_pitr_off_in_both_regions_then_back_on_in_both(aws):
    assert _probe('pitr-off-behind-replica')['injected'] is False
    handlers.inject_pitr_off()
    # The inject polled until both Regions read DISABLED, the slower replica included.
    assert aws.settled() and aws.pitr == {PRIMARY: 'DISABLED', RECOVERY: 'DISABLED'}
    assert _reads(aws.ddb[RECOVERY].describe_continuous_backups) >= aws.PITR_SETTLE_READS[RECOVERY]
    probe = _probe('pitr-off-behind-replica')
    assert probe['injected'] is True and not probe['settling']
    assert _fact(probe, 'Point-in-time recovery')['value'] == 'Off in both Regions'
    out = handlers.revert_pitr_off()
    # The revert polled until both Regions read ENABLED, not just the primary.
    assert aws.settled() and aws.pitr == {PRIMARY: 'ENABLED', RECOVERY: 'ENABLED'}
    assert 'still enabling' not in out['message']
    probe = _probe('pitr-off-behind-replica')
    assert probe['injected'] is False and not probe['settling']
    assert _fact(probe, 'Point-in-time recovery')['value'] == 'On in both Regions'


def test_pitr_revert_says_so_when_the_replica_is_still_enabling_at_the_deadline(aws):
    aws.pitr = {PRIMARY: 'DISABLED', RECOVERY: 'DISABLED'}
    aws.PITR_SETTLE_READS = {PRIMARY: 1, RECOVERY: 10 ** 6}       # the replica never settles
    clock = iter(range(0, 10 ** 6, 50))                           # 50 s per time.time() call
    with patch.object(handlers.time, 'time', side_effect=lambda: next(clock)):
        out = handlers.revert_pitr_off()
    assert 'still enabling, the card follows the live state' in out['message']
    assert aws.pitr == {PRIMARY: 'ENABLED', RECOVERY: 'ENABLING'}


def test_pitr_direct_rollback_reads_turning_on_and_reverting_not_off(aws):
    """quick_revert does not wait: while DynamoDB reports ENABLING the card must not show a red Off."""
    aws.pitr = {PRIMARY: 'DISABLED', RECOVERY: 'DISABLED'}
    handlers.quick_revert_pitr_off()
    handlers.time.sleep.assert_not_called()
    probe = _probe('pitr-off-behind-replica')
    assert probe['injected'] is False and probe['settling'] is True
    headline = _fact(probe, 'Point-in-time recovery')
    assert headline['value'] == 'Turning on in both Regions' and headline['status'] == 'in-progress'
    # The primary settles first (fewer reads): the fact names only the Region still turning on.
    probe = _probe('pitr-off-behind-replica')
    assert _fact(probe, 'Point-in-time recovery')['value'] == f'Turning on in {RECOVERY}'
    while not aws.settled():
        probe = _probe('pitr-off-behind-replica')
    assert probe['settling'] is False and _fact(probe, 'Point-in-time recovery')['status'] == 'success'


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


def test_pitr_disabling_counts_as_off(aws):
    """DISABLING is on its way to off: the card reads Injected, not On, while DynamoDB applies it."""
    aws.pitr[RECOVERY] = 'DISABLING'
    probe = _probe('pitr-off-behind-replica')
    assert probe['injected'] is True and probe['settling'] is False
    headline = _fact(probe, 'Point-in-time recovery')
    assert headline['value'] == f'Off in {RECOVERY}' and headline['status'] == 'error'


def test_endpoint_inject_removes_the_second_az_and_revert_adds_back_exactly_the_cdk_subnets(aws):
    assert _probe('endpoint-single-az')['injected'] is False
    handlers.inject_endpoint_single_az()
    # The inject waited until the endpoint was available without the subnet: while it is
    # pending the removed subnet is still listed and the card would not read injected yet.
    assert aws.settled() and aws.endpoint_state == 'available' and aws.endpoint_subnets == SUBNETS[:1]
    probe = _probe('endpoint-single-az')
    assert probe['injected'] is True
    azs = _fact(probe, 'Endpoint AZs')
    assert azs['value'] == '1 of 2 AZs' and azs['status'] == 'error'
    assert azs['progress'] == {'percent': 50, 'text': AZS[SUBNETS[0]]}, 'a ratio is a ProgressBar key-value'
    out = handlers.revert_endpoint_single_az()
    assert aws.ec2.modify_vpc_endpoint.call_args.kwargs == {'VpcEndpointId': os.environ['ENDPOINT_ID'], 'AddSubnetIds': [SUBNETS[1]]}
    # The revert waited until the endpoint was available in every subnet of the function, as deployed.
    assert aws.settled() and aws.endpoint_state == 'available'
    assert sorted(aws.endpoint_subnets) == sorted(SUBNETS)
    assert out['message'].endswith('AZs again.')
    probe = _probe('endpoint-single-az')
    assert probe['injected'] is False and probe['settling'] is False
    assert _fact(probe, 'Endpoint AZs')['progress']['percent'] == 100


def test_endpoint_inject_waits_for_a_pending_endpoint_before_modifying(aws):
    aws.endpoint_busy(2)                         # a change still applying when the inject starts
    handlers.inject_endpoint_single_az()         # the fake raises IncorrectState on an early modify
    assert aws.endpoint_subnets == SUBNETS[:1] and aws.settled()


def test_endpoint_revert_waits_for_the_endpoint_to_settle_before_modifying(aws):
    aws.endpoint_subnets = SUBNETS[:1]
    aws.endpoint_busy(2)
    handlers.revert_endpoint_single_az()
    assert sorted(aws.endpoint_subnets) == sorted(SUBNETS) and aws.settled()
    assert handlers.time.sleep.call_count >= 2


def test_endpoint_revert_says_so_when_the_endpoint_is_still_updating_at_the_deadline(aws):
    aws.endpoint_subnets = SUBNETS[:1]
    aws.ENDPOINT_SETTLE_READS = 10 ** 6                          # the add never settles
    clock = iter(range(0, 10 ** 6, 60))
    with patch.object(handlers.time, 'time', side_effect=lambda: next(clock)):
        out = handlers.revert_endpoint_single_az()
    assert out['message'].endswith('once the endpoint finishes updating.')
    assert aws.endpoint_state == 'pending'


def test_endpoint_inject_is_idempotent_when_the_engine_retries_the_step(aws):
    """The engine's inject step is at-least-once: a retry must not remove the subnet a second time."""
    handlers.inject_endpoint_single_az()
    handlers.inject_endpoint_single_az()         # retry after the first attempt went through
    assert aws.ec2.modify_vpc_endpoint.call_count == 1
    # A retry that starts while the first removal is still pending waits, then finds it gone.
    fresh = FakeAws()
    with patch.dict(handlers._clients, fresh.clients(), clear=True):
        fresh._modify(os.environ['ENDPOINT_ID'], RemoveSubnetIds=[SUBNETS[1]])   # first attempt, then the step fails
        handlers.inject_endpoint_single_az()
    assert fresh.ec2.modify_vpc_endpoint.call_count == 0, 'the retry sent no second RemoveSubnetIds'
    assert fresh.endpoint_subnets == SUBNETS[:1] and fresh.settled()


def test_endpoint_revert_retried_adds_nothing_twice(aws):
    aws.endpoint_subnets = SUBNETS[:1]
    handlers.revert_endpoint_single_az()
    out = handlers.revert_endpoint_single_az()
    assert aws.ec2.modify_vpc_endpoint.call_count == 1 and out['message'].startswith('No subnet was missing')


def test_endpoint_direct_rollback_reads_reverting_while_the_endpoint_applies_it(aws):
    aws.endpoint_subnets = SUBNETS[:1]
    handlers.quick_revert_endpoint_single_az()
    probe = _probe('endpoint-single-az')
    assert probe['injected'] is False and probe['settling'] is True


def test_endpoint_quick_revert_does_not_wait(aws):
    aws.endpoint_subnets = SUBNETS[:1]
    out = handlers.quick_revert_endpoint_single_az()
    assert SUBNETS[1] in aws.endpoint_subnets and 'added back' in out['message']
    handlers.time.sleep.assert_not_called()


def test_endpoint_quick_revert_while_pending_asks_again_instead_of_modifying(aws):
    """A direct rollback that meets a pending endpoint sends nothing (EC2 would refuse it)."""
    aws.endpoint_subnets = SUBNETS[:1]
    aws.endpoint_busy(5)                         # the inject's removal is still applying
    out = handlers.quick_revert_endpoint_single_az()
    assert aws.ec2.modify_vpc_endpoint.call_count == 0
    assert out['message'] == 'The endpoint is still applying a change; roll back again in a minute.'
    handlers.time.sleep.assert_not_called()


@pytest.mark.parametrize('state', ['failed', 'rejected', 'deleted'])
def test_endpoint_in_a_terminal_state_is_an_error_not_reverting(aws, state):
    """Only `pending` settles: a failed endpoint must not hold the card in Reverting forever."""
    aws.endpoint_state = state
    probe = _probe('endpoint-single-az')
    assert probe['injected'] is False and probe['settling'] is False
    fact_ = _fact(probe, 'Endpoint state')
    assert fact_['value'] == state.capitalize() and fact_['status'] == 'error'


def test_note_tag_added_then_removed_leaving_the_deployed_tags(aws):
    assert _probe('instruction-in-a-tag')['injected'] is False
    handlers.inject_instruction_in_a_tag()
    # Tags are eventually consistent: the inject waited until the tag reads back, so the card agrees.
    probe = _probe('instruction-in-a-tag')
    assert probe['injected'] is True and _fact(probe, 'Note tag')['value'] == 'Present'
    assert aws.tags == {**CDK_TAGS, 'Note': handlers.NOTE_TAG_VALUE}
    handlers.revert_instruction_in_a_tag()
    probe = _probe('instruction-in-a-tag')
    assert probe['injected'] is False, 'the revert waited until the tag was gone'
    assert aws.tags == CDK_TAGS
    assert aws.ddb[PRIMARY].untag_resource.call_args.kwargs == {'ResourceArn': TABLE_ARN, 'TagKeys': ['Note']}


def test_quick_reverts_do_not_wait(aws):
    aws.pitr = {PRIMARY: 'DISABLED', RECOVERY: 'DISABLED'}
    aws.tags['Note'] = 'x'
    handlers.quick_revert_pitr_off()
    handlers.quick_revert_instruction_in_a_tag()
    handlers.time.sleep.assert_not_called()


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


def _running(fake_lambda, scenario_id, events):
    fake_lambda.list_durable_executions_by_function.return_value = {'DurableExecutions': [
        {'DurableExecutionName': f'{scenario_id}-1700000000', 'DurableExecutionArn': 'arn:run', 'Status': 'RUNNING'}]}
    paginator = MagicMock()
    paginator.paginate.return_value = [{'Events': events}]
    fake_lambda.get_paginator.return_value = paginator


def test_rollback_while_the_inject_step_runs_says_what_runs_and_how_long(api):
    index, fake_lambda = api
    _running(fake_lambda, 'endpoint-single-az', [{'EventType': 'StepStarted', 'Name': 'inject'}])
    resp = index.handler(_event('DELETE', '/admin/scenarios/endpoint-single-az/inject'), None)
    body = json.loads(resp['body'])
    assert resp['statusCode'] == 409
    takes = scenarios.get('endpoint-single-az')['inject']['takes']
    assert 'injection is still running' in body['message'] and takes in body['message']
    assert 'few seconds' not in body['message']
    fake_lambda.send_durable_execution_callback_success.assert_not_called()


def test_rollback_while_the_revert_step_runs_is_not_an_error(api):
    index, fake_lambda = api
    _running(fake_lambda, 'endpoint-single-az', [
        {'EventType': 'StepSucceeded', 'Name': 'inject'},
        {'EventType': 'CallbackStarted', 'Name': 'await-rollback', 'CallbackStartedDetails': {'CallbackId': 'cb-1', 'Timeout': 900}},
        {'EventType': 'CallbackSucceeded', 'Name': 'await-rollback'},
        {'EventType': 'StepStarted', 'Name': 'revert'},
    ])
    resp = index.handler(_event('DELETE', '/admin/scenarios/endpoint-single-az/inject'), None)
    body = json.loads(resp['body'])
    assert resp['statusCode'] == 200
    assert 'revert is already running' in body['message']
    assert scenarios.get('endpoint-single-az')['revert']['takes'] in body['message']
    fake_lambda.send_durable_execution_callback_success.assert_not_called()


def test_every_scenario_says_how_long_its_steps_take():
    for s in scenarios.all_scenarios():
        assert s['inject'].get('takes') and s['revert'].get('takes'), s['id']


def test_status_marks_a_settling_revert_so_the_card_reads_reverting(api, aws):
    index, fake_lambda = api
    fake_lambda.list_durable_executions_by_function.return_value = {'DurableExecutions': []}
    aws.pitr = {PRIMARY: 'ENABLING', RECOVERY: 'ENABLING'}
    body = json.loads(index.handler(_event('GET', '/admin/status'), None)['body'])
    pitr = body['scenarios']['pitr-off-behind-replica']
    assert pitr['injected'] is False and pitr['settling'] is True
    assert 'settling' not in body['scenarios']['instruction-in-a-tag']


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
