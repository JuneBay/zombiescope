# Scanner – Requirements

## Requirement IDs

| ID | Area |
|----|------|
| R01 | CLI entry point |
| R02 | Region discovery |
| R03 | Read-only enforcement |
| R04 | Detector: unattached EBS volumes |
| R05 | Detector: unassociated Elastic IPs |
| R06 | Detector: stopped EC2 instances with EBS storage |
| R07 | Detector: orphaned EBS snapshots |
| R08 | Detector: load balancers with no healthy targets |
| R09 | Detector: NAT gateways with low traffic |
| R10 | Finding fields |
| R11 | Cost estimation |
| R12 | Exorcism plan |
| R13 | Rule-based coroner |
| R14 | Report output and schema validation |
| R15 | Redaction / ID sanitisation |
| R16 | Scan metadata |
| R17 | Error handling per region |
| R18 | API throttle handling |
| R19 | Credential handling |
| R20 | Demo data |
| R21 | Price table accuracy (Bulk API source) |

---

## R01 – CLI entry point

**US-01** As a user I want to run a single command that scans my AWS account and writes a report file, so that I can open the results in the web UI without writing any code.

- WHEN the user runs `zombiescope scan` THEN THE SYSTEM SHALL accept `--regions` (comma-separated region names or the literal `all`), `--out` (output file path, default `report.json`), `--coroner` (flag to attach rule-based coroner notes), and `--redact` (flag to hash resource IDs, on by default).
- WHEN `--regions all` is supplied THEN THE SYSTEM SHALL query EC2 `DescribeRegions` with `Filters=[{"Name":"opt-in-status","Values":["opt-in-not-required","opted-in"]}]` to build the region list.
- WHEN `--regions` lists one or more explicit region names THEN THE SYSTEM SHALL scan only those regions and skip the auto-discovery call.
- WHEN the scan completes without fatal error and at least one region was scanned THEN THE SYSTEM SHALL exit with code 0 and print the output file path to stdout. WHEN no region could be scanned THEN THE SYSTEM SHALL still write the report and exit with code 1.
- WHEN the scan fails fatally (missing, incomplete or expired credentials, including `aws login` and SSO errors, or every region failing with an authentication error code) THEN THE SYSTEM SHALL exit with code 1, print a human-readable error message to stderr and write no report.

---

## R02 – Region discovery

**US-02** As a user I want all enabled regions scanned by default, so that I do not miss idle resources created in a region I forgot about.

- WHEN region discovery is requested THEN THE SYSTEM SHALL call `ec2.DescribeRegions` once and derive the list from the response, never from a hardcoded list.
- WHEN a region in the discovered list fails during scanning THEN THE SYSTEM SHALL record it as skipped (see R17) and continue with the remaining regions.

---

## R03 – Read-only enforcement

**US-03** As a user I want confidence that the scanner cannot modify or delete any resource, so that I can safely run it on a production account.

- WHEN any detector or helper function makes a boto3 call THEN THE SYSTEM SHALL use only operation names that begin with `Describe`, `List`, or `Get`.
- WHEN the test suite runs THEN THE SYSTEM SHALL include a test that statically scans all Python source files under `scanner/zombiescope/` and fails if any boto3 client call uses an operation name outside the allowed prefixes.
- THE SYSTEM SHALL NOT accept AWS credentials with write permissions; the scanner must work with a read-only IAM policy.

---

## R04 – Detector: unattached EBS volumes

**US-04** As a user I want to find EBS volumes that are not attached to any instance, so that I can stop paying for storage nobody uses.

- WHEN scanning a region THEN THE SYSTEM SHALL call `ec2.DescribeVolumes` with filter `status=available` to find volumes in the `available` state.
- WHEN a volume tagged `zombiescope:ignore=true` is found THEN THE SYSTEM SHALL skip it.
- WHEN a volume was created less than 14 days ago (constant `MIN_VOLUME_AGE_DAYS`) THEN THE SYSTEM SHALL skip it.
- WHEN an unattached volume is found THEN THE SYSTEM SHALL record evidence including: volume state (`available`), volume type, size in GiB, and the number of days since `CreateTime`.
- WHEN calculating age THEN THE SYSTEM SHALL use `CreateTime` from the volume as the "death date".

---

## R05 – Detector: unassociated Elastic IPs

**US-05** As a user I want to find Elastic IP addresses not associated with any resource, so that I can stop the per-hour idle charge.

- WHEN scanning a region THEN THE SYSTEM SHALL call `ec2.DescribeAddresses` and filter for addresses where `AssociationId` is absent.
- An unassociated Elastic IP SHALL be reported regardless of age (DescribeAddresses gives no allocation time). WHEN `PublicIpv4Pool` is missing or `amazon` THE SYSTEM SHALL keep the standard cost. For every other value THE SYSTEM SHALL still report the address (never skip it) with `monthly_cost_usd` 0 and an "Address pool: <pool> (...)" evidence line (the pool ID is hashed when redacted): `ipv4pool-ec2-` prefix: "(a public IPv4 pool you own, not the Amazon pool; AWS does not charge for BYOIP addresses)" (our reading of the prefix, not an AWS statement); `ipam-pool-` prefix: "(IPAM pool; it may be an Amazon-provided contiguous IPv4 block at $0.008 per hour or BYOIP at no charge; the scan cannot tell which, so the cost is not counted)"; any other value: "(not the Amazon pool; the scan does not know its price, so the cost is not counted)" (https://aws.amazon.com/vpc/pricing/, https://docs.aws.amazon.com/cli/latest/reference/ec2/allocate-address.html). WHEN `ServiceManaged` is set (values `alb`, `nlb`, `rnat`, `rds`; https://docs.aws.amazon.com/AWSEC2/latest/APIReference/API_Address.html) THE SYSTEM SHALL still report the address, add the evidence line "Managed by service: <value> (DescribeAddresses ServiceManaged)", and write a plan with comments only and no runnable line: "# Managed by service: <value> (DescribeAddresses ServiceManaged)." and "# No release command is given for a service-managed address; manage it in that service." (No AWS page read says how such an address is released.) The redacted pool ID is shown as `pool-<hash>` for every pool kind.

- WHEN an unassociated EIP is found THEN THE SYSTEM SHALL record evidence including: allocation ID and domain (`vpc` or `standard`). With `--redact` the public IP is not put in the evidence at all (even hashed it could be brute-forced); with `--no-redact` it is shown.
- WHEN the EIP has the tag `zombiescope:ignore=true` THEN THE SYSTEM SHALL skip it.

---

## R06 – Detector: stopped EC2 instances with EBS storage

**US-06** As a user I want to find EC2 instances that are stopped but still holding EBS volumes, so that I can recover the storage cost.

- WHEN scanning a region THEN THE SYSTEM SHALL call `ec2.DescribeInstances` with filter `instance-state-name=stopped`.
- WHEN a stopped instance is found THEN THE SYSTEM SHALL enumerate its attached EBS volumes via the `BlockDeviceMappings` field and sum their total GiB.
- WHEN the total attached storage is greater than 0 GiB THEN THE SYSTEM SHALL create a finding with evidence including: instance state (`stopped`), number of attached volumes, total storage GiB, and days since the instance was last stopped (`StateTransitionReason` or `StateReason`).
- WHEN the instance has the tag `zombiescope:ignore=true` THEN THE SYSTEM SHALL skip it.
- WHEN the instance has the tag key `aws:autoscaling:groupName` (it belongs to an Auto Scaling group) THEN THE SYSTEM SHALL skip it.
- WHEN the stop time is known and the instance was stopped less than 14 days ago (constant `MIN_STOPPED_DAYS`) THEN THE SYSTEM SHALL skip it. WHEN the stop time is unknown THE SYSTEM SHALL keep the finding and keep the "since launch" age wording.

---

## R07 – Detector: orphaned EBS snapshots

**US-07** As a user I want to find EBS snapshots whose source volume ID is not found and that are not referenced by an AMI, a launch template or a launch configuration, so that I can avoid paying indefinitely for stale backups.

- WHEN scanning a region THEN THE SYSTEM SHALL call `ec2.DescribeSnapshots` with filter `owner-id=self` to restrict to account-owned snapshots.
- WHEN evaluating a snapshot THEN THE SYSTEM SHALL call `ec2.DescribeVolumes` to check whether the `VolumeId` in the snapshot still exists.
- WHEN evaluating a snapshot THEN THE SYSTEM SHALL call `ec2.DescribeImages` with `Owners=["self"]` and `IncludeDisabled=true` (by default disabled AMIs are left out) and treat a snapshot referenced by any of those AMIs as in use (launch templates and launch configurations are read as well; see below).
- WHEN a snapshot is older than 90 days AND its source volume is not found AND it is not referenced by an AMI, a launch template or a launch configuration THEN THE SYSTEM SHALL create a finding with evidence including: snapshot age in days, size in GiB, and the source volume ID (redacted) with the text "not found (this snapshot may be a copy; copies have an arbitrary volume ID)". THE SYSTEM SHALL NOT state that the source volume no longer exists, because snapshots made by a copy operation carry an arbitrary volume ID (https://docs.aws.amazon.com/AWSEC2/latest/APIReference/API_Snapshot.html). The plan header and the coroner texts SHALL say the volume ID is not found and that the user must check the snapshot is not a copy kept on purpose (for example a cross-region or cross-account disaster-recovery copy).
- WHEN the snapshot has any tag whose key starts with `aws:backup:` (managed by AWS Backup) THEN THE SYSTEM SHALL skip it.
- WHEN a snapshot passes every other check AND has a tag key starting with `aws:dlm:` (Data Lifecycle Manager) THE SYSTEM SHALL decide by the `aws:dlm:expirationTime` and `aws:dlm:archived` tags, checking in this order (https://docs.aws.amazon.com/ebs/latest/userguide/snapshot-ami-policy.html, https://docs.aws.amazon.com/ebs/latest/userguide/dlm-elements.html): (1) the `aws:dlm:archived` tag is present: report, with the evidence line "Archived by a Data Lifecycle Manager schedule (aws:dlm:archived); the policy's archive retention rule may still delete it, and the scan does not read DLM policies; check the policy before deleting", and do not apply (3) or (4); (2) no `aws:dlm:expirationTime` tag: report, with the evidence line "Tagged by Data Lifecycle Manager with no aws:dlm:expirationTime tag; AWS documents that tag for age-based schedules, so this is taken to be a count-based schedule snapshot, which DLM no longer manages once the source volume is deleted; it may also be a DLM copy whose copy rule still keeps it; check the policy before deleting"; (3) the tag parses as a date-time and is in the past: report, with the evidence line "Tagged by Data Lifecycle Manager; aws:dlm:expirationTime <value> has passed and DLM has not deleted it. AWS lists several causes, among them: the last snapshot of a deleted volume, a policy in the error state, or an archive-enabled schedule (the tag is then the archive time). The scan does not read DLM policies; check the policy before deleting"; (4) the tag is in the future or not parseable: do not report. THE SYSTEM SHALL parse only ISO 8601 date-times with `Z` or an offset, with or without fractional seconds (the AWS pages do not give the format). The plan header SHALL repeat the matching evidence sentence. Hidden cases: a future or unreadable `aws:dlm:expirationTime` is not reported. The AWS pages do not say whether `aws:dlm:` tags are put on cross-Region or cross-account copies. The scan does not read DLM policies, so a copy that a copy rule still keeps can be reported; check the policy before deleting.
- WHEN a snapshot would otherwise be reported THEN THE SYSTEM SHALL, once per region, read every `BlockDeviceMappings[].Ebs.SnapshotId` of every version of every launch template (`ec2.DescribeLaunchTemplates`, then `ec2.DescribeLaunchTemplateVersions` per template with no `Versions` parameter, through the paginators, because an Auto Scaling group can pin any version) and of every launch configuration (`autoscaling.DescribeLaunchConfigurations`), and treat those snapshots as in use. A failed call (including AccessDenied) fails the detector and creates no finding. The evidence line SHALL read "Not referenced by any AMI, launch template or launch configuration".
- WHEN the snapshot `StorageTier` is `archive` THE SYSTEM SHALL add an evidence line and a plan header comment saying the estimate uses the standard snapshot rate and archived snapshots have a 90-day minimum archive period with early deletion charged pro rata (https://docs.aws.amazon.com/ebs/latest/userguide/snapshot-archive-pricing.html). The price table has no archive rate.
- WHEN the snapshot has the tag `zombiescope:backup` or its description starts with "ZombieScope pre-delete backup" (made by the cleanup plans) THEN THE SYSTEM SHALL skip it.
- WHEN the snapshot has the tag `zombiescope:ignore=true` THEN THE SYSTEM SHALL skip it.

---

## R08 – Detector: load balancers with no healthy targets

**US-08** As a user I want to find load balancers that have no registered or healthy targets, so that I can recover the per-hour LB charge.

- WHEN scanning a region THEN THE SYSTEM SHALL call `elbv2.DescribeLoadBalancers` to list ALBs and NLBs, and `elb.DescribeLoadBalancers` to list CLBs.
- FOR EACH ALB or NLB THEN THE SYSTEM SHALL call `elbv2.DescribeTargetGroups` (all pages, through the paginator) and then `elbv2.DescribeTargetHealth` for each target group. THE SYSTEM SHALL create a finding only when no target is registered in any target group, or every registered target is in state `unused` or `draining`. A registered target in any other state (`healthy`, `unhealthy`, `initial`, `unavailable`) means the load balancer is in use, because AWS fails open and routes to all targets when every target is unhealthy (ALB: https://docs.aws.amazon.com/elasticloadbalancing/latest/application/target-group-health-checks.html, NLB: https://docs.aws.amazon.com/elasticloadbalancing/latest/network/target-group-health-checks.html).
- A target in state `unavailable` with reason `Target.HealthCheckDisabled` (the default for Lambda target groups) SHALL count as in use.
- WHEN an ALB has no target in use (no target groups, or no registered target other than `unused`/`draining`) THEN THE SYSTEM SHALL call `elbv2.DescribeListeners` and `elbv2.DescribeRules`, whatever its number of target groups; if any listener default action or rule action is `redirect` or `fixed-response`, THE SYSTEM SHALL NOT create a finding. If these calls fail, the detector fails (recorded in `meta.detectors_failed`) and no finding is created.
- WHEN an ALB or NLB would otherwise be reported THEN THE SYSTEM SHALL, once per region, read every Auto Scaling group's `TargetGroupARNs` and `TrafficSources[].Identifier` (`autoscaling.DescribeAutoScalingGroups`, through the paginator; DescribeLoadBalancerTargetGroups does not cover target groups attached with AttachTrafficSources) and, from every ECS service's `loadBalancers` and every task set's `loadBalancers`, the `targetGroupArn`, the `loadBalancerName` and `advancedConfiguration.alternateTargetGroupArn` (`ecs.ListClusters`, `ecs.ListServices`, `ecs.DescribeServices` in batches of at most 10 services; https://docs.aws.amazon.com/AmazonECS/latest/APIReference/API_LoadBalancer.html). A load balancer with any target group in either set SHALL NOT be reported (scaled to zero, not abandoned). FOR EACH CLB that would otherwise be reported THE SYSTEM SHALL skip it when an Auto Scaling group lists its name in `LoadBalancerNames` or `TrafficSources`, or an ECS service or task set names it in `loadBalancerName`. If any of these calls fails (including AccessDenied), the detector fails (recorded in `meta.detectors_failed`) and no load balancer finding is created.
- THE SYSTEM SHALL skip load balancers in state `provisioning` and Gateway load balancers (the price table has no Gateway Load Balancer rate).
- FOR EACH CLB THE SYSTEM SHALL create a finding only when it has no registered instance at all. A CLB whose registered instances are all `OutOfService` is not reported (same rule as ALB/NLB). `elb.DescribeInstanceHealth` supplies the evidence line "Healthy instances (InService): N".
- WHEN a load balancer finding is created THEN THE SYSTEM SHALL record evidence including: LB type (ALB/NLB/CLB), number of target groups (ALB/NLB) or registered instances (CLB), and the registered target count with their states (for example "Registered targets: 2 (draining 2)").
- THE SYSTEM SHALL skip load balancers created less than 14 days ago (elbv2 and elb `CreatedTime`; same 14-day floor as volumes, stopped instances and NAT gateways), because their targets may not be registered yet. WHEN `CreatedTime` is missing THE SYSTEM SHALL NOT skip the load balancer and SHALL add the evidence line "Created: unknown".
- WHEN the load balancer has the tag `zombiescope:ignore=true` THEN THE SYSTEM SHALL skip it.

---

## R09 – Detector: NAT gateways with low traffic

**US-09** As a user I want to find NAT gateways that have processed almost no traffic in the past 14 days, so that I can remove the per-hour idle charge.

- WHEN scanning a region THEN THE SYSTEM SHALL call `ec2.DescribeNatGateways` with filter `state=available` to list running NAT gateways.
- FOR EACH NAT gateway THEN THE SYSTEM SHALL call `cloudwatch.GetMetricData` for the metric `BytesOutToDestination` in the `AWS/NATGateway` namespace (https://docs.aws.amazon.com/vpc/latest/userguide/metrics-dimensions-nat-gateway.html), summed over the past 14 days.
- WHEN `AvailabilityMode` (read with `.get`) is `regional` THEN THE SYSTEM SHALL NOT report the gateway, because the metrics of a regional NAT gateway use the `NatGatewayId` and `AvailabilityZone` dimensions together and VPC pricing charges it per Availability Zone.
- WHEN total bytes out over 14 days is below 1 MB (1 048 576 bytes) THEN THE SYSTEM SHALL create a finding with evidence including: total bytes transferred, observation window in days (14), and NAT gateway state.
- WHEN the NAT gateway has the tag `zombiescope:ignore=true` THEN THE SYSTEM SHALL skip it.
- WHEN the NAT gateway was created less than 14 days ago (`CreateTime`) THEN THE SYSTEM SHALL skip it, because the 14-day traffic window has not been measured.
- The cleanup plan SHALL list the NAT gateway's Elastic IP allocation ID(s) and include a commented `aws ec2 release-address` step after `aws ec2 wait nat-gateway-deleted`, with a warning that a released address goes back to the pool (AWS says you might be able to recover it, but not if it was allocated to another account or recovery would exceed your Elastic IP quota). The plan SHALL also warn that route table entries pointing at the NAT gateway are left without a target after deletion, and that the 1 MiB test uses only `BytesOutToDestination` (bytes sent out through the NAT gateway to the destination).
- The Elastic IP cleanup plan SHALL warn that a released address goes back to the pool: "AWS says you might be able to recover it, but not if it was allocated to another account or recovery would exceed your Elastic IP quota" (ReleaseAddress and "Recover an Elastic IP address" pages).
- Deletion text for volumes and snapshots SHALL say "cannot be restored unless a Recycle Bin retention rule matches it" (EBS Recycle Bin page), not "permanent".
- Instances and volumes with `Operator.Managed` true SHALL be skipped (EC2 user guide, "Amazon EC2 managed instances"); snapshots tagged `CreatedBy` = `EC2 Fast Launch` SHALL be skipped; launch templates SHALL be read with `IncludeManagedResources=True` only when the client model has that parameter; with no `Operator` member in the Volume shape the scanner SHALL write one warning line to stderr.
- The load balancer plan header SHALL say: "Not checked: Spot Fleet LoadBalancersConfig, target groups managed from Kubernetes, or any other owner that can scale to zero." (the Classic variant omits the Kubernetes part).
- Fourteenth review (independent review 14), rules for every detector:
  - A finding whose plan has no runnable command (no line that starts with `aws ` after stripping spaces) SHALL have `monthly_cost_usd` 0.00 and the evidence line "Cost not counted: no command is given for this finding." This applies to service-managed Elastic IPs, stopped Spot Instances and NAT gateways found with a botocore that has no `NatGateway.AvailabilityMode` member, and Elastic IPs found with a botocore that has no `Address.ServiceManaged` member. The scan applies this rule to every finding after its detector returns (sixteenth review).
  - NAT gateways: WHEN the botocore model has no `NatGateway.AvailabilityMode` member THE SYSTEM SHALL print once to stderr "botocore <version> has no NatGateway AvailabilityMode field; regional NAT gateways cannot be told apart from zonal ones, so NAT gateway findings get no delete command. Upgrade boto3/botocore.", keep the finding with a comments-only plan, and add the evidence line "Regional or zonal is not known (botocore <version> has no AvailabilityMode). A regional NAT gateway has no data under the NatGatewayId-only query." Basis: https://docs.aws.amazon.com/vpc/latest/userguide/metrics-dimensions-nat-gateway.html and https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/cloudwatch_concepts.html ("Dimension combinations").
  - Elastic IPs: WHEN the botocore model has no `Address.ServiceManaged` member THE SYSTEM SHALL print once to stderr "botocore <version> has no Address ServiceManaged field; Elastic IP addresses managed by AWS services cannot be recognised, so Elastic IP findings get no release command. Upgrade boto3/botocore." The coroner risk for a service-managed address SHALL be "No release command is given: the address is managed by <service>." The coroner SHALL NOT say a BYOIP address is charged hourly; it SHALL say "AWS does not charge for BYOIP public IPv4 addresses (VPC pricing, Public IPv4 Address); this address is reported because it is not associated."
  - Orphan snapshots: once per region, only when a snapshot passed every other check, THE SYSTEM SHALL call DescribeLockedSnapshots with `MaxResults` 1000 and no `SnapshotIds`, following `NextToken`, and SHALL NOT report a snapshot whose `LockState` is `compliance`, `governance` or `compliance-cooloff` (https://docs.aws.amazon.com/ebs/latest/userguide/ebs-snapshot-lock.html, https://docs.aws.amazon.com/ebs/latest/userguide/snapshot-lock-concepts.html). `expired` or no state is judged as before. An error from the call fails the orphan snapshot check (`meta.detectors_failed`). The IAM list SHALL include `ec2:DescribeLockedSnapshots`.
  - Stopped instances: a Spot Instance (`InstanceLifecycle` spot) SHALL be reported with a comments-only plan ("# Spot Instance from request <SpotInstanceRequestId> (InstanceLifecycle spot)." and the five comment lines "# AWS: the request of a stopped Spot Instance is disabled (or cancelled if it expired)." / "# Cancelling a disabled request makes the Spot service terminate the stopped instance;" / "# volumes set to delete on termination are then deleted and cannot be recovered." / "# Terminating the instance instead re-opens a persistent request so that a new Spot" / "# Instance can be launched. Snapshot the volumes you need before either step." / "# No command is given."), no cancel or snapshot command, and the request ID redacted like other IDs (https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/using-spot-instances-request.html, "Terminate a Spot Instance"; https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/spot-instances-request-status-lifecycle.html, "Fulfilled").
  - Stopped instances: per region, when there is a stopped candidate, THE SYSTEM SHALL read every Auto Scaling group (DescribeAutoScalingGroups paginator) and, for each group with a `WarmPoolConfiguration`, the warm pool (DescribeWarmPool paginator), and SHALL skip an instance that is a member of either or has the tag `aws:autoscaling:groupName`. A failed read fails the check. The IAM list SHALL include `autoscaling:DescribeWarmPool`.
  - Text for a volume or snapshot that can be restored from the Recycle Bin SHALL add "While it is in the Recycle Bin it is billed at the same rate, so the savings start when the retention period ends." (https://docs.aws.amazon.com/ebs/latest/userguide/recycle-bin.html, "Pricing").
  - The Elastic IP coroner risk SHALL say "A released address goes back to the pool. AWS says you might be able to recover it, but not if it was allocated to another account or recovery would exceed your Elastic IP quota."
  - The NAT gateway coroner SHALL say "Less than 1 MiB was sent out through it to destinations in the last 14 days (BytesOutToDestination); check whether anything still routes through it." (sixteenth review; replaces "No traffic was sent through it in the last 14 days", because the detector reports anything under 1 MiB).
  - The Elastic Load Balancing plan header SHALL add "AWS refuses to delete a load balancer with deletion protection on, or a Network Load Balancer in use by another service (for example a VPC endpoint service)." (text only; no API call; https://docs.aws.amazon.com/elasticloadbalancing/latest/network/load-balancer-delete.html).
  - Sixteenth review (corrected): a stopped instance's volume also attached to another instance (`Volume.Attachments` with another `InstanceId`, any State) SHALL be snapshotted and waited on like every other volume, SHALL NOT be deleted by the plan (also with DeleteOnTermination=false) and its cost SHALL NOT be counted; the plan gets the comment "# Volume <id> is also attached to <n> other instance(s) (Multi-Attach). AWS deletes a Multi-Attach volume on termination if the last attached instance is terminated and that instance is configured to delete it; when the instances have different settings, the last attached instance's setting decides. This plan snapshots it first and has no delete-volume command for it, so terminating the instances it is attached to may delete it or leave it (still billed). AWS advises enabling or disabling delete on termination for all of the instances it is attached to, for predictable behavior. Its cost is not counted because terminating this instance may not free it." and the evidence the same fact without "# "; for a shared volume with DeleteOnTermination=false on this instance the evidence adds "Volume <id> is set to stay on termination of this instance (DeleteOnTermination=false); the plan does not delete it."; for a Spot Instance the evidence line and the plan comment per shared volume end "...configured to delete it. No command is given for this Spot Instance; snapshot this volume before cancelling the request or terminating the instance." and "this plan snapshots it" appears nowhere; when every volume is shared the plan adds the comment "# Every volume of this instance is also attached to another instance, so terminating it may not lower the bill. The snapshots this plan creates are kept and billed until you delete them."; the evidence has "Attached EBS volumes" counting all volumes, "Attached storage not shared with other instances" (instead of "Total attached storage", when at least one volume is shared) counting only the unshared ones, and "Not counted: <GiB> GiB on <m> volume(s) also attached to other instances.". When every volume is shared the cost is 0 with the evidence "Cost not counted: every volume of this instance is also attached to another instance." and the terminate command stays (https://docs.aws.amazon.com/ebs/latest/userguide/ebs-volumes-multi.html, "Considerations and limitations"; https://docs.aws.amazon.com/AWSEC2/latest/APIReference/API_CreateSnapshot.html). The pages do not say what happens when the other attachment is attaching, detaching or busy.
  - Sixteenth review, coroner: WHEN every volume of a stopped instance is shared THE SYSTEM SHALL say "Every EBS volume attached to it is also attached to another instance (Multi-Attach), so terminating it may not lower the storage bill."; WHEN a volume is shared (and the finding is not Spot) the risk text SHALL start with "For the volumes attached only to this instance: " and add "A volume also attached to another instance is snapshotted first. The plan has no delete-volume command for it; AWS deletes it on termination if the last attached instance is terminated and is set to delete it, so it may be deleted or left (still billed)."; WHEN every volume is shared (not Spot) the first two sentences of the risk ("Terminating a stopped instance destroys ... complete.") and the prefix SHALL be left out; WHEN at least one volume is shared (not Spot) the risk SHALL say "The plan snapshots every attached volume first, but you cannot restart the instance afterward." (the CreateSnapshot sentences come at the end of the risk, see the nineteenth review); WHEN at least one volume is shared the evidence label SHALL be "Attached storage not shared with other instances: <x> GiB" instead of "Total attached storage: <x> GiB"; a Spot finding with every volume shared SHALL carry the "Cost not counted: every volume of this instance is also attached to another instance." evidence; a NAT gateway plan with no datapoints SHALL have the header "# Zombie: NAT Gateway, traffic not known (Tombstone)" also for an older botocore; WHEN some but not all volumes are shared the cause SHALL say "yet the <size> of attached EBS storage that is not shared with other instances is still reserved and charged monthly."
  - Nineteenth review, plan: WHEN a stopped instance (not Spot) has a shared volume THE SYSTEM SHALL add, directly after each "# Volume <id> is also attached to ..." comment line, the comment lines "# If the snapshot step for <id> fails (for example because another plan's terminate step already made AWS delete it), this plan stops there before terminating anything." and "# Run the scan again instead of rerunning this plan: a rerun creates new snapshots of the volumes before that step." (once per shared volume; not in the evidence; none for a Spot finding). The repository SHALL NOT say whether the volume still exists when a second plan runs, because the AWS section (https://docs.aws.amazon.com/ebs/latest/userguide/ebs-volumes-multi.html, "Considerations and limitations") does not define "last attached instance". The README SHALL say: "If two reported instances share a volume, each plan snapshots it, so running both can make two snapshots of it; both are kept and billed until you delete them. If the second plan's snapshot step for that volume fails (for example because AWS already deleted the volume when the first plan terminated its instance, or because AWS limits how often one volume can be snapshotted), the plan stops there before it terminates anything. The snapshots it already made are kept and billed, and so is the first plan's snapshot of the shared volume, which may then be the only copy of its data. Run plans that share a volume one at a time, and run the scan again after the first plan."
  - Nineteenth review, coroner: the orphan snapshot risk SHALL say "Do not delete it unless you are sure it is not a copy you keep on purpose and you no longer need the data or have another backup of it." and the NAT gateway Elastic IP release comment SHALL say "Do not uncomment it if anything allowlists it."; the phrases "only if" and "the last one attached" SHALL appear nowhere in the scanner code or the README.
  - Nineteenth review, coroner order: WHEN at least one volume of a stopped instance (not Spot) is shared THE SYSTEM SHALL put the CreateSnapshot sentence ("A snapshot of a volume that another instance is using may not include data cached by applications or the operating system there (CreateSnapshot).") after the sentence "The plan has no delete-volume command for it; AWS deletes it ... (still billed).", at the end of the risk (also when every volume is shared), followed by "The CreateSnapshot page says a snapshot should be complete if you can pause the file systems on the volume, and that if you cannot pause all file writes you should unmount the volume from within the instance, take the snapshot and remount it to ensure a consistent and complete snapshot; it does not say how this applies to a volume attached to more than one instance (CreateSnapshot)." (https://docs.aws.amazon.com/AWSEC2/latest/APIReference/API_CreateSnapshot.html). Without a shared volume the risk is unchanged.
  - Nineteenth review, evidence and check_first: WHEN a shared volume has DeleteOnTermination=true on this instance (not Spot) THE SYSTEM SHALL add the evidence line "Volume <id> has DeleteOnTermination=true on this instance." (redacted like the other lines) and nothing about whether AWS will delete it; WHEN a stopped instance (not Spot) has a shared volume the check_first list SHALL add "Check the other instances each shared volume is attached to, and their delete on termination setting for it." Without a shared volume check_first is unchanged.
  - Twentieth review, coroner order: the CreateSnapshot pause/unmount sentence SHALL read "The CreateSnapshot page says that if you can pause any file systems on the volume long enough to take a snapshot, the snapshot should be complete, and that if you cannot pause all file writes to the volume you should unmount the volume from within the instance, issue the snapshot command and then remount the volume to ensure a consistent and complete snapshot; it adds that you may remount and use the volume while the snapshot status is pending, and it does not say how any of this applies to a volume attached to more than one instance (CreateSnapshot)." (same place and conditions as before; also when every volume is shared; none for Spot).
  - Twentieth review, README: the README SHALL say "If the second plan's snapshot step for that volume fails (for example because AWS already deleted the volume when the first plan terminated its instance, or because both plans snapshot it at the same time and AWS limits concurrent snapshots of one volume), the plan stops there before it terminates anything. The snapshots it already made are kept and billed, and so is the first plan's snapshot of the shared volume, which may then be the only copy of its data. Rerunning the stopped plan, or running the plan from a new scan, creates new snapshots of that instance's volumes. Run plans that share a volume one at a time, and run the scan again after the first plan." The repository SHALL NOT say that the second plan's snapshot step fails, only what the plan does if it fails.
  - Twentieth review, plan comment: after each "# Volume <id> is also attached to ..." line (not Spot) the plan SHALL have the line "# If the snapshot step for <id> fails (for example because another plan's terminate step already made AWS delete it), this plan stops there before terminating anything." (once per shared volume; not in the evidence). The twenty-first review moved the "Run the scan again instead of rerunning this plan ..." line out (see below).
  - Twentieth review, coroner risk: WHEN at least one volume of a stopped instance (not Spot) is shared THE SYSTEM SHALL say "the volume snapshots are kept." instead of "only the volume snapshots are kept." (the shared volume itself may also be left). Without a shared volume the risk is unchanged.
  - Twentieth review, check_first: the shared-volume check_first line SHALL read "Check the other instances each shared volume is attached to, and their delete on termination setting for it."
  - Twentieth review, evidence: WHEN a shared volume's block device mapping has no DeleteOnTermination value (not Spot) THE SYSTEM SHALL add the evidence line "Volume <id>: DescribeInstances returned no DeleteOnTermination value for it on this instance." (redacted like the other lines) and nothing about whether AWS deletes it.
  - Twenty-first review, plan comment: WHEN a stopped instance (not Spot) has at least one shared volume (also when every volume is shared) THE SYSTEM SHALL add once per plan, directly after the last per-volume "# If the snapshot step for <id> fails ..." line and before the all-shared comment, the three lines "# If this plan stops at a snapshot or wait step, the snapshots it already made are kept.", "# Rerunning this plan, and running the plan from a new scan, both start with a new create-snapshot step for each volume of this instance; neither reuses a snapshot from an earlier run." and "# Before you run a plan for this instance again, run the scan again to see whether each shared volume still exists." Not in the evidence; none for a Spot finding. The per-volume "Run the scan again instead of rerunning this plan" line is removed. (Twenty-second review changed the first two lines.)
  - Twenty-first review, README: the README SHALL say "or because both plans snapshot it at the same time and AWS limits concurrent snapshots of one volume" (EC2 error code SnapshotCreationPerVolumeRateExceeded concerns concurrent snapshots) and, after "which may then be the only copy of its data.", "Rerunning the stopped plan, or running the plan from a new scan, starts again with a new create-snapshot step for each volume of that instance; neither reuses a snapshot from an earlier run." (Twenty-second review changed this sentence.)
  - Twenty-second review, wait comment: WHEN a stopped-instance plan (not Spot) has a snapshot wait step THE SYSTEM SHALL write above each wait loop "# The AWS CLI waiter gives up after about 10 minutes, so it is repeated", "# up to 6 times (about 1 hour). If the script stops here, nothing", "# was terminated or deleted. Do not run the remaining steps by hand:", "# they may terminate the instance before every volume has a completed" and "# snapshot. Run the scan again and review the plan it writes." The unattached-volume plan keeps its comment ("On a rerun, reuse the snapshot ID printed above instead of creating a new snapshot ..."). Loop, echo line and commands are unchanged (snapshot_wait_block keyword `stopped_instance`).
  - Twenty-second review, README: the README SHALL say "If the unattached-volume script stops there, reuse the snapshot ID printed by step 1 on a rerun instead of creating another snapshot. If a stopped-instance script stops at a snapshot wait step, it has terminated and deleted nothing; do not run its remaining steps by hand, because they may terminate the instance before every volume has a completed snapshot: run the scan again and review the plan it writes." (Twenty-third review: snapshot wait step.)
  - Twenty-second review, plan comment: the first two shared-volume lines are as in the Twenty-first bullet above as changed (no "billed"; a rerun and a plan from a new scan start with a new create-snapshot step for each volume, none reuses an earlier snapshot); the third line is unchanged.
  - Twenty-first review, coroner order: the CreateSnapshot sentence is the one quoted in the Twentieth coroner bullet above as changed (it follows the page's description: "pause any file systems on the volume long enough to take a snapshot", "unmount the volume from within the instance, issue the snapshot command, and then remount the volume", "You may remount and use your volume while the snapshot status is pending"); the code comment says the same.
  - Twenty-first review, evidence: WHEN a shared volume's block device mapping has no DeleteOnTermination value (not Spot) THE SYSTEM SHALL add the line "Volume <id>: DescribeInstances returned no DeleteOnTermination value for it on this instance." (without "the plan treats it as true").
  - Twenty-first review, evidence: WHEN a volume attached only to this instance has no DeleteOnTermination value in its block device mapping (not Spot) THE SYSTEM SHALL add the line "Volume <id>: DescribeInstances returned no DeleteOnTermination value for it on this instance; the plan has no delete-volume step for it and counts its cost in the savings." (redacted like the other lines). The plan and the cost are unchanged; nothing is said about what AWS does with it.


  - Sixteenth review, Spot coroner: for a Spot finding the risk SHALL be "No command is given for a Spot Instance. Cancelling its request terminates the stopped instance and deletes the volumes set to delete on termination; terminating it re-opens a persistent request. Snapshot the volumes you need first." and check_first SHALL add "Check the state of the Spot Instance request."
  - Sixteenth review, Elastic IPs: WHEN the botocore model has no `Address.ServiceManaged` member THE SYSTEM SHALL print once to stderr a warning ending "so Elastic IP findings get no release command. Upgrade boto3/botocore.", keep each unassociated address with a comments-only plan (release command commented out), cost 0, the evidence "Service-managed or not is not known (botocore <version> has no ServiceManaged field)." and "Cost not counted: no command is given for this finding." The coroner cause for an IPAM or other pool address SHALL be "This address is from the pool <pool as shown>. Its cost is not counted: BYOIP and COIP addresses are not charged, and an address in an Amazon-provided contiguous IPv4 block is charged from the time the block is provisioned (VPC pricing, sections Public IPv4 Address and Amazon-provided contiguous IPv4 block), so releasing it may not lower the bill. It is reported because it is not associated."; for a service-managed address "This address is managed by <service> and is not associated. Its cost is not counted because no release command is given." The "Idle charge" evidence line is left out when the cost is 0.
  - Sixteenth review, NAT: WHEN CloudWatch returns no datapoints for the gateway THE SYSTEM SHALL write the evidence "No BytesOutToDestination datapoints were returned for the past 14 days." instead of a byte count. With no datapoints the traffic is not known (the page https://docs.aws.amazon.com/vpc/latest/userguide/metrics-dimensions-nat-gateway.html does not say whether an idle gateway publishes zeros or nothing): the finding is kept, the plan has comments only with "# No BytesOutToDestination datapoints were returned for the past 14 days, so the traffic is not known. No delete command is given.", the cost is 0, and the coroner says CloudWatch returned no datapoints so the traffic is not known (no "virtually no", no "Less than 1 MiB").
  - The README SHALL say that with termination or deletion protection on, the plan stops at the delete and the backup snapshots stay and keep costing.


---

## R10 – Finding fields

**US-10** As a user I want every finding to carry a consistent set of fields, so that the web app can render tombstones without special-casing each detector.

- WHEN a detector creates a finding THEN THE SYSTEM SHALL include exactly these fields:

  | Field | Type | Description |
  |---|---|---|
  | `detector_id` | string | Unique detector identifier (e.g. `ebs_unattached`) |
  | `resource_type` | string | AWS resource type (e.g. `AWS::EC2::Volume`) |
  | `display_id` | string | Sanitised (hashed or shortened) resource identifier |
  | `region` | string | AWS region code |
  | `size_label` | string | Human-readable size (e.g. `100 GiB`, `N/A`) |
  | `age_days` | integer | Days since resource became idle |
  | `evidence` | array of strings | List of plain-English evidence items |
  | `monthly_cost_usd` | number | Estimated monthly cost, rounded to 2 decimal places |
  | `cost_is_estimate` | boolean | Always `true` |
  | `exorcism_plan` | string | AWS CLI cleanup script (never executed by the scanner) |
  | `coroner` | object or null | Present when `--coroner` is used; see R13 |

- WHEN `--redact` is active (default) THEN `display_id` MUST NOT contain the raw AWS resource ID; it SHALL be a stable hash of that ID prefixed with the resource type short code (e.g. `vol-a1b2c3d4`).

---

## R11 – Cost estimation

**US-11** As a user I want to see an estimated monthly cost for each zombie, so that I can prioritise which ones to clean up first.

- WHEN computing cost THEN THE SYSTEM SHALL use prices from `scanner/zombiescope/prices/*.json` and never call a live pricing API.
- WHEN a price table entry for a region is absent THEN THE SYSTEM SHALL fall back to the `us-east-1` price for the same resource type.
- WHEN a cost function returns a value THEN THE SYSTEM SHALL ensure it is non-negative and rounded to 2 decimal places.
- THE SYSTEM SHALL document the price table source URL and capture date inside each `prices/*.json` file.
- WHEN displaying costs in the report THEN THE SYSTEM SHALL set `cost_is_estimate: true` on every finding.

---

## R12 – Exorcism plan

**US-12** As a user I want a reviewable AWS CLI cleanup script for each zombie, so that I can safely clean up without having to look up the right commands.

- WHEN creating an exorcism plan for a resource that holds data (EBS volume, EC2 instance with EBS, EBS snapshot) THEN THE SYSTEM SHALL prepend an AWS CLI snapshot or backup command to the plan before any delete command.
- WHEN creating an exorcism plan THEN THE SYSTEM SHALL use only AWS CLI `describe`/`list`/`get`/`create-snapshot` commands plus the minimum delete/release/terminate command for the resource type.
- THE SYSTEM SHALL NEVER include any command that calls a mutating AWS API other than the single cleanup action for the specific resource (create-snapshot before delete is the only permitted mutation reference in the plan text).
- WHEN the exorcism plan is emitted in the report THEN THE SYSTEM SHALL include a comment `# REVIEW BEFORE RUNNING` at the top of the script.
- WHEN generating the exorcism plan THEN THE SYSTEM SHALL substitute the sanitised `display_id`, not the raw ARN or resource ID.

---

## R13 – Rule-based coroner

**US-13** As a user I want a plain-English explanation of why each zombie is dead and what risk I take deleting it, so that I can make an informed decision before running the cleanup script.

- WHEN `--coroner` is passed THEN THE SYSTEM SHALL attach a `coroner` object to each finding containing:
  - `cause_of_death`: one or two sentences derived from the finding's `detector_id`, `evidence`, and `age_days`.
  - `risk`: one sentence describing data-loss or operational risk specific to the resource type.
  - `check_first`: one bullet point per check the user should perform before deleting (e.g. check recent CloudWatch alarms, verify no AMI references).
- WHEN producing coroner output THEN THE SYSTEM SHALL use only the sanitised finding fields; it MUST NOT receive or embed account IDs, ARNs, or raw resource IDs.
- WHEN `--coroner` is not passed THEN `coroner` SHALL be `null` in every finding.

---

## R14 – Report output and schema validation

**US-14** As a developer I want the scanner to validate its own output against the shared JSON schema before writing the file, so that the web app never receives a malformed report.

- WHEN writing the report THEN THE SYSTEM SHALL validate the constructed report object against `schema/report.schema.json` using `jsonschema`.
- WHEN validation fails THEN THE SYSTEM SHALL abort with a non-zero exit code and print the validation error to stderr; it MUST NOT write the invalid report file.
- WHEN validation succeeds THEN THE SYSTEM SHALL write the report to the path specified by `--out`.
- THE SYSTEM SHALL include `schema_version` in the report and in the schema; the scanner MUST refuse to write a report whose `schema_version` does not match the schema's `$id` version segment.

---

## R15 – Redaction / ID sanitisation

**US-15** As a user I want resource IDs in the report to be hashed by default, so that I can share the report without exposing account-specific identifiers.

- WHEN `--redact` is active (the default) THEN THE SYSTEM SHALL replace each raw AWS resource ID with a short hash: HMAC-SHA256 of the raw ID with a random key created once per scan (never written to the report), truncated to 12 hex characters, prefixed with the resource type short code. IDs are stable within one scan and different between scans.
- WHEN `--no-redact` is passed THEN THE SYSTEM SHALL use the raw AWS resource ID as `display_id`.
- WHEN hashing THEN THE SYSTEM SHALL use the same salt-free hash for the same input so that the same resource always maps to the same `display_id` within a report and across repeated scans.

---

## R16 – Scan metadata

**US-16** As a user I want the report to record when it was generated and which regions were scanned, so that I know how fresh the data is.

- WHEN writing the report THEN THE SYSTEM SHALL include a top-level `meta` object with:
  - `scanned_at`: ISO 8601 UTC timestamp of scan start.
  - `scanner_version`: package version string.
  - `regions_scanned`: list of region codes that completed successfully.
  - `regions_skipped`: list of objects `{"region": str, "reason": str}` for regions that failed.
  - `coroner_enabled`: boolean.
  - `redacted`: boolean.
- THE SYSTEM SHALL NEVER include the AWS account ID or any credential value in the metadata.

---

## R17 – Error handling per region

**US-17** As a user I want a failed region to be recorded in the report rather than crashing the whole scan, so that I still get results for all healthy regions.

- WHEN a check (one detector) in a region raises an exception THEN THE SYSTEM SHALL catch it, log the region and reason to stderr, record `{region, detector_id, reason}` in `meta.detectors_failed`, keep the findings of the other checks in that region, and continue.
- WHEN a region cannot be read at all (authentication failure, region opt-in required, unreachable endpoint) or every check in it failed (denied, throttled or any other error) THEN THE SYSTEM SHALL append a `regions_skipped` entry with the reason, keep no findings for that region, and continue scanning other regions. WHEN every check failed, THE SYSTEM SHALL also keep the failed checks in `meta.detectors_failed`, and the reason SHALL list every distinct cause (for example `every check denied or throttled (access denied (AccessDenied), throttled by AWS after retries (Throttling))`).
- WHEN an `EndpointResolutionError` or connection error occurs THEN THE SYSTEM SHALL record `"reason": "endpoint unreachable"` and continue.

---

## R18 – API throttle handling

**US-18** As a user I want the scanner to handle AWS API throttling gracefully, so that it does not fail when the account has many resources.

- WHEN a boto3 call raises a `ThrottlingException` or `RequestLimitExceeded` error THEN THE SYSTEM SHALL retry with exponential back-off (base 1 s, max 5 retries, cap 32 s). WHEN throttling outlasts the retries THE SYSTEM SHALL record that one check in `meta.detectors_failed`; the region is skipped only when every check in it failed.
- WHEN scanning across regions THEN THE SYSTEM SHALL limit concurrent region goroutines to no more than 5 (using `concurrent.futures.ThreadPoolExecutor(max_workers=5)`).

---

## R19 – Credential handling

**US-19** As a user I want the scanner to use my existing AWS credentials without any extra configuration, so that I do not have to copy secrets into a config file.

- WHEN initialising boto3 clients THEN THE SYSTEM SHALL rely solely on the boto3 default credential chain (environment variables, `~/.aws/credentials`, instance profile, etc.) and MUST NOT accept credentials as CLI arguments or read them from any other source.
- WHEN credentials are missing, incomplete or expired THEN THE SYSTEM SHALL exit with code 1, write no report and print to stderr that the AWS credentials are missing or expired, how to configure them (environment variables, ~/.aws/credentials, `aws login` or `aws sso login`), and that no report was written.

---

## R21 – Price table accuracy (Bulk API source)

**US-21** As a maintainer I want every price in the price tables to come from the AWS Price List Bulk API, so that hand-written estimates are never used and costs shown to users are accurate.

- THE SYSTEM SHALL provide a generator script `scanner/tools/refresh_prices.py` that fetches the regional JSON index files from the AWS Price List Bulk API (`https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/<ServiceCode>/current/<region>/index.json`) using plain HTTPS; no AWS credentials are needed.
- WHEN the generator runs THEN THE SYSTEM SHALL download data for `AmazonEC2` (EBS volume storage per GiB-month by `volumeApiName`, public IPv4 idle per hour, EBS snapshot storage per GiB-month), `AWSELB` (ALB hourly `LoadBalancerUsage` rate, NLB hourly rate, CLB hourly rate — explicitly NOT the LCU-hour rate), and `AmazonVPC` or `AmazonEC2` for NAT gateway per hour.
- WHEN filtering products from the bulk API THEN THE SYSTEM SHALL filter by explicit product attributes (`usagetype` suffix, `productFamily`, `volumeApiName`) rather than by guessing at price values.
- WHEN the generator completes THEN THE SYSTEM SHALL rewrite the existing `scanner/zombiescope/prices/*.json` files, keeping the existing JSON structure, with `source_url` pointing to the bulk API URL used and `captured_date` set to today's ISO date.
- THE SYSTEM SHALL cache downloaded bulk API files under `scanner/tools/.cache/` (which is gitignored) to avoid redundant downloads on re-runs.
- WHEN a price entry cannot be found in the bulk API for a region THEN THE SYSTEM SHALL log a warning and retain the previous value for that entry.
- THE SYSTEM SHALL include a correctness property test: for every price table file, all price values are positive (`> 0`) and every region in the table contains every expected key.

---

## R20 – Demo data

**US-20** As a judge or evaluator I want to try the full experience without an AWS account, so that I can evaluate the product quickly.

- THE SYSTEM SHALL ship a synthetic demo report at `web/public/demo/report.json` that contains at least one finding for each of the six detector types.
- WHEN generating demo data THEN all resource IDs MUST follow the pattern `<type>-demo<4-digit-number>` (e.g. `vol-demo0001`).
- WHEN generating demo data THEN the report MUST pass schema validation against `schema/report.schema.json`.
