/**
 * The three stacks synthesize and keep the promises the README and the scenarios make: one
 * tracked stack, region-suffixed ids, a recovery Region derived from the primary (same
 * partition, overridable), the replica and the secret replica created by the one Orders stack,
 * the Secrets Manager endpoint in every subnet of the function, no second network or restore
 * path, IAM-authorised routes, a Lab role that writes only to the one table, endpoint and tag,
 * and a Lab site that denies everything without a password.
 */
import * as cdk from 'aws-cdk-lib';
import { execFileSync } from 'child_process';
import * as fs from 'fs';
import * as path from 'path';
import { Match, Template } from 'aws-cdk-lib/assertions';
import { AgentSpaceStack } from '../lib/agent-space-stack';
import { LAB_REQUEST_HEADER, LabStack } from '../lib/lab-stack';
import { OrdersStack } from '../lib/orders-stack';
import { RECOVERY_REGIONS, partitionOf, resolveRecoveryRegion } from '../lib/recovery-region';

const TRACKING = '(uksb-do9bhieqqh)(tag:resilience-review-devops-agent,resilience)';

function synth(labPassword: string, region = 'eu-central-1', recoveryOverride?: string) {
  const app = new cdk.App();
  const env = { region };
  const projectName = 'resilience-review';
  const recoveryRegion = resolveRecoveryRegion(region, recoveryOverride);
  const agentSpace = new AgentSpaceStack(app, `ResilienceReviewAgentSpace-${region}`, { env, projectName, description: 'Agent Space' });
  const orders = new OrdersStack(app, `ResilienceReviewOrders-${region}`, {
    env, projectName, recoveryRegion, description: `Orders API workload ${TRACKING}`,
  });
  const lab = new LabStack(app, `ResilienceReviewLab-${region}`, {
    env, projectName, orders, devOpsAgentRegion: region, devOpsAgentSpaceId: 'space-1', labUser: 'presenter', labPassword, description: 'Lab',
  });
  return { app, agentSpace, orders, lab };
}

type Statement = { Sid?: string; Action: string | string[]; Resource: unknown };
const statementsOf = (template: Template): Statement[] => Object.values(template.findResources('AWS::IAM::Policy'))
  .flatMap(p => p.Properties.PolicyDocument.Statement as Statement[]);
const actions = (s: Statement) => ([] as string[]).concat(s.Action);

describe('recovery Region', () => {
  test('eu-central-1 recovers in eu-west-1, and every default stays in its partition', () => {
    expect(resolveRecoveryRegion('eu-central-1')).toBe('eu-west-1');
    for (const [primary, recovery] of Object.entries(RECOVERY_REGIONS)) {
      expect(recovery).not.toBe(primary);
      expect(partitionOf(recovery)).toBe(partitionOf(primary));
    }
  });

  test('the override wins, and is refused across partitions, equal to the primary, or malformed', () => {
    expect(resolveRecoveryRegion('eu-central-1', 'eu-north-1')).toBe('eu-north-1');
    expect(() => resolveRecoveryRegion('eu-central-1', 'cn-north-1')).toThrow(/partition/);
    expect(() => resolveRecoveryRegion('eu-central-1', 'eu-central-1')).toThrow(/differ/);
    expect(() => resolveRecoveryRegion('eu-central-1', 'not a region')).toThrow(/not a Region/);
    expect(() => resolveRecoveryRegion('xx-nowhere-1')).toThrow(/--recovery-region/);
  });

  test('no Region literal in the stack code outside the mapping', () => {
    const files = ['bin/app.ts', 'lib/orders-stack.ts', 'lib/lab-stack.ts', 'lib/agent-space-stack.ts'];
    for (const file of files) {
      const source = fs.readFileSync(path.join(__dirname, '..', file), 'utf-8');
      expect(source).not.toMatch(/\b[a-z]{2}(-gov)?-(north|south|east|west|central|northeast|southeast)-\d\b/);
    }
  });
});

describe('resilience review stacks', () => {
  const { app, agentSpace, orders, lab } = synth('s3cret');
  const assembly = app.synth();
  const ordersTemplate = Template.fromStack(orders);
  const labTemplate = Template.fromStack(lab);

  test('three region-suffixed stacks, tracking on the Orders stack only', () => {
    const names = assembly.stacks.map(s => s.stackName);
    expect(names).toEqual(expect.arrayContaining([
      'ResilienceReviewAgentSpace-eu-central-1', 'ResilienceReviewOrders-eu-central-1', 'ResilienceReviewLab-eu-central-1']));
    const tracked = assembly.stacks.filter(s => JSON.stringify(s.template.Description ?? '').includes('uksb-do9bhieqqh'));
    expect(tracked.map(s => s.stackName)).toEqual(['ResilienceReviewOrders-eu-central-1']);
    expect(tracked[0].template.Description).toContain(TRACKING);
  });

  test('the app file carries the tracking description on the Orders stack', () => {
    const appSource = fs.readFileSync(path.join(__dirname, '..', 'bin', 'app.ts'), 'utf-8');
    expect(appSource).toContain(TRACKING);
    expect(appSource.split('uksb-do9bhieqqh')).toHaveLength(2);
  });

  test('one global table, PITR on in both Regions, replica in the recovery Region, deleted with the stack', () => {
    const tables = ordersTemplate.findResources('AWS::DynamoDB::GlobalTable');
    expect(Object.keys(tables)).toHaveLength(1);
    const [table] = Object.values(tables);
    expect(table.DeletionPolicy).toBe('Delete');
    expect(table.Properties.TableName).toBe('resilience-review-orders');
    const replicas = table.Properties.Replicas as { Region: string; PointInTimeRecoverySpecification: unknown; DeletionProtectionEnabled: boolean; Tags?: { Key: string }[] }[];
    expect(replicas.map(r => r.Region).sort()).toEqual(['eu-central-1', 'eu-west-1']);
    for (const r of replicas) {
      expect(r.PointInTimeRecoverySpecification).toEqual({ PointInTimeRecoveryEnabled: true });
      expect(r.DeletionProtectionEnabled).toBe(false);
      // The Lab's tag scenario adds Note; the deployed table never carries it.
      expect((r.Tags ?? []).map(t => t.Key)).not.toContain('Note');
    }
    ordersTemplate.resourceCountIs('AWS::DynamoDB::Table', 0);
  });

  test('the secret is replicated to the recovery Region by the same stack, without a fixed name', () => {
    const [secret] = Object.values(ordersTemplate.findResources('AWS::SecretsManager::Secret'));
    expect(secret.Properties.ReplicaRegions).toEqual([{ Region: 'eu-west-1' }]);
    expect(secret.Properties.Name).toBeUndefined();
    expect(secret.DeletionPolicy).toBe('Delete');
  });

  test('the override moves both replicas; nothing else names the recovery Region', () => {
    const other = Template.fromStack(synth('s3cret', 'eu-central-1', 'eu-north-1').orders);
    const [table] = Object.values(other.findResources('AWS::DynamoDB::GlobalTable'));
    expect((table.Properties.Replicas as { Region: string }[]).map(r => r.Region).sort()).toEqual(['eu-central-1', 'eu-north-1']);
    const [secret] = Object.values(other.findResources('AWS::SecretsManager::Secret'));
    expect(secret.Properties.ReplicaRegions).toEqual([{ Region: 'eu-north-1' }]);
  });

  test('isolated network: two AZs, no NAT, no internet gateway, one gateway and one interface endpoint', () => {
    ordersTemplate.resourceCountIs('AWS::EC2::Subnet', 2);
    ordersTemplate.resourceCountIs('AWS::EC2::NatGateway', 0);
    ordersTemplate.resourceCountIs('AWS::EC2::InternetGateway', 0);
    ordersTemplate.resourceCountIs('AWS::Backup::BackupPlan', 0);
    const endpoints = Object.values(ordersTemplate.findResources('AWS::EC2::VPCEndpoint')).map(e => e.Properties);
    expect(endpoints).toHaveLength(2);
    const gateway = endpoints.find(e => e.VpcEndpointType === 'Gateway')!;
    expect(JSON.stringify(gateway.ServiceName)).toContain('.dynamodb');
    const iface = endpoints.find(e => e.VpcEndpointType === 'Interface')!;
    expect(JSON.stringify(iface.ServiceName)).toContain('secretsmanager');
    expect(iface.PrivateDnsEnabled).toBe(true);
  });

  test('the endpoint sits in exactly the subnets of the function (what the Lab restores)', () => {
    const iface = Object.values(ordersTemplate.findResources('AWS::EC2::VPCEndpoint')).find(e => e.Properties.VpcEndpointType === 'Interface')!;
    const [fn] = Object.values(ordersTemplate.findResources('AWS::Lambda::Function', { Properties: { FunctionName: 'resilience-review-orders-api' } }));
    expect(iface.Properties.SubnetIds).toEqual(fn.Properties.VpcConfig.SubnetIds);
    expect(iface.Properties.SubnetIds).toHaveLength(2);
    // The Lab receives the same two subnets, in the same order, through the stack outputs.
    const engine = Object.values(labTemplate.findResources('AWS::Lambda::Function'))
      .find(f => JSON.stringify(f.Properties.FunctionName ?? '').includes('lab-engine'))!;
    const subnets = JSON.stringify(engine.Properties.Environment.Variables.FUNCTION_SUBNET_IDS);
    const first = subnets.indexOf('VpcappSubnet1'), second = subnets.indexOf('VpcappSubnet2');
    expect(first).toBeGreaterThan(-1);
    expect(second).toBeGreaterThan(first);
  });

  test('the endpoint accepts HTTPS from the function only', () => {
    const ingress = Object.values(ordersTemplate.findResources('AWS::EC2::SecurityGroupIngress')).map(r => r.Properties);
    expect(ingress).toHaveLength(1);
    expect(ingress[0]).toEqual(expect.objectContaining({ IpProtocol: 'tcp', FromPort: 443, ToPort: 443 }));
    expect(ingress[0].SourceSecurityGroupId).toBeDefined();
    // No inline ingress anywhere (egress of the function is open, but the subnets have no route out).
    for (const sg of Object.values(ordersTemplate.findResources('AWS::EC2::SecurityGroup'))) {
      expect(sg.Properties.SecurityGroupIngress).toBeUndefined();
    }
  });

  test('every API route is IAM-authorised (no anonymous access)', () => {
    const routes = Object.values(ordersTemplate.findResources('AWS::ApiGatewayV2::Route')).map(r => r.Properties);
    expect(routes.map(r => r.RouteKey).sort()).toEqual(['GET /orders', 'GET /orders/{orderId}', 'POST /orders']);
    for (const r of routes) expect(r.AuthorizationType).toBe('AWS_IAM');
  });

  test('the orders function log group is a stack resource, removed on destroy', () => {
    ordersTemplate.hasResource('AWS::Logs::LogGroup', {
      Properties: { LogGroupName: '/aws/lambda/resilience-review-orders-api' }, DeletionPolicy: 'Delete',
    });
  });

  test('Agent Space: Chat only (no webhook), no extra permission on the monitoring role', () => {
    const template = Template.fromStack(agentSpace);
    template.resourceCountIs('AWS::SecretsManager::Secret', 0);
    template.resourceCountIs('AWS::Lambda::Function', 0);
    const policies = JSON.stringify(template.findResources('AWS::IAM::Policy'));
    expect(policies).not.toContain('lambda:GetFunction');
    expect(policies).not.toContain('drs:');
    const outputs = Object.keys(template.toJSON().Outputs ?? {});
    expect(outputs).toEqual(expect.arrayContaining(['AgentSpaceId']));
  });

  test('the Lab role writes only to the one table (both Regions), the one endpoint and its subnets', () => {
    const statements = statementsOf(labTemplate);
    const res = (s: Statement) => JSON.stringify(s.Resource);
    const pitr = statements.find(s => s.Sid === 'PointInTimeRecoveryBothRegions')!;
    expect(res(pitr)).toContain(':dynamodb:eu-central-1:');
    expect(res(pitr)).toContain(':dynamodb:eu-west-1:');
    expect(res(pitr)).toContain(':table/resilience-review-orders');
    const tag = statements.find(s => s.Sid === 'ReadAndTagTheTable')!;
    expect(actions(tag)).toEqual(expect.arrayContaining(['dynamodb:TagResource', 'dynamodb:UntagResource']));
    expect(res(tag)).not.toContain('eu-west-1');
    const endpoint = statements.find(s => s.Sid === 'ChangeTheEndpointSubnets')!;
    expect(actions(endpoint)).toEqual(['ec2:ModifyVpcEndpoint']);
    expect(res(endpoint)).toContain(':vpc-endpoint/');
    // The endpoint's own security group (conditional resource of ModifyVpcEndpoint), and no other.
    expect(res(endpoint)).toContain(':security-group/');
    const endpointSgId = Object.entries(ordersTemplate.findResources('AWS::EC2::SecurityGroup'))
      .find(([, r]) => String(r.Properties.GroupDescription).startsWith('Secrets Manager interface endpoint'))![0];
    expect(res(endpoint)).toContain(endpointSgId);
    expect(res(endpoint).match(/:security-group\//g)).toHaveLength(1);
    for (const write of ['dynamodb:UpdateContinuousBackups', 'dynamodb:TagResource', 'dynamodb:UntagResource', 'ec2:ModifyVpcEndpoint']) {
      const granting = statements.filter(s => actions(s).includes(write));
      expect(granting).toHaveLength(1);
      expect(res(granting[0])).not.toBe('"*"');
    }
    for (const s of statements.filter(s => res(s) === '"*"')) {
      for (const a of actions(s)) expect(a).toMatch(/^(ec2:Describe\w+|aidevops:(Get|List)\w+)$/);
    }
    expect(JSON.stringify(statements)).not.toContain('secretsmanager:GetSecretValue');
  });

  test('the engine has the Lambda maximum for the endpoint revert, and the Lab is told the recovery Region', () => {
    const engine = Object.values(labTemplate.findResources('AWS::Lambda::Function'))
      .find(f => JSON.stringify(f.Properties.FunctionName ?? '').includes('lab-engine'))!;
    expect(engine.Properties.Timeout).toBe(900);
    const vars = engine.Properties.Environment.Variables;
    expect(vars.RECOVERY_REGION).toBe('eu-west-1');
    expect(vars.TABLE_NAME).toBe('resilience-review-orders');
    expect(vars.ORDERS_STACK_NAME).toBe('ResilienceReviewOrders-eu-central-1');
  });

  test('Basic Auth at the edge, CSRF header on state changes, IAM-auth function URL, deny-all without a password', () => {
    const [fn] = Object.values(labTemplate.findResources('AWS::CloudFront::Function'));
    expect(fn.Properties.FunctionCode).toContain(Buffer.from('presenter:s3cret').toString('base64'));
    expect(fn.Properties.FunctionCode).toContain('delete request.headers.authorization');
    expect(fn.Properties.FunctionCode).toContain(`!request.headers['${LAB_REQUEST_HEADER}']`);
    const ui = fs.readFileSync(path.join(__dirname, '..', '..', 'frontend', 'src', 'lab', 'api.ts'), 'utf-8');
    expect(ui).toContain(`const LAB_REQUEST_HEADER = '${LAB_REQUEST_HEADER}'`);
    labTemplate.hasResourceProperties('AWS::Lambda::Url', { AuthType: 'AWS_IAM' });
    labTemplate.hasResourceProperties('AWS::S3::Bucket', {
      PublicAccessBlockConfiguration: { BlockPublicAcls: true, BlockPublicPolicy: true, IgnorePublicAcls: true, RestrictPublicBuckets: true },
    });
    const denyAll = Template.fromStack(synth('').lab);
    const [denyFn] = Object.values(denyAll.findResources('AWS::CloudFront::Function'));
    expect(denyFn.Properties.FunctionCode).toContain('var expected = "";');
  });

  describe('the CloudFront Function, run against viewer requests', () => {
    type Headers = Record<string, { value: string }>;
    type EdgeResult = { statusCode?: number; headers?: Headers; uri?: string; method?: string };
    const load = (template: Template) => {
      const [fn] = Object.values(template.findResources('AWS::CloudFront::Function'));
      // The synthesized code as CloudFront runs it: a top-level `handler(event)`.
      return new Function(`${fn.Properties.FunctionCode}\nreturn handler;`)() as (event: unknown) => EdgeResult;
    };
    const basic = (user: string, password: string) => ({ value: `Basic ${Buffer.from(`${user}:${password}`).toString('base64')}` });
    const request = (method: string, uri: string, headers: Headers = {}) => ({ request: { method, uri, headers, querystring: {}, cookies: {} } });
    const handler = load(labTemplate);
    const good = { authorization: basic('presenter', 's3cret') };

    test('no or wrong credentials get the 401 with a Basic challenge, site and API alike', () => {
      for (const headers of [{} as Headers, { authorization: basic('presenter', 'wrong') }, { authorization: basic('someone', 's3cret') }, { authorization: { value: 'Bearer x' } }]) {
        for (const uri of ['/', '/index.html', '/admin/status']) {
          const out = handler(request('GET', uri, headers));
          expect(out.statusCode).toBe(401);
          expect(out.headers?.['www-authenticate'].value).toMatch(/^Basic realm=/);
        }
      }
    });

    test('the right credentials pass, and the Authorization header is removed before the SigV4-signed origin', () => {
      for (const uri of ['/', '/admin/status', '/admin/scenarios']) {
        const out = handler(request('GET', uri, { ...good }));
        expect(out.statusCode).toBeUndefined();
        expect(out.uri).toBe(uri);
        expect(out.headers).not.toHaveProperty('authorization');
      }
    });

    test(`state-changing /admin/* calls need the ${LAB_REQUEST_HEADER} header (CSRF); reads do not`, () => {
      for (const method of ['POST', 'DELETE', 'PUT', 'PATCH']) {
        expect(handler(request(method, '/admin/scenarios/endpoint-single-az/inject', { ...good })).statusCode).toBe(403);
        const ok = handler(request(method, '/admin/scenarios/endpoint-single-az/inject', { ...good, [LAB_REQUEST_HEADER]: { value: '1' } }));
        expect(ok.statusCode).toBeUndefined();
        expect(ok.headers).not.toHaveProperty('authorization');
      }
      expect(handler(request('HEAD', '/admin/status', { ...good })).statusCode).toBeUndefined();
      // Without credentials the CSRF header changes nothing: still the 401.
      expect(handler(request('POST', '/admin/scenarios/x/inject', { [LAB_REQUEST_HEADER]: { value: '1' } })).statusCode).toBe(401);
    });

    test('an empty password denies everything, even a request that sends the empty password', () => {
      const denyAll = load(Template.fromStack(synth('').lab));
      for (const headers of [{} as Headers, { authorization: basic('presenter', '') }, { authorization: { value: '' } }]) {
        expect(denyAll(request('GET', '/', headers)).statusCode).toBe(401);
      }
    });
  });

  test('CloudFront may invoke the function URL (OAC needs both permissions), scoped to this distribution', () => {
    const [distributionId] = Object.keys(labTemplate.findResources('AWS::CloudFront::Distribution'));
    const permissions = Object.values(labTemplate.findResources('AWS::Lambda::Permission'))
      .filter(p => p.Properties.Principal === 'cloudfront.amazonaws.com');
    for (const action of ['lambda:InvokeFunction', 'lambda:InvokeFunctionUrl']) {
      const granted = permissions.filter(p => p.Properties.Action === action);
      expect(granted).toHaveLength(1);
      expect(JSON.stringify(granted[0].Properties.SourceArn)).toContain(distributionId);
    }
  });

  test('no error-page mapping on the distribution: API errors reach the Lab as JSON with their status', () => {
    labTemplate.hasResourceProperties('AWS::CloudFront::Distribution', {
      DistributionConfig: Match.objectLike({ CustomErrorResponses: Match.absent() }),
    });
  });

  test('the Lab exports the edge function name, and both deploy scripts read the credentials back from its code', () => {
    labTemplate.hasOutput('BasicAuthFunctionName', {});
    const [fn] = Object.values(labTemplate.findResources('AWS::CloudFront::Function'));
    const code = String(fn.Properties.FunctionCode);
    const script = (name: string) => fs.readFileSync(path.join(__dirname, '..', '..', name), 'utf-8');
    // PowerShell: the regex deploy-all.ps1 applies to the downloaded function code.
    const ps = script('deploy-all.ps1');
    expect(ps).toContain('BasicAuthFunctionName');
    const psPattern = /\[regex\]::Match\(\(Get-Content -Raw \$codeFile\), '([^']+)'\)/.exec(ps)![1];
    const psMatch = new RegExp(psPattern).exec(code)!;
    expect(Buffer.from(psMatch[1], 'base64').toString()).toBe('presenter:s3cret');
    // Bash: the sed script deploy-all.sh runs (BSD and GNU sed both run it).
    const sh = script('deploy-all.sh');
    expect(sh).toContain('BasicAuthFunctionName');
    const sedScript = /sed -n '([^']+)' "\$code_file"/.exec(sh)![1];
    if (process.platform !== 'win32') {
      const encoded = execFileSync('sed', ['-n', sedScript], { input: code }).toString().trim();
      expect(Buffer.from(encoded, 'base64').toString()).toBe('presenter:s3cret');
      const denyAll = Object.values(Template.fromStack(synth('').lab).findResources('AWS::CloudFront::Function'))[0];
      expect(execFileSync('sed', ['-n', sedScript], { input: String(denyAll.Properties.FunctionCode) }).toString().trim()).toBe('');
    }
  });

  test('the destroy scripts take the recovery Region for a re-run after the orders stack is gone', () => {
    const sh = fs.readFileSync(path.join(__dirname, '..', '..', 'destroy-all.sh'), 'utf-8');
    expect(sh).toContain('--recovery-region) RECOVERY_REGION_OVERRIDE="$2"');
    expect(sh).toContain('RECOVERY_REGION="$RECOVERY_REGION_OVERRIDE"');
    const ps = fs.readFileSync(path.join(__dirname, '..', '..', 'destroy-all.ps1'), 'utf-8');
    expect(ps).toContain('[string]$RecoveryRegion = ""');
    // PowerShell variable names are case-insensitive: the deployed value needs its own name.
    expect(ps).not.toMatch(/\$recoveryRegion\s*=\s*Get-StackOutputOrEmpty/);
    expect(ps).toContain('$context += "recoveryRegion=$deployedRecoveryRegion"');
  });
});
