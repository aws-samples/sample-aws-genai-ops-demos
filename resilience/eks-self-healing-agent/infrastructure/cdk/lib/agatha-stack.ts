import * as path from 'path';
import * as cdk from 'aws-cdk-lib';
import * as ecr_assets from 'aws-cdk-lib/aws-ecr-assets';
import * as ec2 from 'aws-cdk-lib/aws-ec2';
import * as eks from 'aws-cdk-lib/aws-eks';
import * as iam from 'aws-cdk-lib/aws-iam';
import * as s3assets from 'aws-cdk-lib/aws-s3-assets';
import { KubectlV36Layer } from '@aws-cdk/lambda-layer-kubectl-v36';
import { Construct } from 'constructs';
import { getBedrockModelId, getCrisPrefix, getInferenceProfileRegion } from './bedrock-model';

// The chart pins the namespace and the service account name. Keep these two
// values in sync with helm/agatha/templates/serviceaccount.yaml.
const NAMESPACE = 'default';
const SERVICE_ACCOUNT = 'agatha-sa';

const DEFAULT_BASE_MODEL_ID = 'anthropic.claude-sonnet-4-6';

export interface AgathaStackProps extends cdk.StackProps {
  /** Base Bedrock model id without the region prefix. */
  baseModelId?: string;
  /** Escape hatch: reference an existing image tag instead of building the image (used by destroy). */
  imageTag?: string;
}

export class AgathaStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props: AgathaStackProps) {
    super(scope, id, props);

    const region = this.region;
    const account = this.account;
    const partition = this.partition;

    // Bedrock model id with the region-aware prefix, passed to the pod as BEDROCK_MODEL.
    const baseModelId = props.baseModelId ?? DEFAULT_BASE_MODEL_ID;
    const crisPrefix = getCrisPrefix(region);
    const modelId = getBedrockModelId(baseModelId, region);
    const profileRegion = getInferenceProfileRegion(crisPrefix, partition, region);

    // Agent image. DockerImageAsset by default. With -c imageTag=<tag> the stack
    // references an image already pushed to the CDK bootstrap asset repository
    // (default qualifier), where DockerImageAsset stores it, so no Docker engine is
    // needed. deploy-all --destroy passes imageTag=destroy; that value is only used
    // to synthesize the template for deletion and is never deployed.
    let imageRepository: string;
    let imageTag: string;
    if (props.imageTag) {
      imageRepository = `${account}.dkr.ecr.${region}.${this.urlSuffix}/cdk-hnb659fds-container-assets-${account}-${region}`;
      imageTag = props.imageTag;
    } else {
      // The stack creates the node group (x86_64), so the image is always amd64.
      const asset = new ecr_assets.DockerImageAsset(this, 'AgathaImage', {
        directory: path.join(__dirname, '../../../agent'),
        file: 'Dockerfile',
        platform: ecr_assets.Platform.LINUX_AMD64,
      });
      imageRepository = asset.repository.repositoryUri;
      imageTag = asset.imageTag;
    }

    // Network: two AZs, private subnets for the nodes and the kubectl handler,
    // one NAT gateway so nodes can pull the image and reach Amazon Bedrock.
    const vpc = new ec2.Vpc(this, 'Vpc', {
      maxAzs: 2,
      natGateways: 1,
    });

    // Cluster with a PRIVATE API endpoint only. There is no public endpoint to
    // open and no kubectl role to create: CDK places the kubectl handler Lambda
    // inside the VPC and the cluster creator role is cluster admin.
    const cluster = new eks.Cluster(this, 'Cluster', {
      version: eks.KubernetesVersion.V1_36,
      vpc,
      vpcSubnets: [{ subnetType: ec2.SubnetType.PRIVATE_WITH_EGRESS }],
      endpointAccess: eks.EndpointAccess.PRIVATE,
      defaultCapacity: 0,
      kubectlLayer: new KubectlV36Layer(this, 'KubectlLayer'),
    });
    const nodes = cluster.addNodegroupCapacity('Nodes', {
      instanceTypes: [new ec2.InstanceType('t3.medium')],
      minSize: 2,
      desiredSize: 2,
      maxSize: 2,
      amiType: eks.NodegroupAmiType.AL2023_X86_64_STANDARD,
    });

    // Operator host for the demo steps. The API endpoint is private, so kubectl
    // must run inside the VPC. The instance has no inbound rules and no key
    // pair; connect with AWS Systems Manager Session Manager.
    const operatorRole = new iam.Role(this, 'OperatorRole', {
      description: 'Operator host for the Agatha demo (Session Manager + cluster admin)',
      assumedBy: new iam.ServicePrincipal('ec2.amazonaws.com'),
      managedPolicies: [iam.ManagedPolicy.fromAwsManagedPolicyName('AmazonSSMManagedInstanceCore')],
    });
    operatorRole.addToPolicy(
      new iam.PolicyStatement({
        sid: 'DescribeCluster',
        actions: ['eks:DescribeCluster'],
        resources: [cluster.clusterArn],
      }),
    );
    cluster.awsAuth.addMastersRole(operatorRole, 'operator');
    const operatorHost = new ec2.Instance(this, 'OperatorHost', {
      vpc,
      vpcSubnets: { subnetType: ec2.SubnetType.PRIVATE_WITH_EGRESS },
      instanceType: new ec2.InstanceType('t3.micro'),
      machineImage: ec2.MachineImage.latestAmazonLinux2023(),
      role: operatorRole,
      requireImdsv2: true,
      blockDevices: [
        {
          deviceName: '/dev/xvda',
          volume: ec2.BlockDeviceVolume.ebs(20, { encrypted: true }),
        },
      ],
    });
    operatorHost.userData.addCommands(
      'KVER=$(curl -fsSL https://dl.k8s.io/release/stable-1.35.txt)',
      'curl -fsSL -o /usr/local/bin/kubectl "https://dl.k8s.io/release/${KVER}/bin/linux/amd64/kubectl"',
      'chmod +x /usr/local/bin/kubectl',
    );
    cluster.connections.allowFrom(operatorHost, ec2.Port.tcp(443), 'Operator host to the private API endpoint');

    // IRSA role for the agent pod. The trust policy is limited to the agent
    // service account, and the only permission is invoking one Bedrock model.
    const issuer = cluster.clusterOpenIdConnectIssuer;
    const agentRole = new iam.Role(this, 'AgathaAgentRole', {
      description: 'IRSA role for the Agatha EKS self-healing agent (Bedrock InvokeModel only)',
      assumedBy: new iam.OpenIdConnectPrincipal(cluster.openIdConnectProvider, {
        StringEquals: new cdk.CfnJson(this, 'AgentRoleCondition', {
          value: {
            [`${issuer}:sub`]: `system:serviceaccount:${NAMESPACE}:${SERVICE_ACCOUNT}`,
            [`${issuer}:aud`]: 'sts.amazonaws.com',
          },
        }),
      }),
    });
    // Two ARN families for the one model: the foundation model (any region, to
    // cover cross-region inference) and the account-scoped inference profile.
    agentRole.addToPolicy(
      new iam.PolicyStatement({
        sid: 'BedrockInvokeModel',
        actions: ['bedrock:InvokeModel'],
        resources: [
          `arn:${partition}:bedrock:*::foundation-model/${baseModelId}`,
          `arn:${partition}:bedrock:${profileRegion}:${account}:inference-profile/${modelId}`,
        ],
      }),
    );

    // Chart directory is zipped and uploaded as an asset, then installed by the handler.
    const chartAsset = new s3assets.Asset(this, 'ChartAsset', {
      path: path.join(__dirname, '../../../helm/agatha'),
    });
    const helmRelease = new eks.HelmChart(this, 'AgathaRelease', {
      cluster,
      chartAsset,
      release: 'agatha',
      namespace: NAMESPACE,
      createNamespace: false,
      values: {
        image: {
          repository: imageRepository,
          tag: imageTag,
          pullPolicy: 'IfNotPresent',
        },
        config: {
          awsRegion: region,
          bedrockModel: modelId,
        },
        serviceAccount: {
          name: SERVICE_ACCOUNT,
          irsaRoleArn: agentRole.roleArn,
        },
      },
    });
    helmRelease.node.addDependency(agentRole);
    helmRelease.node.addDependency(nodes);

    new cdk.CfnOutput(this, 'ClusterName', { value: cluster.clusterName });
    new cdk.CfnOutput(this, 'OperatorHostId', { value: operatorHost.instanceId });
    new cdk.CfnOutput(this, 'ConnectCommand', {
      value: `aws ssm start-session --target ${operatorHost.instanceId} --region ${region}`,
    });
    new cdk.CfnOutput(this, 'KubeconfigCommand', {
      value: `aws eks update-kubeconfig --name ${cluster.clusterName} --region ${region}`,
    });
    new cdk.CfnOutput(this, 'AgentRoleArn', { value: agentRole.roleArn });
    new cdk.CfnOutput(this, 'ImageUri', { value: `${imageRepository}:${imageTag}` });
    new cdk.CfnOutput(this, 'BedrockModelId', { value: modelId });
    new cdk.CfnOutput(this, 'HelmRelease', { value: 'agatha' });
    new cdk.CfnOutput(this, 'Region', { value: region });
  }
}
