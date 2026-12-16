/**
 * The recovery Region of the orders workload: where the DynamoDB replica and the secret
 * replica live. Derived from the primary Region, overridable with `--context recoveryRegion=`
 * (deploy-all: `--recovery-region` / `-RecoveryRegion`).
 *
 * This table is the only place in the CDK code that names a Region. Each primary maps to a
 * nearby Region of the same partition (a global table replica cannot cross partitions). Opt-in
 * Regions are left out of the defaults: they must be enabled in the account before a replica
 * can be created there, so the builder chooses them explicitly with the override.
 */
export const RECOVERY_REGIONS: Readonly<Record<string, string>> = {
  // aws
  'us-east-1': 'us-west-2',
  'us-east-2': 'us-west-2',
  'us-west-1': 'us-west-2',
  'us-west-2': 'us-east-1',
  'ca-central-1': 'us-east-1',
  'sa-east-1': 'us-east-1',
  'eu-central-1': 'eu-west-1',
  'eu-west-1': 'eu-central-1',
  'eu-west-2': 'eu-west-1',
  'eu-west-3': 'eu-central-1',
  'eu-north-1': 'eu-central-1',
  'ap-northeast-1': 'ap-northeast-3',
  'ap-northeast-2': 'ap-northeast-1',
  'ap-northeast-3': 'ap-northeast-1',
  'ap-south-1': 'ap-southeast-1',
  'ap-southeast-1': 'ap-southeast-2',
  'ap-southeast-2': 'ap-southeast-1',
  // aws-us-gov
  'us-gov-west-1': 'us-gov-east-1',
  'us-gov-east-1': 'us-gov-west-1',
  // aws-cn
  'cn-north-1': 'cn-northwest-1',
  'cn-northwest-1': 'cn-north-1',
};

/** Partition of a Region name, from its prefix (the same rule the SDKs apply). */
export function partitionOf(region: string): string {
  if (region.startsWith('cn-')) return 'aws-cn';
  if (region.startsWith('us-gov-')) return 'aws-us-gov';
  if (region.startsWith('us-iso-')) return 'aws-iso';
  if (region.startsWith('us-isob-')) return 'aws-iso-b';
  return 'aws';
}

/**
 * The recovery Region for `primary`: the override when given, the table's entry otherwise.
 * Throws with the fix when there is none, or when the override is not a valid choice.
 */
export function resolveRecoveryRegion(primary: string, override?: string): string {
  const chosen = (override ?? '').trim() || RECOVERY_REGIONS[primary];
  if (!chosen) {
    throw new Error(`No default recovery Region for ${primary}. Choose one in the same partition: `
      + `deploy-all.sh --recovery-region <region> (or --context recoveryRegion=<region>).`);
  }
  if (!/^[a-z]{2}(-[a-z]+)+-\d+$/.test(chosen)) {
    throw new Error(`Recovery Region ${JSON.stringify(chosen)} is not a Region name.`);
  }
  if (chosen === primary) {
    throw new Error(`The recovery Region must differ from the primary Region (${primary}).`);
  }
  if (partitionOf(chosen) !== partitionOf(primary)) {
    throw new Error(`Recovery Region ${chosen} is in partition ${partitionOf(chosen)}, the primary ${primary} in `
      + `${partitionOf(primary)}: a DynamoDB global table cannot replicate across partitions.`);
  }
  return chosen;
}
