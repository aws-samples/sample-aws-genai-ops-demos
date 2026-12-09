#!/usr/bin/env node
import 'source-map-support/register';
import * as cdk from 'aws-cdk-lib';
import { AgathaStack } from '../lib/agatha-stack';
import { getRegion } from '../../../../../shared/utils/aws-utils';

const app = new cdk.App();

// Region from the shared util. No hardcoded account or region literals: the
// account comes from the ambient CDK_DEFAULT_ACCOUNT.
const region = getRegion();
const env = { account: process.env.CDK_DEFAULT_ACCOUNT, region };

// The stack creates its own VPC, EKS cluster (private API endpoint) and node
// group, so it needs no cluster inputs. Optional context only:
//   bedrockBaseModelId  base Bedrock model id without the region prefix
//   imageTag            use an existing image tag instead of building (destroy)
new AgathaStack(app, `EksSelfHealingAgent-${region}`, {
  env,
  description:
    'EKS Self-Healing Agent (Agatha): private-endpoint EKS cluster, agent image, IAM role and Helm release (uksb-do9bhieqqh)(tag:eks-self-healing-agent,resilience)',
  baseModelId: app.node.tryGetContext('bedrockBaseModelId'),
  imageTag: app.node.tryGetContext('imageTag'),
});

app.synth();
