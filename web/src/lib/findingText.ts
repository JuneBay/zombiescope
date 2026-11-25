import type { Finding } from '../types/report';

/** Detector ids whose AWS APIs report no idle age; the scanner sets age_days to 0. */
const AGE_NOT_REPORTED = new Set(['elastic_ip', 'load_balancer', 'nat_gateway']);

/** True when age_days is a real age (false for Elastic IPs, load balancers and NAT gateways). */
export function hasKnownAge(finding: Finding): boolean {
  return !AGE_NOT_REPORTED.has(finding.detector_id);
}

/** Text for the "Age" row in the coroner panel. */
export function formatAge(finding: Finding): string {
  return hasKnownAge(finding) ? `${finding.age_days} days` : 'not reported by AWS';
}

/** The AWS CLI command (shown, never run) that adds the zombiescope:ignore tag. */
export function getTagCommand(finding: Finding): string {
  if (finding.resource_type.includes('EC2') || finding.resource_type === 'aws:ec2:instance') {
    return `aws ec2 create-tags --resources ${finding.display_id} --tags Key=zombiescope:ignore,Value=true --region ${finding.region}`;
  }
  return `# Tag ${finding.display_id} with Key=zombiescope:ignore,Value=true`;
}
