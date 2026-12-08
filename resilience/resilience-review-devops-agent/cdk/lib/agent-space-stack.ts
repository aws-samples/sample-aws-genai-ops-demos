import * as cdk from 'aws-cdk-lib';
import { Construct } from 'constructs';
import { DevOpsAgentSpace } from '../../../../shared/devops-agent/agent-space/cdk/agent-space';

/**
 * The AWS DevOps Agent Agent Space of the demo: the shared construct (roles, operator app, AWS
 * monitor association) plus the outputs deploy-all reads and passes to the Lab as --context.
 *
 * Chat only: the skill declares one agent type (CHAT), nothing starts an investigation, so the
 * eventChannel webhook is off (no webhook, no HMAC secret, no provisioner Lambda).
 *
 * The monitoring role keeps the managed AIDevOpsAgentAccessPolicy and nothing more. The skill's
 * optional extras (lambda:GetFunction, drs:DescribeSourceServers) are left out on purpose:
 * GetFunction returns a download link to the function code. The review then reports the code
 * location and Elastic Disaster Recovery as not checked.
 */
export interface AgentSpaceStackProps extends cdk.StackProps {
  projectName: string;
}

export class AgentSpaceStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props: AgentSpaceStackProps) {
    super(scope, id, props);

    const space = new DevOpsAgentSpace(this, 'Space', {
      name: props.projectName,
      description: 'Agent Space for the resilience review demo (orders API)',
      enableWebhook: false,
    });

    new cdk.CfnOutput(this, 'AgentSpaceId', { value: space.agentSpaceId, description: 'DevOps Agent Agent Space ID' });
    new cdk.CfnOutput(this, 'AgentSpaceArn', { value: space.agentSpaceArn, description: 'DevOps Agent Agent Space ARN' });
    new cdk.CfnOutput(this, 'OperatorRoleArn', { value: space.operatorRole.roleArn, description: 'Operator app (web console) role' });
  }
}
