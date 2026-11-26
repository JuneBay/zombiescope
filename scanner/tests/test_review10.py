"""
Tenth review: copied/managed snapshots, load balancer age floor, denied
regions keep their failed checks, credential errors from DescribeRegions,
duplicate regions, target group paging, private NAT gateways, unknown stop time.

Only stubbed clients are used. No test calls AWS.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from botocore.exceptions import ClientError

from zombiescope import cli
from zombiescope.coroner.rule_based import RuleBasedCoroner
from zombiescope.detectors import load_balancer
from zombiescope.detectors.base import BaseDetector, Finding
from zombiescope.detectors.load_balancer import LoadBalancerDetector
from zombiescope.detectors.nat_gateway import NatGatewayDetector
from zombiescope.detectors.orphan_snapshot import OrphanSnapshotDetector
from zombiescope.scan import CREDENTIALS_MESSAGE, ScanResult, scan_region

from .test_review7 import _FakeElbv2, _FakeSession, _lb, _TG
from .scaling_stub import EC2_META
from .test_review8 import (  # noqa: F401  (real_age_floors is a fixture)
    _FakeEc2,
    _instance,
    _Session,
    _stopped_findings,
    real_age_floors,
)

REGION = "us-east-1"


def _days_ago(n: float) -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=n)


# ---------------------------------------------------------------------------
# Item 1: copied and managed snapshots
# ---------------------------------------------------------------------------


def _snapshot(snap_id: str, tags: list[dict[str, str]] | None = None) -> dict[str, Any]:
    return {
        "SnapshotId": snap_id,
        "VolumeId": "vol-0000000000000dead",  # arbitrary ID, as on a copy
        "VolumeSize": 20,
        "StartTime": _days_ago(200),
        "Description": "Copied for DestinationAmi ami-123 from SourceAmi ami-456",
        "Tags": tags or [],
    }


def _snapshot_findings(snaps: list[dict[str, Any]]) -> list[Finding]:
    ec2 = _FakeEc2()
    ec2.snapshots = snaps
    return OrphanSnapshotDetector().detect(_Session(ec2), REGION)  # type: ignore[arg-type]


def test_copied_snapshot_is_reported_without_claiming_the_volume_is_gone() -> None:
    findings = _snapshot_findings([_snapshot("snap-copy")])
    assert len(findings) == 1
    source = next(line for line in findings[0].evidence if line.startswith("Source volume"))
    assert "not found" in source
    assert "copy" in source
    assert "no longer exists" not in " ".join(findings[0].evidence)
    assert "no longer exists" not in findings[0].exorcism_plan
    assert "copy" in findings[0].exorcism_plan


def test_coroner_text_for_snapshots_does_not_claim_the_volume_is_gone() -> None:
    finding = _snapshot_findings([_snapshot("snap-copy")])[0]
    for age in (finding.age_days, 0):
        finding.age_days = age
        note = RuleBasedCoroner().explain(finding)
        text = note["cause_of_death"] + note["risk"] + " ".join(note["check_first"])
        assert "no longer exists" not in text
        assert "is gone" not in text
        assert "not found" in note["cause_of_death"]
        assert "copy" in text


@pytest.mark.parametrize("key", ["aws:backup:source-resource"])
def test_snapshot_managed_by_a_backup_service_is_skipped(key: str) -> None:
    assert _snapshot_findings([_snapshot("snap-managed", [{"Key": key, "Value": "x"}])]) == []


# Changed on purpose (twelfth review, item 1): a DLM snapshot with no
# aws:dlm:expirationTime tag gets the count-based evidence line.
def test_dlm_snapshot_is_reported_with_dlm_evidence() -> None:
    tags = [{"Key": "aws:dlm:lifecycle-policy-id", "Value": "policy-1"}]
    findings = _snapshot_findings([_snapshot("snap-dlm", tags)])
    assert len(findings) == 1
    assert (
        "Tagged by Data Lifecycle Manager with no aws:dlm:expirationTime tag; AWS "
        "documents that tag for age-based schedules, so this is taken to be a "
        "count-based schedule snapshot, which DLM no longer manages once the "
        "source volume is deleted; it may also be a DLM copy whose copy rule "
        "still keeps it; check the policy before deleting"  # thirteenth review, item 7
    ) in findings[0].evidence
    assert "Data Lifecycle Manager" in findings[0].exorcism_plan


def test_unrelated_aws_tag_does_not_hide_a_snapshot() -> None:
    tags = [{"Key": "aws:cloudformation:stack-name", "Value": "s"}]
    assert len(_snapshot_findings([_snapshot("snap-cfn", tags)])) == 1


# ---------------------------------------------------------------------------
# Item 2: load balancer age floor
# ---------------------------------------------------------------------------


@pytest.fixture
def real_lb_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(load_balancer, "_now_utc", lambda: datetime.now(timezone.utc))


def _alb(created: datetime | None) -> dict[str, Any]:
    lb = _lb()
    if created is not None:
        lb["CreatedTime"] = created
    return lb


def _alb_findings(created: datetime | None) -> list[Finding]:
    client = _FakeElbv2([_alb(created)])
    return LoadBalancerDetector()._detect_elbv2(_FakeSession(client), REGION)  # type: ignore[arg-type]


def test_new_alb_without_targets_is_skipped(real_lb_clock: None) -> None:
    assert _alb_findings(_days_ago(1)) == []


def test_old_alb_without_targets_is_a_finding(real_lb_clock: None) -> None:
    findings = _alb_findings(_days_ago(20))
    assert len(findings) == 1
    assert "Created: unknown" not in findings[0].evidence


def test_alb_without_created_time_is_kept_and_says_so(real_lb_clock: None) -> None:
    findings = _alb_findings(None)
    assert len(findings) == 1
    assert "Created: unknown" in findings[0].evidence


class _ClbPager:
    def __init__(self, lbs: list[dict[str, Any]]) -> None:
        self._lbs = lbs

    def paginate(self, **kwargs: Any):
        yield {"LoadBalancerDescriptions": self._lbs}


class _FakeClb:
    def __init__(self, created: datetime | None) -> None:
        lb: dict[str, Any] = {"LoadBalancerName": "classic", "Instances": []}
        if created is not None:
            lb["CreatedTime"] = created
        self._lbs = [lb]

    def get_paginator(self, name: str) -> _ClbPager:
        return _ClbPager(self._lbs)

    def describe_tags(self, **kwargs: Any) -> dict[str, Any]:
        return {"TagDescriptions": [{"Tags": []}]}

    def describe_instance_health(self, **kwargs: Any) -> dict[str, Any]:
        return {"InstanceStates": []}


def _clb_findings(created: datetime | None) -> list[Finding]:
    return LoadBalancerDetector()._detect_clb(  # type: ignore[arg-type]
        _FakeSession(_FakeClb(created)), REGION
    )


def test_new_clb_without_instances_is_skipped(real_lb_clock: None) -> None:
    assert _clb_findings(_days_ago(1)) == []


def test_old_clb_without_instances_is_a_finding(real_lb_clock: None) -> None:
    assert len(_clb_findings(_days_ago(20))) == 1


def test_clb_without_created_time_is_kept_and_says_so(real_lb_clock: None) -> None:
    findings = _clb_findings(None)
    assert len(findings) == 1
    assert "Created: unknown" in findings[0].evidence


# ---------------------------------------------------------------------------
# Item 3: a region where every check failed keeps its failed checks
# ---------------------------------------------------------------------------


class _Failing(BaseDetector):
    RESOURCE_TYPE = "AWS::Mock::Failing"

    def __init__(self, detector_id: str, code: str) -> None:
        self.DETECTOR_ID = detector_id
        self._code = code

    def detect(self, session: Any, region: str, redact: bool = True) -> list[Finding]:
        raise ClientError({"Error": {"Code": self._code, "Message": "no"}}, "Describe")

    @staticmethod
    def monthly_cost(*args: Any, **kwargs: Any) -> float:
        return 0.0

    @staticmethod
    def exorcism(*args: Any, **kwargs: Any) -> str:
        return ""


def test_all_checks_denied_skips_region_and_lists_six_failed_checks() -> None:
    detectors = [_Failing(f"d{i}", "AccessDenied") for i in range(6)]
    failed: list[dict[str, str]] = []
    findings, skipped = scan_region(None, REGION, detectors, failed=failed)  # type: ignore[arg-type]
    assert findings == []
    assert skipped is not None and "denied" in skipped["reason"]
    assert len(failed) == 6
    assert {f["detector_id"] for f in failed} == {f"d{i}" for i in range(6)}


def test_denied_then_throttled_reason_names_both(monkeypatch: pytest.MonkeyPatch) -> None:
    detectors = [
        _Failing("d0", "AccessDenied"),
        _Failing("d1", "Throttling"),
        _Failing("d2", "Throttling"),
    ]
    failed: list[dict[str, str]] = []
    _, skipped = scan_region(None, REGION, detectors, failed=failed)  # type: ignore[arg-type]
    assert skipped is not None
    reason = skipped["reason"]
    assert "denied" in reason and "throttl" in reason
    assert "AccessDenied" in reason and "Throttling" in reason
    assert reason.count("(Throttling)") == 1  # distinct reasons only
    assert len(failed) == 3


# ---------------------------------------------------------------------------
# Items 4 and 5: CLI
# ---------------------------------------------------------------------------


class _RegionsClient:
    def __init__(self, code: str) -> None:
        self._code = code

    def describe_regions(self, **kwargs: Any) -> dict[str, Any]:
        raise ClientError({"Error": {"Code": self._code, "Message": "x"}}, "DescribeRegions")


@pytest.mark.parametrize("code", ["AuthFailure", "ExpiredToken"])
def test_describe_regions_auth_failure_prints_credentials_message(
    code: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "report.json"
    monkeypatch.setattr(cli.boto3, "client", lambda *a, **k: _RegionsClient(code))
    monkeypatch.setattr("sys.argv", ["zombiescope", "scan", "--out", str(out)])
    with pytest.raises(SystemExit) as info:
        cli.main()
    assert info.value.code == 1
    assert CREDENTIALS_MESSAGE in capsys.readouterr().err
    assert not out.exists()


def test_describe_regions_other_error_is_still_a_fatal_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "report.json"
    monkeypatch.setattr(cli.boto3, "client", lambda *a, **k: _RegionsClient("InternalError"))
    monkeypatch.setattr("sys.argv", ["zombiescope", "scan", "--out", str(out)])
    with pytest.raises(SystemExit) as info:
        cli.main()
    assert info.value.code == 1
    assert CREDENTIALS_MESSAGE not in capsys.readouterr().err
    assert not out.exists()


def test_parse_regions_drops_duplicates_and_keeps_first_order() -> None:
    assert cli._parse_regions("us-east-1,us-east-1") == ["us-east-1"]
    assert cli._parse_regions("b, a ,b,c,a") == ["b", "a", "c"]


def test_duplicate_regions_are_scanned_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: list[list[str]] = []

    def fake_scan_all(regions: list[str], detectors: Any, **kwargs: Any) -> ScanResult:
        seen.append(list(regions))
        return ScanResult(
            findings=[], regions_scanned=list(regions), regions_skipped=[]
        )

    monkeypatch.setattr(cli, "scan_all", fake_scan_all)
    monkeypatch.setattr(
        "sys.argv",
        [
            "zombiescope", "scan", "--regions", "us-east-1,us-east-1",
            "--out", str(tmp_path / "report.json"),
        ],
    )
    with pytest.raises(SystemExit) as info:
        cli.main()
    assert info.value.code == 0
    assert seen == [["us-east-1"]]


# ---------------------------------------------------------------------------
# Item 6: target groups on a later page
# ---------------------------------------------------------------------------


class _TwoPageElbv2(_FakeElbv2):
    """describe_target_groups returns two pages; only TG 2 has a healthy target."""

    def get_paginator(self, name: str) -> Any:
        if name != "describe_target_groups":
            return super().get_paginator(name)

        class _Pages:
            def paginate(self, **kwargs: Any):
                yield {"TargetGroups": [{"TargetGroupArn": "arn:tg/1"}]}
                yield {"TargetGroups": [{"TargetGroupArn": "arn:tg/2"}]}

        return _Pages()

    def describe_target_health(self, **kwargs: Any) -> dict[str, Any]:
        if kwargs["TargetGroupArn"] == "arn:tg/2":
            return {
                "TargetHealthDescriptions": [
                    {"Target": {"Id": "i-1"}, "TargetHealth": {"State": "healthy"}}
                ]
            }
        return {"TargetHealthDescriptions": []}


def test_target_group_on_second_page_keeps_the_alb_alive() -> None:
    client = _TwoPageElbv2([_lb()], _TG, [])
    found = LoadBalancerDetector()._detect_elbv2(_FakeSession(client), REGION)  # type: ignore[arg-type]
    assert found == []


# ---------------------------------------------------------------------------
# Item 7: private NAT gateway has no Elastic IP step
# ---------------------------------------------------------------------------


class _Pager:
    def __init__(self, nat: dict[str, Any]) -> None:
        self._nat = nat

    def paginate(self, **kwargs: Any):
        yield {"NatGateways": [self._nat]}


class _NatEc2:
    meta = EC2_META  # the detector reads the botocore model (fourteenth review)

    def __init__(self, nat: dict[str, Any]) -> None:
        self._nat = nat

    def get_paginator(self, name: str) -> _Pager:
        return _Pager(self._nat)


class _Cw:
    def get_metric_data(self, **kwargs: Any) -> dict[str, Any]:
        return {"MetricDataResults": [{"Id": "nat_bytes", "StatusCode": "Complete", "Values": []}]}


class _NatSession:
    def __init__(self, nat: dict[str, Any]) -> None:
        self._nat = nat

    def client(self, name: str, region_name: str | None = None) -> Any:
        return _NatEc2(self._nat) if name == "ec2" else _Cw()


def _nat_plan(nat: dict[str, Any]) -> str:
    base = {
        "NatGatewayId": "nat-0abc",
        "State": "available",
        "CreateTime": datetime.now(timezone.utc),
        "Tags": [],
    }
    findings = NatGatewayDetector().detect(_NatSession({**base, **nat}), REGION)  # type: ignore[arg-type]
    assert len(findings) == 1
    return findings[0].exorcism_plan


def test_private_nat_gateway_plan_has_no_elastic_ip_step() -> None:
    plan = _nat_plan({"ConnectivityType": "private", "NatGatewayAddresses": []})
    assert "release-address" not in plan
    assert "does NOT release" not in plan
    assert "no Elastic IP" in plan
    assert "delete-nat-gateway" in plan


def test_public_nat_gateway_plan_keeps_the_elastic_ip_step() -> None:
    plan = _nat_plan(
        {
            "ConnectivityType": "public",
            "NatGatewayAddresses": [{"AllocationId": "eipalloc-0abc"}],
        }
    )
    assert "release-address" in plan
    assert "does NOT release" in plan


# ---------------------------------------------------------------------------
# Item 9: unknown stop time is said in the evidence
# ---------------------------------------------------------------------------


def test_unknown_stop_time_has_its_own_evidence_line(real_age_floors: None) -> None:
    findings = _stopped_findings([_instance("i-unknown", None)])
    assert len(findings) == 1
    assert "Stop time: unknown (age counted from launch)" in findings[0].evidence


def test_known_stop_time_has_no_unknown_line(real_age_floors: None) -> None:
    findings = _stopped_findings([_instance("i-known", 40)])
    assert len(findings) == 1
    assert not any("Stop time: unknown" in line for line in findings[0].evidence)
