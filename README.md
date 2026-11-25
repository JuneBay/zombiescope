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

With the default `--redact`, resource IDs in the report are hashes, so AWS rejects them: every cleanup script starts with `# REVIEW BEFORE RUNNING` followed by the line `# IDs are redacted; replace them with the real IDs before running.`, and you must also swap in the real IDs in the tag commands the viewer shows. Use `--no-redact` if you want reports with the real IDs.

### IAM permissions

The scanner makes only read-only calls. The IAM actions it needs are:

- EC2: `ec2:DescribeRegions`, `ec2:DescribeVolumes`, `ec2:DescribeAddresses`, `ec2:DescribeInstances`, `ec2:DescribeImages`, `ec2:DescribeSnapshots`, `ec2:DescribeNatGateways`
- Elastic Load Balancing v2: `elasticloadbalancing:DescribeLoadBalancers`, `elasticloadbalancing:DescribeTags`, `elasticloadbalancing:DescribeTargetGroups`, `elasticloadbalancing:DescribeTargetHealth`
- Elastic Load Balancing (Classic): `elasticloadbalancing:DescribeLoadBalancers`, `elasticloadbalancing:DescribeTags`, `elasticloadbalancing:DescribeInstanceHealth`
- CloudWatch: `cloudwatch:GetMetricData`

`scanner/tests/test_read_only.py` checks the scanner source for method calls that start with a mutating verb.

### Regions skipped and checks failed

If one check (for example NAT gateways) is denied or fails in a region, the scanner records it in `meta.detectors_failed`, keeps running the other checks and keeps their findings. The viewer then says zombies of that type may be missing for that region. A region is listed under "Regions skipped (not scanned)" only when it cannot be read at all: authentication failure, region opt-in required, an unreachable endpoint, or every check denied or throttled. A skipped region contributes no findings. If every region is skipped, the summary says nothing was scanned; the exit code is still 0.

The stopped-instance cleanup script snapshots every attached volume first. For volumes marked `DeleteOnTermination=false`, which AWS keeps after `terminate-instances`, the script waits for the instance to terminate and then deletes them.

Report `schema_version` is `1.1.0` (it added the optional `meta.detectors_failed`). The viewer also opens `1.0.0` reports.

## Web app

```
cd web
npm install
npm run dev
npm test
BASE_PATH=/zombiescope/ npm run build        # POSIX shells
$env:BASE_PATH="/zombiescope/"; npm run build  # Windows PowerShell
```

`BASE_PATH` sets the public base path of the static build (for example when hosting under a repository sub-path). On Windows PowerShell use: `$env:BASE_PATH="/zombiescope/"; npm run build`. The viewer is a static site with no backend. Serve the build output with any static web host (for example GitHub Pages). Opening `index.html` directly from the file system does not work.

The demo report at `web/public/demo/report.json` is synthetic and uses fake IDs (for example `vol-demo0001`). It contains no real account data.

## Costs

Costs shown are estimates calculated from the public AWS price list, stored in `scanner/zombiescope/prices/*.json` with the source and capture date. They are not a bill.

## Built with Kiro

This project was built with Kiro. The `.kiro/` directory contains the specs (`.kiro/specs`), steering files (`.kiro/steering`), hooks (`.kiro/hooks`) and agents (`.kiro/agents`). See `docs/kiro-usage-log.md` for how Kiro was used.

## License

MIT. See `LICENSE`.
