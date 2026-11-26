"""
Tests for the fifth review: cleanup plans wait for the backup, detector
failures are reported, --regions parsing, the stopped-instance volume lookup
and the coroner age wording.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import boto3
import pytest
from botocore.exceptions import ClientError, ReadTimeoutError
from moto import mock_aws

from zombiescope.cli import _parse_regions, main
from zombiescope.coroner.rule_based import RuleBasedCoroner
from zombiescope.detectors.base import BaseDetector, Finding
from zombiescope.detectors.ebs_unattached import EbsUnattachedDetector
from zombiescope.detectors.elastic_ip import ElasticIpDetector
from zombiescope.detectors.load_balancer import LoadBalancerDetector
from zombiescope.detectors.nat_gateway import NatGatewayDetector
from zombiescope.detectors.orphan_snapshot import OrphanSnapshotDetector
from zombiescope.detectors.stopped_instance import StoppedInstanceDetector
from zombiescope.redact import REDACTION_NOTICE, with_redaction_notice
from zombiescope.report import ReportBuilder, _validate_against_schema
from zombiescope.scan import scan_all, scan_region

REGION = "us-east-1"
SET_LINE = "set -euo pipefail"


# ---------------------------------------------------------------------------
# Item 1: plans wait for the snapshot before the destructive command
# ---------------------------------------------------------------------------

def assert_snapshot_wait_order(plan: str, destructive: str, expected_snapshots: int) -> None:
    """Every create-snapshot captures its id, is followed by a wait on that id,
    and the wait comes before the destructive command."""
    lines = plan.splitlines()
    assert lines[0] == "# REVIEW BEFORE RUNNING"
    assert SET_LINE in lines
    assert plan.index(SET_LINE) < plan.index("aws ")

    captures = re.findall(
        r"^(\w+)=\$\(aws ec2 create-snapshot\b(?:[^)]*?)--query SnapshotId --output text\)",
        plan,
        flags=re.MULTILINE | re.DOTALL,
    )
    assert len(captures) == expected_snapshots == plan.count("aws ec2 create-snapshot")
    assert len(set(captures)) == len(captures)

    destructive_at = plan.index(destructive)
    for var in captures:
        snap_at = plan.index(f"{var}=$(aws ec2 create-snapshot")
        wait_match = re.search(
            rf'aws ec2 wait snapshot-completed\b[^\n]*(?:\n[^\n]*)*?--snapshot-ids "\${var}"',
            plan[snap_at:],
        )
        assert wait_match, f"no wait for ${var}"
        wait_at = snap_at + wait_match.start()
        assert snap_at < wait_at < destructive_at


@pytest.mark.parametrize("redact", [True, False])
def test_ebs_plan_waits_for_snapshot(redact: bool) -> None:
    plan = with_redaction_notice(
        EbsUnattachedDetector.exorcism("vol-abc12345", REGION, cost=1.0), redact
    )
    assert_snapshot_wait_order(plan, "aws ec2 delete-volume", 1)
    lines = plan.splitlines()
    if redact:
        assert lines[1] == REDACTION_NOTICE


@pytest.mark.parametrize("redact", [True, False])
@pytest.mark.parametrize("volumes", [["vol-1"], ["vol-1", "vol-2", "vol-3"]])
def test_stopped_instance_plan_waits_for_each_snapshot(redact: bool, volumes: list[str]) -> None:
    plan = with_redaction_notice(
        StoppedInstanceDetector.exorcism(
            "i-abc", REGION, cost=1.0, volume_ids=volumes, redact=False
        ),
        redact,
    )
    assert_snapshot_wait_order(plan, "aws ec2 terminate-instances", len(volumes))
    if redact:
        assert plan.splitlines()[1] == REDACTION_NOTICE


def test_every_plan_starts_with_strict_shell_mode() -> None:
    plans = [
        EbsUnattachedDetector.exorcism("vol-1", REGION),
        ElasticIpDetector.exorcism("eipalloc-1", REGION),
        StoppedInstanceDetector.exorcism("i-1", REGION, volume_ids=["vol-1"], redact=False),
        OrphanSnapshotDetector.exorcism("snap-1", REGION),
        LoadBalancerDetector.exorcism("arn:x", REGION),
        NatGatewayDetector.exorcism("nat-1", REGION),
    ]
    for plan in plans:
        lines = plan.splitlines()
        assert lines[0] == "# REVIEW BEFORE RUNNING"
        assert SET_LINE in lines
        assert plan.index(SET_LINE) < plan.index("aws ")
        # With redaction on the notice is still line 2.
        assert with_redaction_notice(plan, True).splitlines()[1] == REDACTION_NOTICE


# ---------------------------------------------------------------------------
# Item 3: detectors_failed, ReadTimeoutError, --regions parsing
# ---------------------------------------------------------------------------

class _Raises(BaseDetector):
    DETECTOR_ID = "raises"
    RESOURCE_TYPE = "AWS::Mock::Raises"

    def __init__(self, exc: Exception) -> None:
        self.exc = exc

    def detect(self, session, region):
        raise self.exc

    @staticmethod
    def monthly_cost(*args, **kwargs):
        return 0.0

    @staticmethod
    def exorcism(display_id, region, **kwargs):
        return "# no-op"


class _Quiet(BaseDetector):
    """Detector that works and finds nothing."""

    DETECTOR_ID = "quiet"
    RESOURCE_TYPE = "AWS::Mock::Quiet"

    def detect(self, session, region):
        return []

    @staticmethod
    def monthly_cost(*args, **kwargs):
        return 0.0

    @staticmethod
    def exorcism(display_id, region, **kwargs):
        return "# no-op"


class _Ok(BaseDetector):
    DETECTOR_ID = "ok"
    RESOURCE_TYPE = "AWS::Mock::Ok"

    def detect(self, session, region):
        return [
            Finding(
                detector_id="ok", resource_type="AWS::Mock::Ok", display_id="ok-1",
                region=region, size_label="N/A", age_days=0, evidence=["e"],
                monthly_cost_usd=1.0,
            )
        ]

    @staticmethod
    def monthly_cost(*args, **kwargs):
        return 1.0

    @staticmethod
    def exorcism(display_id, region, **kwargs):
        return "# no-op"


def _ce(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "secret 123456789012"}}, "Describe")


@pytest.mark.parametrize(
    "exc, reason",
    [
        (_ce("InternalFailure"), "ClientError InternalFailure"),
        (_ce("InternalError"), "ClientError InternalError"),
        (ValueError("secret 123456789012"), "ValueError"),
    ],
)
def test_other_detector_errors_are_listed_in_detectors_failed(exc: Exception, reason: str) -> None:
    failed: list[dict[str, str]] = []
    findings, skipped = scan_region(
        MagicMock(), "eu-west-1", [_Raises(exc), _Ok()], failed=failed
    )
    assert skipped is None
    assert len(findings) == 1  # the other detector still ran
    assert failed == [{"region": "eu-west-1", "detector_id": "raises", "reason": reason}]
    assert "123456789012" not in json.dumps(failed)  # message text is not copied


def test_read_timeout_skips_region() -> None:
    exc = ReadTimeoutError(endpoint_url="https://ec2.eu-west-1.amazonaws.com")
    failed: list[dict[str, str]] = []
    findings, skipped = scan_region(MagicMock(), "eu-west-1", [_Raises(exc), _Ok()], failed=failed)
    assert skipped is not None
    assert skipped["region"] == "eu-west-1"
    assert "endpoint unreachable" in skipped["reason"]
    assert "ReadTimeoutError" in skipped["reason"]
    assert findings == []
    assert failed == []


def test_scan_all_collects_detectors_failed_from_every_region() -> None:
    with mock_aws():
        result = scan_all(
            ["us-east-1", "eu-west-1"], [_Raises(_ce("InternalFailure")), _Ok()], max_workers=2
        )
    assert sorted(result.regions_scanned) == ["eu-west-1", "us-east-1"]
    assert len(result.findings) == 2
    assert [d["region"] for d in result.detectors_failed] == ["eu-west-1", "us-east-1"]
    assert {d["detector_id"] for d in result.detectors_failed} == {"raises"}


def test_report_meta_carries_detectors_failed_and_validates() -> None:
    failed = [{"region": "us-east-1", "detector_id": "nat_gateway", "reason": "ClientError InternalError"}]
    builder = ReportBuilder(
        findings=[], regions_scanned=["us-east-1"], regions_skipped=[], detectors_failed=failed
    )
    report = builder.build()
    assert report["meta"]["detectors_failed"] == failed
    _validate_against_schema(report)
    builder.validate()


def test_report_without_failures_omits_field_and_validates() -> None:
    report = ReportBuilder(findings=[], regions_scanned=[], regions_skipped=[]).build()
    assert "detectors_failed" not in report["meta"]
    _validate_against_schema(report)


def test_schema_rejects_malformed_detectors_failed() -> None:
    import jsonschema

    report = ReportBuilder(findings=[], regions_scanned=[], regions_skipped=[]).build()
    report["meta"]["detectors_failed"] = [{"region": "us-east-1"}]
    with pytest.raises(jsonschema.ValidationError):
        _validate_against_schema(report)


@pytest.mark.parametrize(
    "value, expected",
    [
        ("us-east-1,", ["us-east-1"]),
        (" us-east-1 , eu-west-1 ", ["us-east-1", "eu-west-1"]),
        (",,us-east-1,,", ["us-east-1"]),
        ("", []),
        (" , ", []),
    ],
)
def test_parse_regions(value: str, expected: list[str]) -> None:
    assert _parse_regions(value) == expected


@mock_aws
def test_cli_trailing_comma_scans_only_named_region(monkeypatch, tmp_path) -> None:
    boto3.client("ec2", region_name="us-east-1").create_volume(
        Size=10, AvailabilityZone="us-east-1a"
    )
    out = tmp_path / "report.json"
    monkeypatch.setattr(
        "sys.argv", ["zombiescope", "scan", "--regions", "us-east-1, ,", "--out", str(out)]
    )
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 0
    report = json.loads(out.read_text())
    assert report["meta"]["regions_scanned"] == ["us-east-1"]
    assert report["meta"]["regions_skipped"] == []


def test_cli_only_empty_region_names_exits_1(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(
        "sys.argv", ["zombiescope", "scan", "--regions", " , ", "--out", str(tmp_path / "r.json")]
    )
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 1


# ---------------------------------------------------------------------------
# Item 4: DescribeVolumes failure in the stopped-instance detector propagates
# ---------------------------------------------------------------------------

def _stopped_instance_session(
    describe_volumes, *, state_reason: str, launched_days_ago: int = 40
) -> MagicMock:
    ec2 = MagicMock()
    page = {
        "Reservations": [
            {
                "Instances": [
                    {
                        "InstanceId": "i-0abc",
                        "StateTransitionReason": state_reason,
                        "LaunchTime": datetime.now(timezone.utc) - timedelta(days=launched_days_ago),
                        "BlockDeviceMappings": [{"Ebs": {"VolumeId": "vol-0abc"}}],
                    }
                ]
            }
        ]
    }
    ec2.get_paginator.return_value.paginate.return_value = [page]
    ec2.describe_volumes = describe_volumes
    session = MagicMock()
    session.client.return_value = ec2
    return session


def test_stopped_instance_describe_volumes_error_propagates() -> None:
    def boom(**kwargs):
        raise _ce("InternalError")

    session = _stopped_instance_session(boom, state_reason="")
    with pytest.raises(ClientError):
        StoppedInstanceDetector().detect(session, REGION)

    failed: list[dict[str, str]] = []
    findings, skipped = scan_region(
        session, REGION, [StoppedInstanceDetector(), _Quiet()], failed=failed
    )
    assert findings == []  # no 0 GiB / $0.00 finding
    assert skipped is None
    assert failed[0]["detector_id"] == "stopped_instance"


def test_stopped_instance_describe_volumes_unexpected_exception_propagates() -> None:
    def boom(**kwargs):
        raise RuntimeError("boom")

    session = _stopped_instance_session(boom, state_reason="")
    with pytest.raises(RuntimeError):
        StoppedInstanceDetector().detect(session, REGION)


# ---------------------------------------------------------------------------
# Item 5: coroner wording
# ---------------------------------------------------------------------------

def _finding(detector_id: str, age: int, evidence: list[str], size: str = "100 GiB") -> Finding:
    return Finding(
        detector_id=detector_id, resource_type="AWS::Test::Resource", display_id="x-1",
        region=REGION, size_label=size, age_days=age, evidence=evidence, monthly_cost_usd=1.0,
    )


def _cause(f: Finding) -> str:
    return RuleBasedCoroner().explain(f)["cause_of_death"]


def test_ebs_coroner_says_created_not_unattached_for() -> None:
    text = _cause(_finding("ebs_unattached", 42, ["Age: 42 days since creation"]))
    assert "created 42 days ago" in text
    assert "not attached" in text
    assert "unattached for" not in text


def test_ebs_coroner_age_zero_states_no_days() -> None:
    text = _cause(_finding("ebs_unattached", 0, ["Age: 0 days since creation"], size="N GiB"))
    assert "created less than a day ago" in text
    assert not re.search(r"\b0 days?\b", text)
    assert not re.search(r"\d+ days", text)


def test_stopped_coroner_known_stop_date_says_stopped_for() -> None:
    text = _cause(_finding("stopped_instance", 12, ["Age: 12 days since stopped"]))
    assert "stopped for 12 days" in text
    assert "launched" not in text


def test_stopped_coroner_launch_based_says_launched_now_stopped() -> None:
    text = _cause(_finding("stopped_instance", 40, ["Age: 40 days since launch"]))
    assert "launched 40 days ago, now stopped" in text or "launched 40 days ago and is now stopped" in text
    assert "stopped for" not in text


@pytest.mark.parametrize("basis", ["since stopped", "since launch"])
def test_stopped_coroner_age_zero_states_no_days(basis: str) -> None:
    text = _cause(_finding("stopped_instance", 0, [f"Age: 0 days {basis}"], size="N GiB"))
    assert not re.search(r"\d+ days?", text)
    assert "less than a day" in text


def test_snapshot_coroner_age_zero_states_no_days() -> None:
    text = _cause(_finding("orphan_snapshot", 0, ["Snapshot age: 0 days"], size="N GiB"))
    assert not re.search(r"\d+ days?", text)


def test_stopped_detector_evidence_uses_launch_basis_when_stop_date_unknown() -> None:
    def ok(**kwargs):
        return {"Volumes": [{"VolumeType": "gp3", "Size": 20}]}

    session = _stopped_instance_session(ok, state_reason="", launched_days_ago=40)
    f = StoppedInstanceDetector().detect(session, REGION)[0]
    assert f.age_days == 40
    assert "Age: 40 days since launch" in f.evidence
    assert not any("since stopped" in e for e in f.evidence)
    assert "launched 40 days ago" in _cause(f)
    assert "stopped for" not in _cause(f)


def test_stopped_detector_evidence_uses_stop_basis_when_stop_date_known() -> None:
    def ok(**kwargs):
        return {"Volumes": [{"VolumeType": "gp3", "Size": 20}]}

    # The stop time keeps its own hour, minute and second, so the age is 9 at
    # any time of day (a fixed 10:00 made it 8 between 00:00 and 10:00 UTC).
    stop_time = (datetime.now(timezone.utc) - timedelta(days=9)).strftime(
        "%Y-%m-%d %H:%M:%S"
    )
    session = _stopped_instance_session(
        ok, state_reason=f"User initiated ({stop_time} GMT)", launched_days_ago=400
    )
    f = StoppedInstanceDetector().detect(session, REGION)[0]
    assert f.age_days == 9
    assert f"Age: {f.age_days} days since stopped" in f.evidence
    assert f"stopped for {f.age_days} days" in _cause(f)


def test_stopped_today_does_not_fall_back_to_launch_time() -> None:
    def ok(**kwargs):
        return {"Volumes": [{"VolumeType": "gp3", "Size": 20}]}

    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    session = _stopped_instance_session(
        ok, state_reason=f"User initiated ({today} 00:00:00 GMT)", launched_days_ago=400
    )
    f = StoppedInstanceDetector().detect(session, REGION)[0]
    assert f.age_days == 0
    assert "since stopped" in " ".join(f.evidence)
