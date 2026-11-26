"""
Tests for the demo report (web/public/demo/report.json).

Verifies that the demo report is valid, contains all six detector types,
and represents realistic data.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import jsonschema

from zombiescope.report import _validate_against_schema
from zombiescope.detectors.ebs_unattached import EbsUnattachedDetector
from zombiescope.detectors.elastic_ip import ElasticIpDetector
from zombiescope.detectors.load_balancer import LoadBalancerDetector
from zombiescope.detectors.nat_gateway import NatGatewayDetector
from zombiescope.detectors.orphan_snapshot import OrphanSnapshotDetector
from zombiescope.detectors.stopped_instance import StoppedInstanceDetector


DEMO_REPORT_PATH = Path(__file__).parent.parent.parent / "web" / "public" / "demo" / "report.json"


@pytest.fixture
def demo_report() -> dict:
    """Load the demo report."""
    if not DEMO_REPORT_PATH.exists():
        pytest.skip(f"Demo report not found at {DEMO_REPORT_PATH}")
    
    return json.loads(DEMO_REPORT_PATH.read_text())


class TestDemoReport:
    """Tests for the demo report."""

    def test_exorcism_plan_savings_match_monthly_cost(self, demo_report):
        """Every exorcism plan states the same dollar amount as monthly_cost_usd."""
        assert len(demo_report["findings"]) == 19
        for f in demo_report["findings"]:
            expected = f"Estimated monthly savings: ${f['monthly_cost_usd']:.2f}"
            assert expected in f["exorcism_plan"], (
                f"{f['display_id']}: plan does not contain '{expected}'"
            )

    def test_demo_meta_not_redacted(self, demo_report):
        """Demo IDs are fake, not hashes, so meta.redacted is false."""
        assert demo_report["meta"]["redacted"] is False

    def test_demo_report_exists(self):
        """Demo report file exists."""
        assert DEMO_REPORT_PATH.exists(), f"Demo report not found at {DEMO_REPORT_PATH}"

    def test_demo_report_is_valid_json(self):
        """Demo report is valid JSON."""
        try:
            demo_report = json.loads(DEMO_REPORT_PATH.read_text())
            assert isinstance(demo_report, dict)
        except json.JSONDecodeError as e:
            pytest.fail(f"Demo report is not valid JSON: {e}")

    def test_demo_report_passes_schema_validation(self, demo_report):
        """Demo report passes schema validation."""
        try:
            _validate_against_schema(demo_report)
        except jsonschema.ValidationError as e:
            pytest.fail(f"Demo report fails schema validation: {e}")

    def test_demo_report_has_required_fields(self, demo_report):
        """Demo report has all required top-level fields."""
        assert "schema_version" in demo_report
        assert "meta" in demo_report
        assert "findings" in demo_report

    def test_demo_report_schema_version(self, demo_report):
        """Demo report schema_version is correct."""
        assert demo_report["schema_version"] == "1.1.0"

    def test_demo_report_meta_fields(self, demo_report):
        """Demo report meta has all required fields."""
        meta = demo_report["meta"]
        assert "scanned_at" in meta
        assert "scanner_version" in meta
        assert "regions_scanned" in meta
        assert "regions_skipped" in meta
        assert "coroner_enabled" in meta
        assert "redacted" in meta

    def test_demo_report_has_findings(self, demo_report):
        """Demo report contains at least one finding."""
        assert len(demo_report["findings"]) > 0

    def test_demo_report_has_all_detector_types(self, demo_report):
        """Demo report contains at least one finding from each detector type."""
        detector_ids = set(f["detector_id"] for f in demo_report["findings"])
        expected_detectors = {
            "ebs_unattached",
            "elastic_ip",
            "stopped_instance",
            "orphan_snapshot",
            "load_balancer",
            "nat_gateway",
        }
        missing = expected_detectors - detector_ids
        assert not missing, f"Missing detector types in demo report: {missing}"

    def test_demo_report_all_ids_are_demo_ids(self, demo_report):
        """All resource IDs follow the demo pattern (type-demo####)."""
        demo_patterns = {
            "ebs_unattached": "vol-demo",
            "elastic_ip": "eip-demo",
            "stopped_instance": "i-demo",
            "orphan_snapshot": "snap-demo",
            "load_balancer": ("alb-demo", "nlb-demo", "clb-demo"),
            "nat_gateway": "nat-demo",
        }
        
        for finding in demo_report["findings"]:
            detector_id = finding["detector_id"]
            display_id = finding["display_id"]
            
            pattern = demo_patterns[detector_id]
            patterns = pattern if isinstance(pattern, tuple) else (pattern,)
            
            matches = any(display_id.startswith(p) for p in patterns)
            assert matches, (
                f"Finding {display_id} (detector: {detector_id}) "
                f"does not match expected demo pattern"
            )

    def test_demo_report_regions_include_required(self, demo_report):
        """Demo report includes ap-northeast-2 and eu-west-1."""
        regions = demo_report["meta"]["regions_scanned"]
        assert "ap-northeast-2" in regions, "Demo report should include ap-northeast-2"
        assert "eu-west-1" in regions, "Demo report should include eu-west-1"

    def test_demo_report_has_multiple_regions(self, demo_report):
        """Demo report spans at least 5 regions."""
        regions = demo_report["meta"]["regions_scanned"]
        assert len(regions) >= 5, f"Expected at least 5 regions, got {len(regions)}"

    def test_demo_report_costs_are_positive(self, demo_report):
        """All findings have positive or zero monthly cost."""
        for finding in demo_report["findings"]:
            assert finding["monthly_cost_usd"] >= 0, (
                f"Finding {finding['display_id']} has negative cost: "
                f"{finding['monthly_cost_usd']}"
            )

    def test_demo_report_costs_vary(self, demo_report):
        """Demo report has findings with varied costs (under $1 to ~$50+)."""
        costs = [f["monthly_cost_usd"] for f in demo_report["findings"]]
        min_cost = min(costs)
        max_cost = max(costs)
        
        # Should have findings under $1 and over $10
        assert min_cost < 1.0, f"Min cost {min_cost} is too high; should have cheap findings"
        assert max_cost > 10.0, f"Max cost {max_cost} is too low; should have expensive findings"

    def test_demo_report_age_days_valid(self, demo_report):
        """All findings have valid age_days (non-negative)."""
        for finding in demo_report["findings"]:
            assert finding["age_days"] >= 0, (
                f"Finding {finding['display_id']} has negative age_days: "
                f"{finding['age_days']}"
            )

    def test_demo_report_age_days_varied(self, demo_report):
        """Demo report has findings with varied ages."""
        ages = [f["age_days"] for f in demo_report["findings"]]
        min_age = min(ages)
        max_age = max(ages)
        
        # Should span a reasonable range
        assert min_age >= 0
        assert max_age > 30, "Max age should be > 30 days for realism"

    def test_demo_report_coroner_enabled(self, demo_report):
        """Demo report has coroner enabled."""
        assert demo_report["meta"]["coroner_enabled"] is True

    def test_demo_report_coroner_present_in_findings(self, demo_report):
        """All findings have coroner object when coroner is enabled."""
        for finding in demo_report["findings"]:
            assert finding["coroner"] is not None, (
                f"Finding {finding['display_id']} missing coroner object"
            )
            assert "cause_of_death" in finding["coroner"]
            assert "risk" in finding["coroner"]
            assert "check_first" in finding["coroner"]

    def test_demo_report_evidence_present(self, demo_report):
        """All findings have at least one evidence item."""
        for finding in demo_report["findings"]:
            assert len(finding["evidence"]) > 0, (
                f"Finding {finding['display_id']} has no evidence"
            )

    def test_demo_report_no_account_ids_in_meta(self, demo_report):
        """Meta does not contain account IDs or ARNs."""
        meta_str = json.dumps(demo_report["meta"])
        assert "arn:" not in meta_str.lower(), "Meta should not contain ARNs"
        assert "account" not in meta_str.lower(), "Meta should not contain 'account'"

    def test_demo_report_total_cost(self, demo_report):
        """Demo report total cost is in a reasonable range."""
        total = sum(f["monthly_cost_usd"] for f in demo_report["findings"])
        # Expect around $100-$400 for a realistic demo
        assert 50 < total < 500, (
            f"Total cost ${total:.2f} seems outside expected range ($50-$500)"
        )

    def test_demo_report_exorcism_plans_not_empty(self, demo_report):
        """All demo findings have non-empty exorcism_plan."""
        for finding in demo_report["findings"]:
            assert finding["exorcism_plan"], (
                f"Finding {finding['display_id']} ({finding['detector_id']}) "
                f"has empty exorcism_plan"
            )

    def test_demo_report_exorcism_plans_have_review_warning(self, demo_report):
        """All exorcism plans start with the review warning."""
        for finding in demo_report["findings"]:
            plan = finding["exorcism_plan"]
            assert plan.startswith("# REVIEW BEFORE RUNNING"), (
                f"Finding {finding['display_id']} exorcism plan does not start "
                f"with '# REVIEW BEFORE RUNNING'"
            )

    def test_demo_report_data_bearing_resources_have_snapshot_step(self, demo_report):
        """Exorcism plans for EBS and stopped instances include an actual
        ``aws ec2 create-snapshot`` command (not just the word "snapshot"),
        one per volume, placed before the destructive command."""
        data_bearing_detectors = {"ebs_unattached", "stopped_instance"}
        
        for finding in demo_report["findings"]:
            if finding["detector_id"] in data_bearing_detectors:
                plan = finding["exorcism_plan"]
                assert "aws ec2 create-snapshot" in plan, (
                    f"Finding {finding['display_id']} ({finding['detector_id']}) "
                    f"is data-bearing but exorcism plan has no create-snapshot command"
                )
                destructive = (
                    "aws ec2 delete-volume"
                    if finding["detector_id"] == "ebs_unattached"
                    else "aws ec2 terminate-instances"
                )
                assert destructive in plan
                assert plan.index("aws ec2 create-snapshot") < plan.index(destructive)

                if finding["detector_id"] == "stopped_instance":
                    vols = _stopped_instance_volumes(finding)
                    assert vols, f"{finding['display_id']}: no volume evidence"
                    assert plan.count("aws ec2 create-snapshot") == len(vols)
                    for vid, _, _ in vols:
                        assert re.match(r"^vol-demo\d{4}$", vid)
                        assert f"--volume-id {vid}" in plan

    def test_demo_classic_lb_uses_classic_elb_command(self, demo_report):
        """The classic load balancer uses ``aws elb``, by name, and the classic resource type."""
        clbs = [f for f in demo_report["findings"] if f["display_id"].startswith("clb-demo")]
        assert clbs, "demo report has no classic load balancer"
        for f in clbs:
            plan = f["exorcism_plan"]
            assert "aws elb delete-load-balancer" in plan
            assert f"--load-balancer-name {f['display_id']}" in plan
            assert "aws elbv2" not in plan
            assert "--load-balancer-arn" not in plan
            assert f["resource_type"] == "AWS::ElasticLoadBalancing::LoadBalancer"

    def test_demo_costs_match_detector_cost_functions(self, demo_report):
        """Each demo monthly_cost_usd equals the detector's monthly_cost for the
        finding's stated size, type and region (no hard-coded numbers)."""
        for f in demo_report["findings"]:
            det, region = f["detector_id"], f["region"]
            if det == "ebs_unattached":
                size = _size_gib(f["size_label"])
                vtype = _evidence_value(f, "Volume type: ")
                expected = EbsUnattachedDetector.monthly_cost(size, vtype, region)
            elif det == "elastic_ip":
                expected = ElasticIpDetector.monthly_cost(region)
            elif det == "stopped_instance":
                vols = _stopped_instance_volumes(f)
                assert sum(sz for _, sz, _ in vols) == _size_gib(f["size_label"])
                expected = StoppedInstanceDetector.monthly_cost(
                    [float(sz) for _, sz, _ in vols], [vt for _, _, vt in vols], region
                )
            elif det == "orphan_snapshot":
                expected = OrphanSnapshotDetector.monthly_cost(_size_gib(f["size_label"]), region)
            elif det == "load_balancer":
                lb_type = f["display_id"].split("-", 1)[0]
                assert lb_type in ("alb", "nlb", "clb")
                expected = LoadBalancerDetector.monthly_cost(lb_type, region)
            elif det == "nat_gateway":
                expected = NatGatewayDetector.monthly_cost(region)
            else:
                pytest.fail(f"unknown detector {det}")
            assert f["monthly_cost_usd"] == expected, (
                f"{f['display_id']}: demo cost {f['monthly_cost_usd']} != "
                f"detector cost {expected}"
            )


def _size_gib(label: str) -> int:
    m = re.fullmatch(r"(\d+) GiB", label)
    assert m, f"unexpected size label {label!r}"
    return int(m.group(1))


def _evidence_value(finding: dict, prefix: str) -> str:
    for item in finding["evidence"]:
        if item.startswith(prefix):
            return item[len(prefix):].strip()
    raise AssertionError(f"{finding['display_id']}: no evidence starting with {prefix!r}")


def _stopped_instance_volumes(finding: dict) -> list[tuple[str, int, str]]:
    """Return (volume id, GiB, type) for a demo stopped instance.

    The scanner writes no per-volume evidence lines, so the volumes come from
    the demo generator's synthetic inventory (the single source of truth).
    """
    import importlib.util

    tools = Path(__file__).parent.parent / "tools" / "make_demo_report.py"
    spec = importlib.util.spec_from_file_location("make_demo_report_for_tests", tools)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for iid, _region, _age, volumes in mod.STOPPED_INSTANCES:
        if iid == finding["display_id"]:
            return [(vid, sz, vt) for vid, sz, vt, _dot in volumes]
    return []



# ---------------------------------------------------------------------------
# Fifth review: demo ages match what the real detectors can produce, and the
# cleanup plans wait for each snapshot before the destructive command.
# ---------------------------------------------------------------------------

def test_demo_types_without_a_real_age_have_age_zero_and_no_day_wording(demo_report):
    """elastic_ip, load_balancer and nat_gateway detectors always report age_days 0."""
    checked = set()
    for f in demo_report["findings"]:
        if f["detector_id"] in {"elastic_ip", "load_balancer", "nat_gateway"}:
            checked.add(f["detector_id"])
            assert f["age_days"] == 0, f["display_id"]
            text = f["coroner"]["cause_of_death"]
            # Changed on purpose (fourteenth review, item 13): the NAT gateway
            # text names the fixed 14-day traffic window, not an idle age.
            text = text.replace("in the last 14 days", "")
            assert "days" not in text.lower(), f"{f['display_id']}: {text}"
    assert checked == {"elastic_ip", "load_balancer", "nat_gateway"}


def test_demo_plans_wait_for_snapshots_before_destructive_command(demo_report):
    """Each create-snapshot captures its id, is followed by a wait on that id, and
    the waits come before delete-volume / terminate-instances."""
    data_bearing = [
        f for f in demo_report["findings"]
        if f["detector_id"] in {"ebs_unattached", "stopped_instance"}
    ]
    assert len(data_bearing) == 7
    for f in demo_report["findings"]:
        lines = f["exorcism_plan"].splitlines()
        assert lines[0] == "# REVIEW BEFORE RUNNING"
        assert "set -euo pipefail" in lines, f["display_id"]
        assert f["exorcism_plan"].index("set -euo pipefail") < f["exorcism_plan"].index("aws ")
    for f in data_bearing:
        plan = f["exorcism_plan"]
        destructive = (
            "aws ec2 delete-volume"
            if f["detector_id"] == "ebs_unattached"
            else "aws ec2 terminate-instances"
        )
        n = plan.count("aws ec2 create-snapshot")
        assert n >= 1
        assert plan.count("--query SnapshotId --output text") == n
        assert plan.count("aws ec2 wait snapshot-completed") == n
        variables = re.findall(r"^(\w+)=\$\(aws ec2 create-snapshot", plan, flags=re.MULTILINE)
        assert len(variables) == n
        for var in variables:
            snap_at = plan.index(f"{var}=$(aws ec2 create-snapshot")
            wait_at = plan.index(f'--snapshot-ids "${var}"')
            wait_cmd_at = plan.rindex("aws ec2 wait snapshot-completed", 0, wait_at)
            assert snap_at < wait_cmd_at < wait_at < plan.index(destructive), f["display_id"]
