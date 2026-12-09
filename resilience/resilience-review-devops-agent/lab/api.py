"""
Lab API of the resilience review demo, behind a Lambda function URL (payload format 2.0) that
only CloudFront calls (/admin/* behaviour, origin access control, Basic Auth at the edge).

Routes
  GET    /admin/scenarios                  lab/scenarios.yaml as served to the UI + environment facts
  GET    /admin/status                     per scenario: injected?, live facts (probe), current/last run
  POST   /admin/scenarios/{id}/inject      start one engine execution (409 while one is running)
  DELETE /admin/scenarios/{id}/inject      resolve the run's callback so the engine reverts now
  GET    /admin/usage                      AWS Ops Agent account usage
  GET    /admin/tasks                      recent tasks of the Agent Space

State lives in two places only, neither of them a database:
  * the orders workload itself (handlers.probe): point-in-time recovery in both Regions, the
    endpoint's subnets, the table's tags. Is the condition present right now?
  * the durable execution history (shared engine): where is the run, when does it auto-revert?

The motion is Chat only: no alarm, no trigger chain, nothing in this API starts an investigation.
"""

import json
import logging
import os
import time
from typing import Any, Dict, Optional

import boto3

import devops_agent
import handlers
import scenarios
from engine import AlreadyRunning, Engine

logger = logging.getLogger()
logger.setLevel(logging.INFO)

REGION = os.environ.get('AWS_REGION') or os.environ.get('AWS_DEFAULT_REGION') or ''
STEP_LABELS = {'inject': 'Inject the failure', 'await-rollback': 'Wait for a rollback', 'revert': 'Revert'}

_engine: Optional[Engine] = None


def _eng() -> Engine:
    global _engine
    if _engine is None:
        _engine = Engine(os.environ.get('ENGINE_FUNCTION_ARN', ''))
    return _engine


def _phases(view: Dict[str, Any]) -> Dict[str, Any]:
    """Shared run view + this Lab's step labels (the UI renders Steps from `phases`)."""
    return {**view, 'phases': [{'id': k, 'label': STEP_LABELS[k], 'status': v} for k, v in view['steps'].items()]}


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

def _environment() -> Dict[str, Any]:
    return {
        'region': REGION,
        'recoveryRegion': os.environ.get('RECOVERY_REGION', ''),
        'partition': boto3.session.Session().get_partition_for_region(REGION) if REGION else 'aws',
        'devOpsAgentRegion': os.environ.get('DEVOPS_AGENT_REGION', ''),
        'devOpsAgentSpaceId': os.environ.get('DEVOPS_AGENT_SPACE_ID', ''),
        'facts': handlers.environment(),
    }


def _fill(text: Optional[str]) -> Optional[str]:
    """Prompts name the Region and the stack (ResilienceReviewOrders-{region}); the YAML carries a placeholder."""
    return text.replace('{region}', REGION or 'this Region') if text else text


def register_commands(skill: Dict[str, Any]) -> Optional[Dict[str, str]]:
    """The deploy-skill call the Lab shows when the skill is missing: the same ref, agent types,
    Agent Space id and Agent Space region deploy-all uses."""
    if skill.get('source') != 'agent-tools':
        return None
    custom = skill.get('kind') == 'custom-agent'
    ref = skill.get('deployRef') or 'main'
    types = [str(t) for t in (skill.get('deployAgentTypes') or [])]
    space = os.environ.get('DEVOPS_AGENT_SPACE_ID', '')
    space_region = os.environ.get('DEVOPS_AGENT_REGION', '') or REGION
    ps = [f'& "..\\..\\shared\\devops-agent\\agent-tools\\deploy-skill.ps1" -{"CustomAgent" if custom else "Skill"} {skill["name"]} -Ref {ref}']
    sh = [f'../../shared/devops-agent/agent-tools/deploy-skill.sh --{"custom-agent" if custom else "skill"} {skill["name"]} --ref {ref}']
    if space:
        ps.append(f'-AgentSpaceId {space}')
        sh.append(f'--agent-space-id {space}')
    if space_region:
        ps.append(f'-AgentSpaceRegion {space_region}')
        sh.append(f'--agent-space-region {space_region}')
    if types and not custom:
        # deploy-skill.ps1 declares -AgentTypes as string[]: pass an array, not one comma string.
        ps.append('-AgentTypes @(' + ', '.join(f"'{t}'" for t in types) + ')')
        sh.append(f'--agent-types {",".join(types)}')
    return {'powershell': ' '.join(ps), 'bash': ' '.join(sh), 'ref': ref}


def get_scenarios() -> Dict[str, Any]:
    data = scenarios.load()
    capability = dict(data.get('capability') or {})
    capability['prompt'] = _fill(capability.get('prompt'))
    # Is the skill registered in the Agent Space? The panel shows the state, not instructions.
    skills = [{**skill, 'registration': devops_agent.get_skill(skill['name']), 'registerCommand': register_commands(skill)}
              for skill in data['skills']]
    return {
        'success': True,
        **data,
        'capability': capability,
        'skills': skills,
        'scenarios': [{**s, 'prompt': _fill(s.get('prompt'))} for s in data['scenarios']],
        'environment': _environment(),
    }


def get_status() -> Dict[str, Any]:
    eng = _eng()
    known = {s['id'] for s in scenarios.all_scenarios()}
    running: Dict[str, Dict[str, Any]] = {}
    last_done: Dict[str, Dict[str, Any]] = {}
    for ex in eng.recent():
        sid = Engine.scenario_of(ex)
        if sid not in known:
            continue
        if ex.get('Status') == 'RUNNING':
            running.setdefault(sid, ex)
        elif sid not in last_done or (ex.get('StartTimestamp') or 0) > (last_done[sid].get('StartTimestamp') or 0):
            last_done[sid] = ex

    out: Dict[str, Any] = {}
    for s in scenarios.all_scenarios():
        sid = s['id']
        ops = handlers.HANDLERS.get(s.get('handler', ''))
        try:
            probe = ops.probe() if ops else {'injected': False, 'error': f"unknown handler {s.get('handler')!r}"}
        except Exception as e:
            logger.warning('probe %s failed: %s', sid, e)
            probe = {'injected': False, 'error': str(e)}
        entry: Dict[str, Any] = {'injected': bool(probe.get('injected')), 'facts': list(probe.get('facts') or [])}
        if probe.get('settling') and not entry['injected']:
            entry['settling'] = True       # reverted, still settling: the card reads Reverting
        if probe.get('error'):
            entry['error'] = probe['error']
        if sid in running:
            entry['run'] = _phases(eng.run_view(running[sid]))
        elif sid in last_done:
            entry['lastRun'] = _phases(eng.run_view(last_done[sid]))
        out[sid] = entry

    return {
        'success': True,
        'busy': next(iter(running), None),      # scenario id currently injected, if any
        'scenarios': out,
        'environment': _environment(),
        'checkedAt': int(time.time()),
    }


def inject(scenario_id: str) -> Dict[str, Any]:
    scenario = scenarios.get(scenario_id)
    if scenario is None:
        return {'success': False, 'message': f'Unknown scenario {scenario_id!r}', 'statusCode': 404}
    if not os.environ.get('ENGINE_FUNCTION_ARN'):
        return {'success': False, 'message': 'ENGINE_FUNCTION_ARN not configured', 'statusCode': 500}
    try:
        started = _eng().start(scenario_id)
    except AlreadyRunning as busy:
        return {'success': False, 'statusCode': 409,
                'message': f'Scenario {Engine.scenario_of(busy.execution)} is already injected. '
                           'Roll it back first: one scenario at a time keeps the review unambiguous.'}
    timeout = scenarios.auto_revert_seconds(scenario)
    return {
        'success': True,
        'statusCode': 202,
        'message': f"{scenario['name']}: injection started. Auto-reverts in {timeout // 60} minutes unless rolled back.",
        'scenario': scenario_id,
        **started,
        'autoRevertSeconds': timeout,
    }


def _rollback_not_open(scenario: Dict[str, Any], view: Dict[str, Any]) -> Dict[str, Any]:
    """The run has no open rollback callback: say which step is running and how long it takes
    (`takes` in lab/scenarios.yaml), rather than "retry in a few seconds" for a 9-minute step."""
    steps = view.get('steps') or {}
    name = scenario['name']
    if steps.get('await-rollback') == 'success' or steps.get('revert') == 'in-progress':
        takes = (scenario.get('revert') or {}).get('takes')
        return {'success': True, 'scenario': scenario['id'], 'executionArn': view.get('executionArn'),
                'message': f'{name}: the revert is already running' + (f' ({takes})' if takes else '')
                           + '. The card reads Not injected when it is done.'}
    takes = (scenario.get('inject') or {}).get('takes')
    return {'success': False, 'statusCode': 409, 'scenario': scenario['id'],
            'message': f'{name}: the injection is still running' + (f' ({takes})' if takes else '')
                       + '. Roll back once the card reads Injected; if you do nothing, it reverts on its own.'}


def rollback(scenario_id: str) -> Dict[str, Any]:
    scenario = scenarios.get(scenario_id)
    if scenario is None:
        return {'success': False, 'message': f'Unknown scenario {scenario_id!r}', 'statusCode': 404}

    eng = _eng()
    running = eng.running(scenario_id)
    if running:
        if eng.request_rollback(running):
            return {'success': True, 'message': f"{scenario['name']}: rollback requested, the engine is reverting.",
                    'scenario': scenario_id, 'executionArn': running['DurableExecutionArn']}
        return _rollback_not_open(scenario, eng.run_view(running))

    # No run owns the condition (changed in the console, or a run that already ended): revert
    # directly. This road runs behind CloudFront's 30 s origin timeout: use the no-wait revert
    # (the UI polls the status, so the settling change still shows).
    ops = handlers.HANDLERS.get(scenario.get('handler', ''))
    if ops and ops.probe().get('injected'):
        revert = ops.quick_revert or ops.revert
        return {'success': True, 'scenario': scenario_id, **revert(), 'directRevert': True}
    return {'success': True, 'scenario': scenario_id, 'message': 'Nothing to roll back; the scenario is not injected.'}


# ---------------------------------------------------------------------------
# Handler (Lambda function URL, payload format 2.0)
# ---------------------------------------------------------------------------

def handler(event, context):
    method = (event.get('requestContext', {}).get('http', {}).get('method') or event.get('httpMethod') or '').upper()
    path = event.get('rawPath') or event.get('path') or ''
    if method == 'OPTIONS':
        return _response(200, '')

    try:
        parts = [p for p in path.split('/') if p]      # ['admin', 'scenarios', '<id>', 'inject']
        if parts == ['admin', 'scenarios'] and method == 'GET':
            result = get_scenarios()
        elif parts == ['admin', 'status'] and method == 'GET':
            result = get_status()
        elif parts == ['admin', 'usage'] and method == 'GET':
            result = devops_agent.get_usage()
        elif parts == ['admin', 'tasks'] and method == 'GET':
            result = devops_agent.get_tasks()
        elif len(parts) == 4 and parts[:2] == ['admin', 'scenarios'] and parts[3] == 'inject' and method == 'POST':
            result = inject(parts[2])
        elif len(parts) == 4 and parts[:2] == ['admin', 'scenarios'] and parts[3] == 'inject' and method == 'DELETE':
            result = rollback(parts[2])
        else:
            return _response(404, {'success': False, 'message': f'Unknown route: {method} {path}'})

        status_code = result.pop('statusCode', 200 if result.get('success') else 500)
        return _response(status_code, result)
    except Exception as e:
        logger.error('Unhandled error: %s', e, exc_info=True)
        return _response(500, {'success': False, 'message': str(e)})


def _response(status_code: int, body) -> Dict[str, Any]:
    return {
        'statusCode': status_code,
        'headers': {'Content-Type': 'application/json', 'Cache-Control': 'no-store'},
        'body': json.dumps(body, default=str) if body != '' else '',
    }
