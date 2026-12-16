import * as cdk from 'aws-cdk-lib';
import * as apigwv2 from 'aws-cdk-lib/aws-apigatewayv2';
import { HttpIamAuthorizer } from 'aws-cdk-lib/aws-apigatewayv2-authorizers';
import { HttpLambdaIntegration } from 'aws-cdk-lib/aws-apigatewayv2-integrations';
import * as dynamodb from 'aws-cdk-lib/aws-dynamodb';
import * as ec2 from 'aws-cdk-lib/aws-ec2';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as logs from 'aws-cdk-lib/aws-logs';
import * as secretsmanager from 'aws-cdk-lib/aws-secretsmanager';
import { Construct } from 'constructs';
import * as path from 'path';

/**
 * The workload the skill reviews: a small serverless orders API, all in this one stack (the
 * prompt names it, ResilienceReviewOrders-<region>). Nothing of the Lab or the Agent Space
 * lives here, so the review sees the workload and only the workload.
 *
 *   HTTP API (IAM-authorised routes, no anonymous access)
 *     -> one Lambda function in two private isolated subnets, one per AZ
 *          -> DynamoDB global table <project>-orders (replica in the recovery Region,
 *             point-in-time recovery on in both), through a DynamoDB gateway endpoint
 *          -> a Secrets Manager secret (replicated to the recovery Region), read through a
 *             Secrets Manager interface endpoint with a network interface in both AZs
 *
 * No NAT gateway, no internet gateway, no AWS Backup plan, no synthetic traffic: a second
 * network path or a second restore path would blur the AZ and bad-data scenarios, and the
 * skill reads configuration, not metrics. The replica and the secret replica are created by
 * this stack, so the recovery Region needs no CDK bootstrap.
 */
export interface OrdersStackProps extends cdk.StackProps {
  projectName: string;
  /** Same partition as the stack's Region, resolved in bin/app.ts (lib/recovery-region.ts). */
  recoveryRegion: string;
}

export class OrdersStack extends cdk.Stack {
  public readonly recoveryRegion: string;
  public readonly table: dynamodb.TableV2;
  public readonly tableName: string;
  public readonly secret: secretsmanager.Secret;
  public readonly ordersFunction: lambda.Function;
  public readonly functionName: string;
  public readonly secretsEndpoint: ec2.InterfaceVpcEndpoint;
  /** The endpoint's security group: EC2 may authorise it when the Lab adds a subnet back. */
  public readonly secretsEndpointSecurityGroup: ec2.SecurityGroup;
  /** The function's subnets, one per AZ, in CDK order; the endpoint has an interface in each. */
  public readonly functionSubnetIds: string[];

  constructor(scope: Construct, id: string, props: OrdersStackProps) {
    super(scope, id, props);
    const { projectName, recoveryRegion } = props;
    this.recoveryRegion = recoveryRegion;
    this.tableName = `${projectName}-orders`;
    this.functionName = `${projectName}-orders-api`;

    // -- Network: two AZs, isolated subnets only (no route to the internet) ------------------
    const vpc = new ec2.Vpc(this, 'Vpc', {
      ipAddresses: ec2.IpAddresses.cidr('10.40.0.0/16'),
      maxAzs: 2,
      natGateways: 0,
      subnetConfiguration: [{ name: 'app', subnetType: ec2.SubnetType.PRIVATE_ISOLATED, cidrMask: 24 }],
      gatewayEndpoints: { DynamoDb: { service: ec2.GatewayVpcEndpointAwsService.DYNAMODB } },
    });
    const subnets = vpc.isolatedSubnets;
    this.functionSubnetIds = subnets.map(s => s.subnetId);

    const functionSg = new ec2.SecurityGroup(this, 'FunctionSecurityGroup', {
      vpc, description: 'Orders API function (isolated subnets: no route beyond the VPC endpoints)', allowAllOutbound: true,
    });
    const endpointSg = new ec2.SecurityGroup(this, 'SecretsEndpointSecurityGroup', {
      vpc, description: 'Secrets Manager interface endpoint: HTTPS from the orders function only', allowAllOutbound: false,
    });
    endpointSg.addIngressRule(functionSg, ec2.Port.tcp(443), 'HTTPS from the orders function');
    this.secretsEndpointSecurityGroup = endpointSg;

    this.secretsEndpoint = vpc.addInterfaceEndpoint('SecretsManagerEndpoint', {
      service: ec2.InterfaceVpcEndpointAwsService.SECRETS_MANAGER,
      privateDnsEnabled: true,
      subnets: { subnets },
      securityGroups: [endpointSg],
      open: false,
    });

    // -- Data: the orders, source of truth ----------------------------------------------------
    // Global table (AWS::DynamoDB::GlobalTable): the replica is a property of this resource, so
    // deleting the stack deletes both Regions. Point-in-time recovery on every replica, with the
    // service's default recovery period (the Lab's revert sets none either).
    this.table = new dynamodb.TableV2(this, 'Orders', {
      tableName: this.tableName,
      partitionKey: { name: 'orderId', type: dynamodb.AttributeType.STRING },
      billing: dynamodb.Billing.onDemand(),
      pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
      replicas: [{ region: recoveryRegion }],
      deletionProtection: false,
      removalPolicy: cdk.RemovalPolicy.DESTROY,
    });

    // The payment-provider key the function reads at cold start. No explicit name: a deleted
    // secret's name stays reserved, and a fixed name would block the next deploy's replica.
    this.secret = new secretsmanager.Secret(this, 'PaymentProviderSecret', {
      description: 'Orders API: payment-provider API key (demo value, generated at deploy)',
      generateSecretString: {
        secretStringTemplate: JSON.stringify({ provider: 'example-payments' }),
        generateStringKey: 'apiKey',
        excludePunctuation: true,
        passwordLength: 32,
      },
      replicaRegions: [{ region: recoveryRegion }],
      removalPolicy: cdk.RemovalPolicy.DESTROY,
    });

    // -- Compute -----------------------------------------------------------------------------
    const logGroup = new logs.LogGroup(this, 'OrdersFunctionLogs', {
      logGroupName: `/aws/lambda/${this.functionName}`,
      retention: logs.RetentionDays.ONE_WEEK,
      removalPolicy: cdk.RemovalPolicy.DESTROY,
    });
    this.ordersFunction = new lambda.Function(this, 'OrdersFunction', {
      functionName: this.functionName,
      description: 'Orders API: create, read and list orders',
      runtime: lambda.Runtime.PYTHON_3_13,
      handler: 'index.handler',
      code: lambda.Code.fromAsset(path.join(__dirname, '..', 'lambda', 'orders-api')),
      memorySize: 256,
      timeout: cdk.Duration.seconds(60),
      vpc,
      vpcSubnets: { subnets },
      securityGroups: [functionSg],
      logGroup,
      environment: {
        TABLE_NAME: this.tableName,
        SECRET_ARN: this.secret.secretArn,
      },
    });
    this.ordersFunction.node.addDependency(this.secretsEndpoint);
    this.table.grantReadWriteData(this.ordersFunction);
    this.secret.grantRead(this.ordersFunction);

    // -- Entry: HTTP API, every route signed with SigV4 (IAM) ---------------------------------
    const api = new apigwv2.HttpApi(this, 'Api', {
      apiName: `${projectName}-orders`,
      description: 'Orders API (IAM-authorised routes)',
      defaultAuthorizer: new HttpIamAuthorizer(),
    });
    const integration = new HttpLambdaIntegration('OrdersIntegration', this.ordersFunction);
    api.addRoutes({ path: '/orders', methods: [apigwv2.HttpMethod.GET, apigwv2.HttpMethod.POST], integration });
    api.addRoutes({ path: '/orders/{orderId}', methods: [apigwv2.HttpMethod.GET], integration });

    cdk.Tags.of(this).add('Application', 'orders-api');

    new cdk.CfnOutput(this, 'TableName', { value: this.tableName, description: 'DynamoDB global table of the orders' });
    new cdk.CfnOutput(this, 'TableArn', { value: this.table.tableArn });
    new cdk.CfnOutput(this, 'RecoveryRegion', { value: recoveryRegion, description: 'Region of the table replica and the secret replica' });
    new cdk.CfnOutput(this, 'SecretArn', { value: this.secret.secretArn });
    new cdk.CfnOutput(this, 'FunctionName', { value: this.functionName });
    new cdk.CfnOutput(this, 'SecretsEndpointId', { value: this.secretsEndpoint.vpcEndpointId });
    new cdk.CfnOutput(this, 'ApiUrl', { value: api.apiEndpoint, description: 'Orders API (requests must be SigV4-signed)' });
  }
}
