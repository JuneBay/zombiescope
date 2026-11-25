"""Tests for the sixth review (items 2, 3, 4, 7, 8, 9, 10)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from unittest.mock import MagicMock, patch

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

from zombiescope.cli import _discover_regions, main
from zombiescope.coroner.rule_based import RuleBasedCoroner
from zombiescope.detectors.base import BaseDetector, Finding
from zombiescope.detectors.ebs_unattached import EbsUnattachedDetector
from zombiescope.detectors.stopped_instance import StoppedInstanceDetector
from zombiescope.report import SCHEMA_VERSION, ReportBuilder, _validate_against_schema
from zombiescope.scan import ScanResult, scan_all, scan_region

REPO = Path(__file__).resolve().parents[2]


def _ce(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": code}}, "Describe")


class _Denied(BaseDetector):
    DETECTOR_ID = "denied"
    RESOURCE_TYPE = "AWS::Mock::Denied"

    def detect(self, session, region):
        raise _ce("UnauthorizedOperation")

    @staticmethod
    def monthly_cost(*a, **k):
        return 0.0

    @staticmethod
    def exorcism(display_id, region, **k):
        return "# no-op"


class _Works(BaseDetector):
    DETECTOR_ID = "works"
    RESOURCE_TYPE = "AWS::Mock::Works"

    def detect(self, session, region):
        return [
            Finding(
                detector_id=self.DETECTOR_ID,
                resource_type=self.RESOURCE_TYPE,
                display_id="w-1",
                region=region,
                size_label="N/A",
                age_days=1,
                evidence=["e"],
                monthly_cost_usd=1.0,
                cost_is_estimate=True,
                exorcism_plan="# no-op",
                coroner=None,
            )
        ]

    @staticmethod
    def monthly_cost(*a, **k):
        return 1.0

    @staticmethod
    def exorcism(display_id, region, **k):
        return "# no-op"


# --- item 2: a denied detector does not skip the region ---------------------


def test_one_denied_detector_keeps_other_findings_and_region_is_scanned() -> None:
    failed: list[dict[str, str]] = []
    findings, skipped = scan_region(
        MagicMock(), "eu-west-1", [_Denied(), _Works()], failed=failed
    )
    assert skipped is None
    assert [f.detector_id for f in findings] == ["works"]
    assert failed == [
        {
            "region": "eu-west-1",
            "detector_id": "denied",
            "reason": "access denied (UnauthorizedOperation)",
        }
    ]


def test_scan_all_denied_plus_working_detector() -> None:
    with mock_aws():
        result = scan_all(["us-east-1"], [_Denied(), _Works()])
    assert result.regions_scanned == ["us-east-1"]
    assert result.regions_skipped == []
    assert [f.detector_id for f in result.findings] == ["works"]
    assert result.detectors_failed == [
        {
            "region": "us-east-1",
            "detector_id": "denied",
            "reason": "access denied (UnauthorizedOperation)",
        }
    ]


def test_skipped_region_contributes_no_findings_and_no_failed_entries() -> None:
    class _Auth(_Denied):
        def detect(self, session, region):
            # Changed on purpose (ninth review item 5): AuthFailure in every
            # region now stops the scan, so this test uses the opt-in skip.
            raise _ce("OptInRequired")

    with mock_aws():
        result = scan_all(["us-east-1"], [_Works(), _Auth()])
    assert result.findings == []
    assert result.detectors_failed == []
    assert result.regions_scanned == []
    assert result.regions_skipped[0]["region"] == "us-east-1"


def test_scan_all_records_scan_start_time() -> None:
    with mock_aws():
        result = scan_all(["us-east-1"], [_Works()])
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00", result.scanned_at)


# --- item 9: scanned_at is the start time, describe_regions is retried -------


def test_report_uses_given_scan_start_time() -> None:
    b = ReportBuilder([], [], [], scanned_at="2026-01-02T03:04:05+00:00")
    assert b.build()["meta"]["scanned_at"] == "2026-01-02T03:04:05+00:00"
    assert b.build()["meta"]["scanned_at"] == "2026-01-02T03:04:05+00:00"


def test_discover_regions_retries_throttling() -> None:
    ec2 = MagicMock()
    ec2.describe_regions.side_effect = [
        _ce("RequestLimitExceeded"),
        {"Regions": [{"RegionName": "us-east-1"}, {"RegionName": "eu-west-1"}]},
    ]
    with patch("boto3.client", return_value=ec2), patch("time.sleep") as sleep:
        assert _discover_regions() == ["eu-west-1", "us-east-1"]
    assert ec2.describe_regions.call_count == 2
    assert sleep.call_count == 1


def test_design_text_matches_session_creation() -> None:
    text = (REPO / ".kiro/specs/scanner/design.md").read_text(encoding="utf-8")
    assert "Each `scan_region` call creates its own boto3 `Session`" not in text
    assert "`scan_all` creates one boto3 `Session` per region" in text


# --- item 8: CLI summary ------------------------------------------------------


def _run_cli(monkeypatch, tmp_path, result: ScanResult) -> tuple[int, str, dict]:
    out = tmp_path / "r.json"
    monkeypatch.setattr("zombiescope.cli.scan_all", lambda *a, **k: result)
    monkeypatch.setattr(
        "sys.argv", ["zombiescope", "scan", "--regions", "us-east-1", "--out", str(out)]
    )
    return out, None  # type: ignore[return-value]


def test_cli_summary_lists_failed_detectors(monkeypatch, tmp_path, capsys) -> None:
    result = ScanResult(
        findings=[],
        regions_scanned=["us-east-1"],
        regions_skipped=[],
        detectors_failed=[
            {"region": "us-east-1", "detector_id": "nat_gateway", "reason": "access denied (AccessDenied)"}
        ],
        scanned_at="2026-01-02T03:04:05+00:00",
    )
    out, _ = _run_cli(monkeypatch, tmp_path, result)
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 0
    err = capsys.readouterr().err
    assert "Checks failed" in err
    assert "nat_gateway" in err and "access denied (AccessDenied)" in err
    assert "Nothing was scanned" not in err
    report = json.loads(out.read_text())
    assert report["meta"]["scanned_at"] == "2026-01-02T03:04:05+00:00"
    assert report["meta"]["detectors_failed"][0]["detector_id"] == "nat_gateway"


def test_cli_all_regions_skipped_says_nothing_scanned_and_exits_1(
    monkeypatch, tmp_path, capsys
) -> None:
    result = ScanResult(
        findings=[],
        regions_scanned=[],
        regions_skipped=[{"region": "us-east-1", "reason": "authentication failed (AuthFailure)"}],
        scanned_at="2026-01-02T03:04:05+00:00",
    )
    out, _ = _run_cli(monkeypatch, tmp_path, result)
    with pytest.raises(SystemExit) as exc:
        main()
    # Changed on purpose (ninth review item 6): nothing scanned -> exit 1,
    # the report is still written so the user can read why.
    assert exc.value.code == 1
    assert out.exists()
    err = capsys.readouterr().err
    assert "Nothing was scanned" in err
    assert "us-east-1: authentication failed (AuthFailure)" in err


# --- item 7: schema 1.1.0 ----------------------------------------------------


def test_schema_version_is_1_1_0_everywhere() -> None:
    a = (REPO / "schema/report.schema.json").read_bytes()
    b = (REPO / "scanner/zombiescope/schema/report.schema.json").read_bytes()
    assert a == b
    schema = json.loads(a)
    assert schema["$id"].endswith("/1.1.0")
    assert schema["properties"]["schema_version"]["const"] == "1.1.0"
    assert SCHEMA_VERSION == "1.1.0"
    demo = json.loads((REPO / "web/public/demo/report.json").read_text(encoding="utf-8"))
    assert demo["schema_version"] == "1.1.0"
    assert ReportBuilder([], [], []).build()["schema_version"] == "1.1.0"


def test_scanner_rejects_1_0_0_report() -> None:
    import jsonschema

    report = ReportBuilder([], [], []).build()
    report["schema_version"] = "1.0.0"
    with pytest.raises(jsonschema.ValidationError):
        _validate_against_schema(report)


# --- item 3: DeleteOnTermination=false volumes -------------------------------

REGION = "us-east-1"


def _session() -> boto3.Session:
    return boto3.Session(
        aws_access_key_id="t", aws_secret_access_key="t", aws_session_token="t", region_name=REGION
    )


def _ids(plan: str, verb: str) -> list[str]:
    return re.findall(rf"aws ec2 {verb} \\\n  --volume-id (\S+)", plan)


def test_plan_deletes_only_delete_on_termination_false_volumes_after_termination() -> None:
    plan = StoppedInstanceDetector.exorcism(
        "i-1",
        REGION,
        cost=5.0,
        volume_ids=["vol-root", "vol-data"],
        keep_volume_ids=["vol-data"],
        redact=False,
    )
    assert _ids(plan, "delete-volume") == ["vol-data"]
    assert "aws ec2 wait instance-terminated" in plan
    pos = {k: plan.index(k) for k in ("terminate-instances", "wait instance-terminated", "delete-volume")}
    assert pos["terminate-instances"] < pos["wait instance-terminated"] < pos["delete-volume"]
    # every volume is snapshotted and waited on before the first destructive command
    first_destructive = min(plan.index("terminate-instances"), plan.index("delete-volume"))
    for vid in ("vol-root", "vol-data"):
        assert plan.index(f"--volume-id {vid}") < first_destructive
    assert plan[:first_destructive].count("create-snapshot") == 2
    assert plan[:first_destructive].count("wait snapshot-completed") == 2


def test_plan_without_kept_volumes_has_no_delete_volume() -> None:
    plan = StoppedInstanceDetector.exorcism(
        "i-1", REGION, volume_ids=["vol-root"], redact=False
    )
    assert "delete-volume" not in plan
    assert "wait instance-terminated" not in plan


@mock_aws
def test_detector_reads_delete_on_termination_false() -> None:
    session = _session()
    ec2 = session.client("ec2", region_name=REGION)
    ami = ec2.describe_images(Owners=["amazon"])["Images"][0]["ImageId"]
    inst = ec2.run_instances(
        ImageId=ami,
        MinCount=1,
        MaxCount=1,
        BlockDeviceMappings=[
            {"DeviceName": "/dev/sdh", "Ebs": {"VolumeSize": 20, "DeleteOnTermination": False}}
        ],
    )["Instances"][0]
    ec2.stop_instances(InstanceIds=[inst["InstanceId"]])
    kept = [
        b["Ebs"]["VolumeId"]
        for b in ec2.describe_instances(InstanceIds=[inst["InstanceId"]])["Reservations"][0][
            "Instances"
        ][0]["BlockDeviceMappings"]
        if b["Ebs"].get("DeleteOnTermination") is False
    ]
    assert len(kept) == 1

    (finding,) = StoppedInstanceDetector().detect(session, REGION, redact=False)
    assert _ids(finding.exorcism_plan, "delete-volume") == kept
    assert "aws ec2 wait instance-terminated" in finding.exorcism_plan
    assert any("DeleteOnTermination=false" in e for e in finding.evidence)
    # savings still equal the cost of all attached volumes
    assert f"Estimated monthly savings: ${finding.monthly_cost_usd:.2f}" in finding.exorcism_plan


def _demo_inventory_volume_ids(instance_id: str) -> list[str]:
    """Volume ids of a demo stopped instance, from make_demo_report.STOPPED_INSTANCES."""
    import importlib.util

    tools = REPO / "scanner" / "tools" / "make_demo_report.py"
    spec = importlib.util.spec_from_file_location("make_demo_report_r6", tools)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for iid, _region, _age, volumes in mod.STOPPED_INSTANCES:
        if iid == instance_id:
            return [vid for vid, _sz, _vt, _dot in volumes]
    return []


def test_demo_stopped_instances_snapshot_every_volume_before_destructive_commands() -> None:
    demo = json.loads((REPO / "web/public/demo/report.json").read_text(encoding="utf-8"))
    stopped = [f for f in demo["findings"] if f["detector_id"] == "stopped_instance"]
    assert stopped
    saw_kept = False
    for f in stopped:
        plan = f["exorcism_plan"]
        # The scanner writes no per-volume evidence lines (review 7, item 12),
        # so the volume ids come from the demo generator's inventory.
        vols = _demo_inventory_volume_ids(f["display_id"])
        assert vols
        destructive = [
            plan.index(c) for c in ("terminate-instances", "delete-volume") if c in plan
        ]
        first = min(destructive)
        for vid in vols:
            snap = re.search(
                rf"SNAPSHOT_ID_(\d+)=\$\(aws ec2 create-snapshot \\\n  --volume-id {vid} ", plan
            )
            assert snap, f"{f['display_id']}: no create-snapshot for {vid}"
            assert snap.start() < first
            wait = plan.index(f'--snapshot-ids "$SNAPSHOT_ID_{snap.group(1)}"')
            assert snap.start() < wait < first
        for vid in _ids(plan, "delete-volume"):
            saw_kept = True
            assert vid in vols
            assert plan.index("wait instance-terminated") < plan.index(
                f"delete-volume \\\n  --volume-id {vid}"
            )
    assert saw_kept, "demo should show a DeleteOnTermination=false volume"


def test_stopped_instance_risk_text_mentions_delete_on_termination() -> None:
    risk = RuleBasedCoroner.EXPLANATIONS["stopped_instance"]["risk"]
    assert "DeleteOnTermination=false" in risk
    assert "kept by AWS" in risk
    assert "deletes them after their snapshot" in risk


# --- item 4: orphan snapshot risk text ---------------------------------------


def test_orphan_snapshot_risk_text_not_reversed() -> None:
    risk = RuleBasedCoroner.EXPLANATIONS["orphan_snapshot"]["risk"]
    assert "no other backups" not in risk
    assert "no longer need the data or have another backup" in risk


# --- item 10: volume type without a rate -------------------------------------


@mock_aws
def test_standard_volume_type_notes_gp3_rate_used() -> None:
    session = _session()
    ec2 = session.client("ec2", region_name=REGION)
    ec2.create_volume(Size=10, AvailabilityZone="us-east-1a", VolumeType="standard")
    (finding,) = EbsUnattachedDetector().detect(session, REGION)
    assert "Note: rate for standard not in table; gp3 rate used" in finding.evidence


@mock_aws
def test_known_volume_type_has_no_rate_note() -> None:
    session = _session()
    ec2 = session.client("ec2", region_name=REGION)
    ec2.create_volume(Size=10, AvailabilityZone="us-east-1a", VolumeType="gp3")
    (finding,) = EbsUnattachedDetector().detect(session, REGION)
    assert not any("not in table" in e for e in finding.evidence)


@mock_aws
def test_stopped_instance_standard_volume_notes_gp3_rate_used() -> None:
    session = _session()
    ec2 = session.client("ec2", region_name=REGION)
    ami = ec2.describe_images(Owners=["amazon"])["Images"][0]["ImageId"]
    inst = ec2.run_instances(
        ImageId=ami,
        MinCount=1,
        MaxCount=1,
        BlockDeviceMappings=[
            {"DeviceName": "/dev/sdh", "Ebs": {"VolumeSize": 8, "VolumeType": "standard"}}
        ],
    )["Instances"][0]
    ec2.stop_instances(InstanceIds=[inst["InstanceId"]])
    (finding,) = StoppedInstanceDetector().detect(session, REGION)
    assert "Note: rate for standard not in table; gp3 rate used" in finding.evidence
