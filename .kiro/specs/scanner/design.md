# Scanner – Design

## 1. Architecture overview

```
zombiescope scan [options]
        │
        ▼
   cli.py  ──── parses args, sets up logging
        │
        ├─── `_discover_regions()` (R02)
        │       └── ec2.DescribeRegions
        │
        ├─── ThreadPoolExecutor (max 5 workers) (R18)
        │       └── scan_region(region)
        │               │
        │               ├── EbsUnattachedDetector   (R04)
        │               ├── ElasticIpDetector        (R05)
        │               ├── StoppedInstanceDetector  (R06)
        │               ├── OrphanSnapshotDetector   (R07)
        │               ├── LoadBalancerDetector     (R08)
        │               └── NatGatewayDetector       (R09)
        │
        ├─── RuleBasedCoroner (R13)  [optional, --coroner]
        │
        ├─── ReportBuilder (R14, R16)
        │       └── validates against schema/report.schema.json
        │
        └─── writes report.json
```

The scanner is **pure Python** (no server, no daemon). Every AWS call the detectors make, and the `describe_regions` call that discovers regions, is wrapped in a retry helper (`aws_call`, `paginate_all` in `retry.py`) that handles throttling before bubbling up; creating the boto3 `Session` is not wrapped. Any exception that escapes a detector for a given region is caught at the `scan_region` boundary. A region becomes a `regions_skipped` entry ("not scanned", and none of its findings are kept) only when the region itself cannot be read: authentication failure, region opt-in required, an unreachable endpoint (connection errors and read timeouts), or every detector in the region failed (denied, throttled or any other error). Every other error, including access denied or throttling on only some detectors, drops that one detector for that region and is recorded in `meta.detectors_failed` as `{region, detector_id, reason}`; the other detectors keep running and keep their findings, and the region stays in `regions_scanned`. The viewer says "zombies of that type may be missing" for a failed check and "not scanned" for a skipped region.

---

## 2. Module layout

```
scanner/
  zombiescope/
    cli.py               # argparse entry point; orchestrates the scan
    scan.py              # scan_region(); ThreadPoolExecutor coordination
    report.py            # ReportBuilder, schema validation, file write
    redact.py            # HMAC-SHA256 display ids (random per-scan key)
    retry.py             # exponential back-off decorator for boto3 calls
    coroner/
      rule_based.py      # RuleBasedCoroner; produces coroner object from finding
    detectors/
      base.py            # BaseDetector ABC
      ebs_unattached.py
      elastic_ip.py
      stopped_instance.py
      orphan_snapshot.py
      load_balancer.py
      nat_gateway.py
    prices/
      ebs.json
      ec2.json
      eip.json
      elb.json
      nat.json
  tests/
    test_read_only.py      # static source scan; fails on non-Describe/List/Get calls
    test_ebs_unattached.py
    test_elastic_ip.py
    test_stopped_instance.py
    test_orphan_snapshot.py
    test_load_balancer.py
    test_nat_gateway.py
    test_report.py
    test_redact.py
    test_coroner.py
    test_costs.py          # Hypothesis property tests for all cost functions
```

---

## 3. Report JSON schema

Schema lives at `schema/report.schema.json`. The scanner validates its output before writing. The web app validates its input on load. Both uses share the same file; a schema change must bump `schema_version` in both.

### Top-level structure

```jsonc
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "https://zombiescope.dev/schema/report/1.1.0",
  "type": "object",
  "required": ["schema_version", "meta", "findings"],
  "properties": {
    "schema_version": { "type": "string", "const": "1.1.0" },
    "meta": { "$ref": "#/$defs/Meta" },
    "findings": {
      "type": "array",
      "items": { "$ref": "#/$defs/Finding" }
    }
  }
}
```

### Meta object

```jsonc
{
  "type": "object",
  "required": [
    "scanned_at", "scanner_version",
    "regions_scanned", "regions_skipped",
    "coroner_enabled", "redacted"
  ],
  "properties": {
    "scanned_at":       { "type": "string", "format": "date-time" },
    "scanner_version":  { "type": "string" },
    "regions_scanned":  { "type": "array", "items": { "type": "string" } },
    "regions_skipped":  {
      "type": "array",
      "items": {
        "type": "object",
        "required": ["region", "reason"],
        "properties": {
          "region": { "type": "string" },
          "reason": { "type": "string" }
        }
      }
    },
    "coroner_enabled": { "type": "boolean" },
    "redacted":        { "type": "boolean" },
    "detectors_failed": {
      "description": "Optional (added in 1.1.0). Checks that failed in a scanned region.",
      "type": "array",
      "items": {
        "type": "object",
        "required": ["region", "detector_id", "reason"],
        "properties": {
          "region": { "type": "string" },
          "detector_id": { "type": "string" },
          "reason": { "type": "string" }
        }
      }
    }
  },
  "additionalProperties": false
}
```

`schema_version` is "1.1.0": 1.1.0 added the optional `meta.detectors_failed`. The scanner writes only 1.1.0; the viewer also accepts 1.0.0 reports (they validate as 1.1.0 because the new field is optional). `meta.scanned_at` is the time `scan_all` started.

### Finding object

```jsonc
{
  "type": "object",
  "required": [
    "detector_id", "resource_type", "display_id", "region",
    "size_label", "age_days", "evidence",
    "monthly_cost_usd", "cost_is_estimate",
    "exorcism_plan", "coroner"
  ],
  "properties": {
    "detector_id":       { "type": "string" },
    "resource_type":     { "type": "string" },
    "display_id":        { "type": "string" },
    "region":            { "type": "string" },
    "size_label":        { "type": "string" },
    "age_days":          { "type": "integer", "minimum": 0 },
    "evidence":          { "type": "array", "items": { "type": "string" }, "minItems": 1 },
    "monthly_cost_usd":  { "type": "number", "minimum": 0 },
    "cost_is_estimate":  { "type": "boolean", "const": true },
    "exorcism_plan":     { "type": "string" },
    "coroner": {
      "oneOf": [
        { "type": "null" },
        { "$ref": "#/$defs/Coroner" }
      ]
    }
  },
  "additionalProperties": false
}
```

### Coroner object

```jsonc
{
  "type": "object",
  "required": ["cause_of_death", "risk", "check_first"],
  "properties": {
    "cause_of_death": { "type": "string" },
    "risk":           { "type": "string" },
    "check_first":    { "type": "array", "items": { "type": "string" }, "minItems": 1 }
  },
  "additionalProperties": false
}
```

---

## 4. Detector interface

Every detector inherits from `BaseDetector` in `detectors/base.py`:

```python
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

@dataclass
class Finding:
    detector_id: str
    resource_type: str
    display_id: str
    region: str
    size_label: str
    age_days: int
    evidence: list[str]
    monthly_cost_usd: float
    cost_is_estimate: bool = True
    exorcism_plan: str = ""
    coroner: dict[str, Any] | None = None

class BaseDetector(ABC):
    DETECTOR_ID: str           # e.g. "ebs_unattached"
    RESOURCE_TYPE: str         # e.g. "AWS::EC2::Volume"

    @abstractmethod
    def detect(self, session: boto3.Session, region: str) -> list[Finding]:
        """
        Run the detector against one region.
        Must use only Describe/List/Get API operations.
        Must skip resources tagged zombiescope:ignore=true.
        """

    @staticmethod
    @abstractmethod
    def monthly_cost(*args: Any, **kwargs: Any) -> float:
        """
        Pure function. No side effects. Used in property tests.
        Returns non-negative USD cost rounded to 2 dp.
        """

    @staticmethod
    @abstractmethod
    def exorcism(display_id: str, region: str, **kwargs: Any) -> str:
        """
        Returns the AWS CLI cleanup script string.
        Never executed by the scanner.
        """
```

Detectors register themselves in `cli.py` (`DETECTORS`) as a list; `scan_region` calls each in sequence and merges results.

---

## 5. Price model

### File format (`prices/<service>.json`)

```jsonc
{
  "source_url": "https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonEC2/current/us-east-1/index.json",
  "captured_date": "2026-11-18",
  "unit": "USD per GiB-month",
  "regions": {
    "us-east-1": { "gp2": 0.1, "gp3": 0.08, "io1": 0.125, "io2": 0.125, "st1": 0.045, "sc1": 0.015, "snapshot": 0.05 },
    "eu-west-1": { "gp2": 0.11, "gp3": 0.088, "io1": 0.138, "io2": 0.138, "st1": 0.05, "sc1": 0.0168, "snapshot": 0.05 }
    // …
  },
  "fallback_region": "us-east-1"
}
```

### Cost function contract

All cost functions must satisfy:

1. **Non-negative**: `monthly_cost(x, r) >= 0` for all valid inputs.
2. **Monotonic in size**: `size_a > size_b => monthly_cost(size_a, r) >= monthly_cost(size_b, r)`.
3. **Region multiplier applied exactly once**: the per-region rate is looked up once; the fallback is `us-east-1`.
4. **Deterministic**: same inputs always return the same output.

### Cost functions by detector

| Detector | Input | Formula |
|---|---|---|
| `ebs_unattached` | `size_gib`, `volume_type`, `region` | `price[region][volume_type] * size_gib` |
| `elastic_ip` | `region` | `idle_per_hour[region] * 730` (EIP idle rate × hours/month) |
| `stopped_instance` | `sizes_gib`, `volume_types`, `region` | sum of `ebs_cost(gib, type, region)` per volume |
| `orphan_snapshot` | `size_gib`, `region` | `price[region]["snapshot"] * size_gib` |
| `load_balancer` | `lb_type`, `region` | `hourly_rate[lb_type] * 730` |
| `nat_gateway` | `region` | `hourly_rate[region] * 730` |

---

## 6. Redaction

`redact.py` defines `make_display_id`:

```python
def make_display_id(raw_id: str, prefix: str) -> str:
    """
    Returns e.g. "vol-a1b2c3d4e5f6".
    HMAC-SHA256(key, raw_id).hexdigest()[:12] prefixed by `prefix` and a hyphen.
    The key is random per scan and never written to the report, so IDs are
    stable within one scan and different between scans.
    """
```

When `--no-redact` is active, `display_id` is set to the raw AWS resource ID unchanged.

---

## 7. Exorcism plan templates

Each detector's `exorcism()` static method returns a multi-line string. Example for `ebs_unattached`:

```bash
# REVIEW BEFORE RUNNING
set -euo pipefail
# Zombie: Unattached EBS Volume (Tombstone)
# Estimated monthly savings: $<cost>

# Step 1 - create a final snapshot before deleting (data safety)
SNAPSHOT_ID=$(aws ec2 create-snapshot \
  --volume-id <display_id> \
  --description "ZombieScope pre-delete backup" \
  --tag-specifications 'ResourceType=snapshot,Tags=[{Key=zombiescope:backup,Value=true}]' \
  --region <region> \
  --no-cli-pager \
  --query SnapshotId --output text)
echo "Snapshot ID: $SNAPSHOT_ID"

# Step 2 - wait until the snapshot is complete
# The AWS CLI waiter gives up after about 10 minutes, so it is repeated
# up to 6 times (about 1 hour). If the script stops here, nothing
# was deleted. On a rerun, reuse the snapshot ID printed above instead of
# creating a new snapshot: wait for that snapshot to be completed, then run
# the delete steps by hand.
SNAPSHOT_ID_DONE=0
for attempt in 1 2 3 4 5 6; do
  if aws ec2 wait snapshot-completed \
    --snapshot-ids "$SNAPSHOT_ID" \
    --region <region> \
    --no-cli-pager; then
    SNAPSHOT_ID_DONE=1
    break
  fi
done
if [ "${SNAPSHOT_ID_DONE}" -ne 1 ]; then
  echo "Snapshot $SNAPSHOT_ID is not complete. Nothing was deleted." >&2
  exit 1
fi

# Step 3 - delete the volume
aws ec2 delete-volume \
  --volume-id <display_id> \
  --region <region> \
  --no-cli-pager
```

Resources without data risk (EIP, NAT gateway) omit the snapshot step and document why.

---

## 8. Rule-based coroner

`coroner/rule_based.py` contains a `RuleBasedCoroner` class with a `explain(finding: Finding) -> dict` method. It uses a lookup table keyed on `detector_id` to populate:

- `cause_of_death`: template strings with `{age_days}`, `{size_label}` slots.
- `risk`: risk text per type.
- `check_first`: list of check strings per type.

The coroner receives only the `Finding` dataclass. It never receives raw ARNs, account IDs, or boto3 session objects.

---

## 9. Error handling

| Error category | Detection | Action |
|---|---|---|
| No credentials | `botocore.exceptions.NoCredentialsError` | Exit code 1, message to stderr |
| Access denied on one check | `ClientError` with code `AccessDenied`/`UnauthorizedOperation` in one detector | Append `{region, detector_id, reason}` to `meta.detectors_failed`; keep the other detectors' findings |
| Region cannot be read | `AuthFailure`, opt-in required, or every detector in it failed (denied, throttled or any other error) | Append to `regions_skipped`; continue |
| Endpoint unreachable | `EndpointResolutionError`, `ConnectTimeoutError` | Append to `regions_skipped`; continue |
| Throttling | `ClientError` with code `ThrottlingException`/`RequestLimitExceeded` | Retry up to 5× with exponential back-off (1 s, 2 s, 4 s, 8 s, 16 s) |
| Detector exception | Any unhandled exception inside `detect()` | Log warning; skip that detector for that region; do not crash |
| Schema validation failure | `jsonschema.ValidationError` | Exit code 1; do not write file |

---

## 10. Concurrency model

```
ThreadPoolExecutor(max_workers=5)
    submit(scan_region, region) for each region
    as_completed: collect (region, findings | skipped)
```

`scan_all` creates one boto3 `Session` per region (in the calling thread) and passes it to `scan_region`, so no Session is shared between workers. Detectors within a region run sequentially (not concurrently) to stay well within throttle limits.

---

## 11. Correctness properties (Hypothesis)

| Property ID | Property | Strategy |
|---|---|---|
| P01 | `monthly_cost(size, region) >= 0` for all detectors | `st.floats(min_value=0, max_value=65536)`, `st.sampled_from(REGIONS)` |
| P02 | Cost is monotonically non-decreasing in `size_gib`: `size_a >= size_b => cost(size_a) >= cost(size_b)` | `st.floats(min_value=0)` × 2, ordered |
| P03 | EBS rate is applied once: `monthly_cost(100, "gp3", "us-east-1")` is within 0.01 of `round(rate * 100, 2)` | One example, rate read from `prices/ebs.json` |
| P04 | `make_display_id` is deterministic: same input returns the same output under one key | `st.text()` |
| P05 | `make_display_id` output length is constant (prefix length + 1 + 12 chars) | `st.text()`, `st.text(min_size=1, max_size=10)` |
| P06 | `make_display_id` output never contains the raw resource ID when raw ID is 13 to 32 hex characters | `st.text(alphabet="0123456789abcdef", min_size=13, max_size=32)` |
| P07 | `RuleBasedCoroner.explain` returns a dict with keys `cause_of_death`, `risk`, `check_first` for every `detector_id` | `st.sampled_from(ALL_DETECTOR_IDS)` with synthetic Finding |
| P08 | `monthly_cost` for EBS: `cost(0, type, region) == 0.0` | Fixed zero size, all volume types, all regions |
| P09 | Exorcism plan always starts with `# REVIEW BEFORE RUNNING` | One moto test per detector |
| P10 | Report `age_days` is non-negative for any Finding produced by any detector against moto mocks | Integration: moto-mocked resources created at various timestamps |
| P11 | Every price table file: all price values are `> 0` and every region contains every expected key | Load each `prices/*.json`; iterate regions and keys |

---

## 12. Price table generator (`tools/refresh_prices.py`)

The generator lives at `scanner/tools/refresh_prices.py` and is **not** part of the installed package. It is a maintenance script run by developers when prices need to be refreshed.

### How it works

```
refresh_prices.py
    |
    +-- for each (ServiceCode, region):
    |       fetch https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/
    |                   <ServiceCode>/current/<region>/index.json
    |       cache to scanner/tools/.cache/<ServiceCode>/<region>.json
    |
    +-- parse products[] and terms[].OnDemand[]:
    |       filter by productFamily, usagetype suffix, volumeApiName
    |       extract USD price per unit from PriceDimensions[].pricePerUnit.USD
    |
    +-- overwrite scanner/zombiescope/prices/*.json
            keeping structure: source_url, captured_date, unit, fallback_region, regions{}
```

### Service codes and filters

| Output file | ServiceCode | Filter | Key extracted |
|---|---|---|---|
| `ebs.json` / `ec2.json` | `AmazonEC2` | `productFamily=Storage`, `volumeApiName` in (gp2, gp3, io1, io2, st1, sc1) | GiB-month price per type |
| `ebs.json` / `ec2.json` | `AmazonEC2` | `productFamily=Storage Snapshot`, `usagetype` ends with `EBS:SnapshotUsage` | snapshot GiB-month price |
| `eip.json` | `AmazonVPC` | `usagetype` ends with `PublicIPv4:IdleAddress` | idle hour price |
| `elb.json` | `AWSELB` | `productFamily=Load Balancer-Application`, `usagetype` ends with `LoadBalancerUsage`, `locationType=AWS Region` | ALB hour price |
| `elb.json` | `AWSELB` | `productFamily=Load Balancer-Network`, `usagetype` ends with `LoadBalancerUsage`, `locationType=AWS Region` | NLB hour price |
| `elb.json` | `AWSELB` | `productFamily=Load Balancer`, `usagetype` ends with `LoadBalancerUsage`, `locationType=AWS Region` | CLB hour price |
| `nat.json` | `AmazonEC2` | `productFamily=NAT Gateway`, `locationType=AWS Region`, `usagetype` ends with `NatGateway-Hours` (`RegionalNatGateway-Hours` only when the region has no zonal one) | NAT gateway hour price |

### Caching

Downloaded JSON files are cached at `scanner/tools/.cache/<ServiceCode>/<region>.json`. A cached file is used if it already exists; pass `--refresh` to force re-download. The `.cache/` directory is gitignored.

### Output invariants (P11)

After the generator runs, every `prices/*.json` must satisfy:
- All price values are `> 0`.
- Every region key contains all expected sub-keys for that file.
