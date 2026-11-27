# ZombieScope

ZombieScope is a read-only AWS idle-resource scanner plus a static "graveyard" viewer.
The scanner (Python CLI) looks for resources that appear unused and writes a JSON report.
The web app (React + Vite) reads that report in the browser and shows each finding as a tombstone.

The scanner detects these resource types: unattached EBS volumes, Elastic IPs, stopped EC2 instances, orphan snapshots, load balancers (ALB/NLB and Classic), and NAT gateways.

## Scanner

Requires Python 3.12 or newer.

```
pip install ./scanner
zombiescope scan --regions all --out report.json
```

For development (tests, mypy): `pip install -e "scanner[dev]"`.

`zombiescope scan` options:

| Option | Meaning |
| --- | --- |
| `--regions` | Comma-separated region names, or `all` (default: `all`). |
| `--out` | Output file path (default: `report.json`). |
| `--coroner` | Attach rule-based coroner notes to each finding. |
| `--redact` / `--no-redact` | Hash resource IDs in the report (default: redact on) / use raw IDs. |

Credentials come from the default boto3 credential chain (environment variables, `~/.aws/credentials`, and so on).

With the default `--redact`, resource IDs in the report are hashes, so AWS rejects them: every cleanup script starts with `# REVIEW BEFORE RUNNING` followed by the line `# IDs are redacted; replace them with the real IDs before running.`, and you must also swap in the real IDs in the tag commands the viewer shows. Use `--no-redact` if you want reports with the real IDs. The hashes are HMAC-SHA256 values with a random key made for each scan and never saved, so the same ID matches inside one report but cannot be reversed, and differs between reports. With redaction on, an Elastic IP finding shows only its allocation ID, not the public IP.

`--no-redact` prints a warning to stderr, and the viewer shows a notice for such reports.

Warning: a report written with `--no-redact` holds raw resource IDs and full ARNs, which include your AWS account number. Do not share or publish such a report. Only the default redacted report is free of account IDs and ARNs.

### Try it without an AWS account

`scanner/tools/demo_moto_server.py` runs a simulated AWS account on your computer with [moto](https://github.com/getmoto/moto) (a local server at `http://127.0.0.1:5055`). It adds one unattached volume, one unassociated Elastic IP and one stopped instance in each of `us-east-1` and `eu-west-1`. This is the scan shown in the demo video.

1. Install the scanner with the dev extras (they include the moto server), from the repository root:

   ```
   pip install -e "scanner[dev]"
   ```

2. In the same terminal (same Python environment), start the simulated account and leave it running:

   ```
   python scanner/tools/demo_moto_server.py
   ```

3. In a second terminal, activate the same Python environment you installed into in step 1 (so that `zombiescope` is found), set fake keys and the local endpoint, then scan. PowerShell:

   ```
   $env:AWS_ACCESS_KEY_ID = "testing"; $env:AWS_SECRET_ACCESS_KEY = "testing"; $env:AWS_DEFAULT_REGION = "us-east-1"; $env:AWS_ENDPOINT_URL = "http://127.0.0.1:5055"
   zombiescope scan --regions us-east-1,eu-west-1 --out report.json
   ```

   bash:

   ```
   export AWS_ACCESS_KEY_ID=testing AWS_SECRET_ACCESS_KEY=testing AWS_DEFAULT_REGION=us-east-1 AWS_ENDPOINT_URL=http://127.0.0.1:5055
   zombiescope scan --regions us-east-1,eu-west-1 --out report.json
   ```

   The summary ends with `Zombies found: 6`, `Estimated monthly total: $57.78` and `Regions scanned: 2`. Open `report.json` in the web app to see the six tombstones.

`AWS_ENDPOINT_URL` sends every AWS call of that terminal to the local server. Before scanning a real account, close that terminal or clear the four variables. PowerShell:

```
Remove-Item Env:AWS_ENDPOINT_URL, Env:AWS_ACCESS_KEY_ID, Env:AWS_SECRET_ACCESS_KEY, Env:AWS_DEFAULT_REGION
```

bash:

```
unset AWS_ENDPOINT_URL AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_DEFAULT_REGION
```

Press Ctrl+C in the first terminal to stop the simulated account.

### What is checked

Resources tagged `zombiescope:ignore=true` are skipped by every check.

- Unattached EBS volumes (state `available`) created at least 14 days ago.
- Elastic IPs that are not associated with anything. An unassociated Elastic IP is reported regardless of age, because DescribeAddresses gives no allocation time. An address from a BYOIP pool (`PublicIpv4Pool` starting with `ipv4pool-ec2-`) is still reported but costed at $0, because AWS does not charge for BYOIP addresses ([VPC pricing](https://aws.amazon.com/vpc/pricing/)); the evidence calls it "a public IPv4 pool you own, not the Amazon pool", which is our reading of that prefix, not an AWS statement. An address from an IPAM pool (`ipam-pool-`) or from any other pool except `amazon` is also still reported and costed at $0: an IPAM pool can hold an Amazon-provided contiguous block ($0.008 per hour) or BYOIP addresses and the scan cannot tell which, and the price of any other pool is unknown, so those costs are not counted. An address with `ServiceManaged` set (values `alb`, `nlb`, `rnat`, `rds`) is still reported, but its plan has comments only and no release command, so its cost is not counted: no AWS page we read says how such an address is released, so the plan says to manage it in that service. The evidence line is "Managed by service: <value> (DescribeAddresses ServiceManaged)". With a botocore that has no `Address.ServiceManaged` member (the 1.34.0 model has none) the field is dropped when the response is parsed, so a service-managed address cannot be told apart. The scanner prints "botocore <version> has no Address ServiceManaged field; Elastic IP addresses managed by AWS services cannot be recognised, so Elastic IP findings get no release command. Upgrade boto3/botocore." on stderr, still reports each unassociated address, gives it a plan with comments only (the release command is commented out) and does not count its cost; the evidence says "Service-managed or not is not known (botocore <version> has no ServiceManaged field)." With redaction on, the pool ID is shown as `pool-<hash>` for every pool kind.
- Stopped EC2 instances that still have EBS volumes. Instances stopped less than 14 days ago (when the stop time is known), instances in an Auto Scaling group (tag `aws:autoscaling:groupName`) and instances managed by an AWS service (`Operator.Managed`, see [Amazon EC2 managed instances](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/amazon-ec2-managed-instances.html)) are skipped. Available volumes with `Operator.Managed` are skipped too. Hidden cases: with an older botocore that has no `Operator` field, managed resources are not recognised and the scanner prints "botocore <version> has no Operator field; resources managed by AWS services cannot be recognised. Upgrade boto3/botocore." on stderr; managed launch templates are read only when the installed botocore has the `IncludeManagedResources` parameter; the page does not say whether a user can delete a managed volume or snapshot, so no plan is written for that. The scanner checks the tag `aws:autoscaling:groupName`, the instances of every Auto Scaling group (DescribeAutoScalingGroups) and the warm pool instances (DescribeWarmPool); the tag is only put on instances when tag propagation is on ([Tag Auto Scaling groups and instances](https://docs.aws.amazon.com/autoscaling/ec2/userguide/ec2-auto-scaling-tagging.html)), and the page does not say it is there otherwise or mention warm pools. A stopped Spot Instance (`InstanceLifecycle` spot) is still reported, but its plan has comments only (no terminate, cancel or snapshot command) and its cost is not counted. AWS says the request of a stopped Spot Instance is `disabled` (or `cancelled` if it expired) ([State changes for a Spot request](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/spot-instances-request-status-lifecycle.html)); cancelling a disabled request makes the Spot service terminate the stopped instance, and volumes set to delete on termination are then deleted and cannot be recovered; terminating the instance instead re-opens a persistent request so that a new Spot Instance can be launched ([Manage your Spot Instances](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/using-spot-instances-request.html)). A volume that is also attached to another instance (EBS Multi-Attach, up to 16 instances for io1/io2) is snapshotted like the other volumes, but the plan has no delete-volume command for it and its cost is not counted. The plan comment and the evidence say: AWS deletes a Multi-Attach volume on termination if the last attached instance is terminated and that instance is configured to delete it; when the instances have different settings, the last attached instance's setting decides; the plan snapshots it first and has no delete-volume command for it, so terminating the instances it is attached to may delete it or leave it (still billed); AWS advises enabling or disabling delete on termination for all of the instances it is attached to, for predictable behavior; its cost is not counted because terminating this instance may not free it ([Attach an EBS volume to multiple EC2 instances using Multi-Attach](https://docs.aws.amazon.com/ebs/latest/userguide/ebs-volumes-multi.html), "Considerations and limitations", which does not define "last attached instance"; the scanner does not say which instance that is); CreateSnapshot can snapshot an attached volume that is in use ([CreateSnapshot](https://docs.aws.amazon.com/AWSEC2/latest/APIReference/API_CreateSnapshot.html)). The pages do not say what happens when the other attachment is attaching, detaching or busy, so any other attachment counts as shared. If every volume of the instance is shared, the cost is 0 and the evidence says "Cost not counted: every volume of this instance is also attached to another instance."; the terminate command stays.
- Orphan snapshots: owned by you, older than 90 days, source volume ID not found, not used by an AMI (disabled AMIs count), a launch template version or a launch configuration (every version of every launch template is read, because an Auto Scaling group can pin any version). Snapshots shared with other accounts are not detected as shared (the scanner makes no DescribeSnapshotAttribute call), so check the sharing before deleting. A snapshot made by a copy operation (for example a cross-region or cross-account disaster-recovery copy) has an arbitrary volume ID, so "not found" does not prove the volume is gone: check the snapshot is not a copy you keep on purpose before deleting it. Snapshots with a tag key starting with `aws:backup:` (AWS Backup) are skipped, and so are snapshots made by the cleanup plans (tag `zombiescope:backup`, description "ZombieScope pre-delete backup"). Snapshots with a tag key starting with `aws:dlm:` (Data Lifecycle Manager) are judged in this order (see the [EBS user guide](https://docs.aws.amazon.com/ebs/latest/userguide/snapshot-ami-policy.html) and the [DLM tags page](https://docs.aws.amazon.com/ebs/latest/userguide/dlm-elements.html)). (1) With an `aws:dlm:archived` tag the snapshot is reported with a warning that the policy's archive retention rule may still delete it; the scan does not read DLM policies. (2) With no `aws:dlm:expirationTime` tag the snapshot is reported; AWS documents that tag for age-based schedules, so the snapshot is taken to be from a count-based schedule, which DLM no longer manages once the source volume is deleted. (3) With an expiration time in the past the snapshot is reported with the evidence "aws:dlm:expirationTime <value> has passed and DLM has not deleted it". AWS lists several causes, among them: the last snapshot of a deleted volume (an age-based schedule keeps it), a policy in the error state (snapshots set to expire are retained indefinitely), or an archive-enabled schedule (the tag is then the archive time). The scan does not read DLM policies; check the policy before deleting. (4) With an expiration time in the future it is not reported. The AWS pages do not give the tag's format, so only ISO 8601 date-times with `Z` or an offset, with or without fractional seconds, are parsed; any other value is not parseable and the snapshot is not reported. The evidence and plan say which case applies. Cases that can hide a snapshot or mislead: a future or unreadable `aws:dlm:expirationTime` is not reported. The AWS pages do not say whether `aws:dlm:` tags are put on cross-Region or cross-account copies. The scan does not read DLM policies, so a copy that a copy rule still keeps can be reported; check the policy before deleting. Snapshots tagged `CreatedBy` = `EC2 Fast Launch` (pre-provisioned snapshots made by EC2 Fast Launch, see [Manage costs for EC2 Fast Launch underlying resources](https://docs.aws.amazon.com/AWSEC2/latest/WindowsGuide/win-fast-launch-manage-costs.html); the AWS page does not say whether you may delete them) are skipped. Locked snapshots (EBS snapshot lock: compliance, governance or cooling-off) are not reported: AWS does not let them be deleted while locked ([EBS snapshot lock](https://docs.aws.amazon.com/ebs/latest/userguide/ebs-snapshot-lock.html)). They still cost the standard snapshot storage rate. The lock state `expired` counts as not locked. The scanner reads the lock state once per region with DescribeLockedSnapshots, only when a snapshot would otherwise be reported; if that call fails, the orphan snapshot check is recorded in `meta.detectors_failed`. A snapshot referenced only by an unused launch template version or launch configuration is not reported, because the scan cannot tell whether those are still used. A snapshot in the `archive` storage tier is priced at the standard snapshot rate, and its evidence and plan warn that archived snapshots have a 90-day minimum archive period (early deletion is charged pro rata).
- Load balancers with no target in use: ALB and NLB (elbv2) and Classic. An ALB or NLB is reported only when it has no registered target, or every registered target is `draining` or `unused`. Targets that are `unhealthy` or `initial` count as in use, because a load balancer whose targets are all unhealthy fails open and still routes to them. A Lambda target whose health check is disabled counts as in use. An ALB whose registered targets are all idle (or that has none) is not reported if a listener or rule redirects or returns a fixed response, whatever its number of target groups. An ALB or NLB with a target group that belongs to an Auto Scaling group (`TargetGroupARNs` or `TrafficSources`) or an ECS service (the service's `loadBalancers` or any of its task sets' `loadBalancers`, including `advancedConfiguration.alternateTargetGroupArn`) is not reported (it may be scaled to zero, not abandoned), and a Classic load balancer named by an Auto Scaling group (`LoadBalancerNames` or `TrafficSources`) or an ECS service (`loadBalancerName`) is not reported. These lookups run once per region, and only when a load balancer would otherwise be reported; if one fails (for example access denied), the whole load balancer check is recorded in `meta.detectors_failed` and no load balancer is reported for that region. Load balancers still `provisioning` are skipped, and so are load balancers created less than 14 days ago (their targets may not be registered yet); if the creation time is missing the load balancer is kept and its evidence says "Created: unknown". Gateway load balancers are not checked, because the price table has no rate for them. Not checked: Spot Fleet LoadBalancersConfig, target groups managed from Kubernetes, or any other owner that can scale to zero. AWS refuses to delete a load balancer with deletion protection on, or a Network Load Balancer in use by another service (for example a VPC endpoint service) ([Delete a Network Load Balancer](https://docs.aws.amazon.com/elasticloadbalancing/latest/network/load-balancer-delete.html), [Delete an Application Load Balancer](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/load-balancer-delete.html)); the scanner does not check either. Classic load balancers are reported only when they have no registered instance at all (like ALB and NLB, one with only `OutOfService` instances is not reported).
- NAT gateways in state `available` with under 1 MiB sent in the last 14 days. The test uses only the CloudWatch metric `BytesOutToDestination` in the `AWS/NATGateway` namespace (bytes sent out through the NAT gateway to the destination), not traffic received. Regional NAT gateways (AvailabilityMode regional) are not checked: their traffic metrics are per Availability Zone (the NatGatewayId dimension is used together with AvailabilityZone, [VPC user guide](https://docs.aws.amazon.com/vpc/latest/userguide/metrics-dimensions-nat-gateway.html); CloudWatch returns statistics only for the dimension combinations that were published, [CloudWatch concepts](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/cloudwatch_concepts.html)). Hidden case: with an older botocore that has no `NatGateway.AvailabilityMode` member (the 1.34.0 model has none), regional and zonal NAT gateways cannot be told apart. The scanner then prints "botocore <version> has no NatGateway AvailabilityMode field; regional NAT gateways cannot be told apart from zonal ones, so NAT gateway findings get no delete command. Upgrade boto3/botocore." on stderr, still reports the NAT gateway, gives it a plan with comments only, and does not count its cost. NAT gateways created less than 14 days ago are skipped. When CloudWatch returns no `BytesOutToDestination` datapoints for a gateway, the traffic is not known ([VPC user guide](https://docs.aws.amazon.com/vpc/latest/userguide/metrics-dimensions-nat-gateway.html) does not say whether an idle gateway publishes zeros or nothing): the gateway is still reported, its plan has comments only (the delete commands are commented out) and its cost is not counted. Deleting a NAT gateway leaves route table entries that point at it without a target (the cleanup script warns about this). Deleting a NAT gateway does not release its Elastic IP; the cleanup script has a commented step for that (a private NAT gateway has no Elastic IP, so its script has no such step).

### How costs are estimated

Each cost is a monthly estimate from the price tables in `scanner/zombiescope/prices/*.json`, not a bill:

- EBS volumes and stopped-instance volumes: storage rate per GiB-month for the volume type. Provisioned IOPS (io1/io2) and gp3 IOPS above 3000 or throughput above 125 MiB/s are not priced, so those volumes cost more than shown. Their findings carry an evidence line saying so.
- Snapshots: the full source volume size times the snapshot rate. AWS bills only the blocks stored, so the real cost can be lower. Each snapshot finding says so.
- Elastic IPs, NAT gateways and load balancers: hourly rate times 730 hours. NAT data processing and load balancer LCU/NLCU charges are not included.
- A finding whose plan has no runnable command (no line that starts with `aws `) has its cost set to $0.00, and its evidence says "Cost not counted: no command is given for this finding." This applies to service-managed Elastic IPs, Elastic IPs found with an older botocore, stopped Spot Instances and NAT gateways found with an older botocore. The scan applies this rule to every finding.

### IAM permissions

The scanner makes only read-only calls. The IAM actions it needs are:

- EC2: `ec2:DescribeRegions`, `ec2:DescribeVolumes`, `ec2:DescribeAddresses`, `ec2:DescribeInstances`, `ec2:DescribeImages`, `ec2:DescribeSnapshots`, `ec2:DescribeLockedSnapshots`, `ec2:DescribeNatGateways`, `ec2:DescribeLaunchTemplates`, `ec2:DescribeLaunchTemplateVersions`
- Elastic Load Balancing v2: `elasticloadbalancing:DescribeLoadBalancers`, `elasticloadbalancing:DescribeTags`, `elasticloadbalancing:DescribeTargetGroups`, `elasticloadbalancing:DescribeTargetHealth`, `elasticloadbalancing:DescribeListeners`, `elasticloadbalancing:DescribeRules`
- Auto Scaling: `autoscaling:DescribeAutoScalingGroups`, `autoscaling:DescribeWarmPool`, `autoscaling:DescribeLaunchConfigurations`
- ECS: `ecs:ListClusters`, `ecs:ListServices`, `ecs:DescribeServices`
- Elastic Load Balancing (Classic): `elasticloadbalancing:DescribeLoadBalancers`, `elasticloadbalancing:DescribeTags`, `elasticloadbalancing:DescribeInstanceHealth`
- CloudWatch: `cloudwatch:GetMetricData`

`scanner/tests/test_read_only.py` checks the scanner source for method calls that start with a mutating verb.

### Regions skipped and checks failed

If one check (for example NAT gateways) is denied or fails in a region, the scanner records it in `meta.detectors_failed`, keeps running the other checks and keeps their findings. The viewer then says zombies of that type may be missing for that region. A region is listed under "Regions skipped (not scanned)" only when it cannot be read at all: authentication failure, region opt-in required, an unreachable endpoint, or every check failed (denied, throttled or any other error; the failed checks stay listed in `meta.detectors_failed`). A skipped region contributes no findings. If no region could be scanned, the summary says nothing was scanned, the report is still written so you can read why, and the exit code is 1.

Missing, incomplete or expired AWS credentials (including an expired `aws login` or SSO login) are different: they stop the whole scan. The same happens when every region fails with an authentication error code (`ExpiredToken`, `ExpiredTokenException`, `RequestExpired`, `InvalidClientTokenId`, `AuthFailure`, `UnrecognizedClientException`). The scanner prints that the credentials are missing or expired, writes no report, and exits with code 1.

Every cleanup script that takes a snapshot tags it `zombiescope:backup=true` (the orphan snapshot check skips it) and prints its ID. The AWS CLI waiter gives up after about 10 minutes, so the script repeats it up to 6 times (about 1 hour) and stops without deleting anything if the snapshot is still not complete. If the unattached-volume script stops there, reuse the snapshot ID printed by step 1 on a rerun instead of creating another snapshot. If a stopped-instance script stops at a snapshot wait step, it has terminated and deleted nothing; do not run its remaining steps by hand, because they may terminate the instance before every volume has a completed snapshot: run the scan again and review the plan it writes.

The stopped-instance cleanup script snapshots every attached volume first. For volumes marked `DeleteOnTermination=false`, which AWS keeps after `terminate-instances`, the script waits for the instance to terminate and then deletes them. A volume also attached to another instance (Multi-Attach) is snapshotted but never deleted by the script, also when it is marked DeleteOnTermination=false; whether AWS deletes it or leaves it (still billed) when the instances are terminated depends on the setting of the last attached instance; AWS advises the same delete on termination setting on all of the instances it is attached to. Run the scan again after the other instances are gone. If two reported instances share a volume, each plan snapshots it, so running both can make two snapshots of it; both are kept and billed. If the second plan's snapshot step for that volume fails (for example because AWS already deleted the volume when the first plan terminated its instance, or because both plans snapshot it at the same time and AWS limits concurrent snapshots of one volume), the plan stops there before it terminates anything. The snapshots it already made are kept and billed, and so is the first plan's snapshot of the shared volume, which may then be the only copy of its data. Rerunning the stopped plan, or running the plan from a new scan, starts again with a new create-snapshot step for each volume of that instance; neither reuses a snapshot from an earlier run. Run plans that share a volume one at a time, and run the scan again after the first plan.

If termination or deletion protection is on, the plan stops at the delete; the backup snapshots it made stay and keep costing.

Report `schema_version` is `1.1.0` (it added the optional `meta.detectors_failed`). The viewer also opens `1.0.0` reports.

## Web app

```
cd web
npm install
npm run dev    # dev server; stop it with Ctrl+C or use a second terminal
npm test
BASE_PATH=/zombiescope/ npm run build        # macOS and Linux shells
$env:BASE_PATH="/zombiescope/"; npm run build  # Windows PowerShell
```

`BASE_PATH` sets the public base path of the static build (for example when hosting under a repository sub-path). The viewer is a static site with no backend. Serve the build output with any static web host (for example GitHub Pages). Opening `index.html` directly from the file system does not work.

The demo report at `web/public/demo/report.json` is synthetic and uses fake IDs (for example `vol-demo0001`). It contains no real account data.

## Costs

Costs shown are estimates calculated from the public AWS price list, stored in `scanner/zombiescope/prices/*.json` with a sample source URL (the us-east-1 offer file; other regions come from the same path per region) and the capture date. They are not a bill.

## Built with Kiro

This project was built with Kiro. The `.kiro/` directory contains the specs (`.kiro/specs`), steering files (`.kiro/steering`), hooks (`.kiro/hooks`) and agents (`.kiro/agents`). See `docs/kiro-usage-log.md` for how Kiro was used.

## License

MIT. See `LICENSE`.
