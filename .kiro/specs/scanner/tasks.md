# Scanner - Implementation Tasks

Tasks are ordered so each builds on the previous. Each task is small enough to complete in one agent run. References to requirement IDs (R##) and property IDs (P##) are from `requirements.md` and `design.md`.

---

## Phase 1 - Foundations

- [x] **T01** - Create the Python package skeleton: `scanner/zombiescope/__init__.py`, `pyproject.toml` (or `setup.cfg`) declaring the `zombiescope` package and the `zombiescope` console script entry point pointing to `cli.py`. Add `boto3` and `jsonschema` to the dependencies and `pytest`, `hypothesis`, `moto[ec2,elbv2,elb,cloudwatch]` to the dev dependencies. *(R01)*

- [x] **T02** - Write `schema/report.schema.json` with the full JSON Schema (draft 2020-12) covering `schema_version`, `meta`, and `findings` as specified in `design.md` section 3. Confirm the schema is valid JSON and contains no account-identifying fields. *(R14, R16)*

- [x] **T03** - Write `scanner/zombiescope/redact.py` with `make_display_id(raw_id, prefix) -> str`. Write `tests/test_redact.py` with unit tests for determinism, output format, and the Hypothesis properties P04, P05, P06. *(R15)*

- [x] **T04** - Write `scanner/zombiescope/retry.py` with an exponential back-off decorator (parameters: base 1 s, max retries 5, cap 32 s) that retries on `ThrottlingException` and `RequestLimitExceeded`. Write a unit test that patches `time.sleep` and asserts correct retry counts and delays. *(R18)*

- [x] **T05** - Write `scanner/zombiescope/detectors/base.py` defining the `Finding` dataclass and `BaseDetector` ABC as specified in `design.md` section 4. No tests needed beyond import smoke test. *(R10)*

---

## Phase 2 - Price tables and cost helpers

- [x] **T06** - Create `scanner/zombiescope/prices/ebs.json` for EBS volume types (gp2, gp3, io1, io2, st1, sc1) and EBS snapshot storage, covering at least `us-east-1`, `us-west-2`, `eu-west-1`, `ap-southeast-1`. Include `source_url` and `captured_date`. *(R11)*

- [x] **T07** - Create `scanner/zombiescope/prices/eip.json` (EIP idle hourly rate), `elb.json` (ALB, NLB, CLB hourly rates per region), `nat.json` (NAT gateway hourly rate per region), `ec2.json` (same as ebs.json structure). Include `source_url` and `captured_date`. *(R11)*

- [x] **T08** - Write `tests/test_costs.py` with Hypothesis property tests P01-P03 and P08 for all six cost functions (functions can be stubs returning 0.0 at this stage; the tests will fail until detectors are implemented, which is expected). *(R11, P01-P03, P08)*

---

## Phase 3 - Detectors

- [x] **T09** - Write `scanner/zombiescope/detectors/ebs_unattached.py`: `detect()` calls `ec2.DescribeVolumes(Filters=[status=available])`, skips `zombiescope:ignore=true` tags, creates `Finding` with correct fields, calls the `monthly_cost` pure function, and generates `exorcism()` including a `create-snapshot` step. Write `tests/test_ebs_unattached.py` using moto; assert all Finding fields are populated and cost is non-negative. *(R04, R10, R11, R12, P01, P08, P09)*

- [x] **T10** - Write `scanner/zombiescope/detectors/elastic_ip.py`: `detect()` calls `ec2.DescribeAddresses`, filters for missing `AssociationId`, skips ignored tags, creates Finding. `exorcism()` uses `ec2 release-address`. Write `tests/test_elastic_ip.py` with moto. *(R05, R10, R11, R12, P01, P09)*

- [x] **T11** - Write `scanner/zombiescope/detectors/stopped_instance.py`: `detect()` calls `ec2.DescribeInstances(Filters=[instance-state-name=stopped])`, sums EBS GiB from `BlockDeviceMappings`, skips ignored tags, creates Finding. `exorcism()` includes per-volume snapshot commands then `terminate-instances`. Write `tests/test_stopped_instance.py` with moto. *(R06, R10, R11, R12, P01, P09)*

- [x] **T12** - Write `scanner/zombiescope/detectors/orphan_snapshot.py`: `detect()` calls `ec2.DescribeSnapshots(OwnerIds=["self"])`, checks volume existence via `ec2.DescribeVolumes`, checks AMI references via `ec2.DescribeImages` (and launch template versions and launch configurations), filters for age > 90 days, skips ignored tags. `exorcism()` uses `ec2 delete-snapshot` with no data-loss step (snapshot IS the backup). Write `tests/test_orphan_snapshot.py` with moto. *(R07, R10, R11, R12, P01, P09)*

- [x] **T13** - Write `scanner/zombiescope/detectors/load_balancer.py`: `detect()` calls `elbv2.DescribeLoadBalancers`, `elbv2.DescribeTargetGroups`, `elbv2.DescribeTargetHealth` for ALB/NLB; calls `elb.DescribeLoadBalancers` and `elb.DescribeInstanceHealth` for CLB; skips ignored tags; creates Finding per empty LB. `exorcism()` uses `elbv2 delete-load-balancer` or `elb delete-load-balancer`. Write `tests/test_load_balancer.py` with moto. *(R08, R10, R11, R12, P01, P09)*

- [x] **T14** - Write `scanner/zombiescope/detectors/nat_gateway.py`: `detect()` calls `ec2.DescribeNatGateways(Filters=[state=available])`, then `cloudwatch.GetMetricData` for `BytesOutToDestination` over the past 14 days; creates Finding when total < 1 MiB; skips ignored tags. `exorcism()` uses `ec2 delete-nat-gateway`. Write `tests/test_nat_gateway.py` with moto and mocked CloudWatch. *(R09, R10, R11, R12, P01, P09)*

---

## Phase 4 - Scan orchestration

- [x] **T15** - Write `scanner/zombiescope/scan.py`: `scan_region(session, region, detectors) -> tuple[list[Finding], dict | None]`; wraps each detector call in a try/except; a denied or throttled check (or any other error) drops only that detector and is recorded in `meta.detectors_failed`; the region is recorded in `regions_skipped` with a reason only when it cannot be read (authentication, opt-in, unreachable endpoint) or every check in it failed (denied, throttled or any other error). The retry decorator (`retry.py`) wraps every AWS call the detectors make (`aws_call`, `paginate_all`), not session creation. *(R17, R18)*

- [x] **T16** - Extend `scan.py` with `scan_all(regions, detectors, max_workers=5) -> ScanResult` using `ThreadPoolExecutor`; each worker calls `scan_region` with its own boto3 `Session`. *(R02, R18)*

- [x] **T17** - Write `scanner/zombiescope/report.py`: `ReportBuilder` class that assembles the `meta` object (R16), collects all findings, optionally applies the coroner (R13), validates against `schema/report.schema.json`, and writes the JSON file. Abort with exit code 1 if validation fails. *(R14, R16)*

---

## Phase 5 - CLI

- [x] **T18** - Write `scanner/zombiescope/cli.py`: `argparse`-based entry point accepting `--regions`, `--out`, `--coroner`, `--redact`/`--no-redact`. Calls `_discover_regions()` or uses the explicit list (R01, R02). Calls `scan_all`, then `ReportBuilder`. Catches `NoCredentialsError` and exits with code 1 and the message from R19. *(R01, R02, R19)*

- [x] **T19** - Write `tests/test_read_only.py`: statically scans all `.py` files under `scanner/zombiescope/` using `ast.parse`, finds every use of a `boto3` client (names assigned from `.client(...)`), and fails if any client method does not start with `describe_`, `list_` or `get_` (paginator/waiter factories included), or if a paginator/waiter is used for anything but `paginate`/`wait`. Self-tests cover the checker. Strings such as `create-snapshot` inside plan templates are not calls and are not checked. *(R03)*

---

## Phase 6 - Rule-based coroner

- [x] **T20** - Write `scanner/zombiescope/coroner/rule_based.py`: `RuleBasedCoroner` with `explain(finding: Finding) -> dict`. Implement templates for all six detector IDs. Write `tests/test_coroner.py` with unit tests for each detector ID and Hypothesis property P07. Confirm the coroner never reads `finding` attributes beyond the sanitised fields defined in R13. *(R13, P07)*

---

## Phase 7 - Testing and validation

- [x] **T21** - Complete `tests/test_costs.py` now that all detectors exist: run all Hypothesis properties P01-P03, P08. Ensure each cost function is imported and exercised in isolation. *(R11, P01-P03, P08)*

- [x] **T22** - Write `tests/test_report.py`: test that `ReportBuilder` raises (does not write) on schema-invalid input; test that it writes correctly on valid input; test that `meta` never contains the string `"arn:"`, `"account"`, or looks like a 12-digit AWS account ID. *(R14, R16)*

- [x] **T23** - Write an integration test `tests/test_integration.py` using moto to mock all six AWS service areas: run `scan_all` end-to-end, assert the report passes schema validation, and verify property P10 (age_days >= 0 for all findings). *(R10, P10)*

---

## Phase 8 - Demo data and schema finalisation

- [x] **T24** - Write `web/public/demo/report.json` with at least one synthetic finding per detector. All resource IDs follow `<type>-demo<4-digit-number>`. Validate the file against `schema/report.schema.json` and include that validation as a pytest test in `tests/test_demo.py`. *(R20)*

- [x] **T25** - Final schema review: confirm `schema/report.schema.json` has `additionalProperties: false` on all objects, the `$id` version matches `schema_version: "1.1.0"`, and both scanner and demo data pass validation. Bump `schema_version` if any field changed during implementation. *(R14)*

---

## Phase 9 - Price table accuracy

- [x] **T26** - Implement `scanner/tools/refresh_prices.py`: a maintenance script (not part of the installed package) that downloads the regional JSON index files from the AWS Price List Bulk API (no credentials needed) for `AmazonEC2` (EBS volume storage per GiB-month by `volumeApiName`, EBS snapshot storage, NAT gateway `NatGateway-Hours` per hour), `AWSELB` (ALB/NLB/CLB `LoadBalancerUsage` hourly rate - not the LCU rate), and `AmazonVPC` (public IPv4 idle per hour); filters by explicit product attributes (`usagetype` suffix, `productFamily`, `volumeApiName`) not by guessing at values; rewrites `scanner/zombiescope/prices/*.json` with `source_url` pointing to the bulk API URL and `captured_date` = today; caches downloads under `scanner/tools/.cache/` (gitignored). Add a pytest test `tests/test_price_tables.py` with property P11 (all prices positive, all regions have all keys) and spot-check tests for known values (ALB us-east-1 = 0.0225, CLB us-east-1 = 0.025, gp3 us-east-1 = 0.08, NAT us-east-1 = 0.045). *(R21, P11)*

---

## Phase 10 - Try it without an AWS account

- [x] **T27** - Write `scanner/tools/demo_moto_server.py`: starts a moto server on `127.0.0.1` (default port 5055) with fake keys, seeds one unattached gp3 volume, one unassociated Elastic IP and one stopped t3.large instance in each of `us-east-1` and `eu-west-1` (creation and stop times moved into the past), and runs until Ctrl+C. Add `server` to the moto extras in the dev dependencies and a README section "Try it without an AWS account". Write `tests/test_demo_moto_server.py`: runs the real CLI against the seeded server through `AWS_ENDPOINT_URL` and checks 6 findings, $57.78 and 2 regions. *(R01, R20)* (Added and implemented outside Kiro, commit 1cb43b2.)
