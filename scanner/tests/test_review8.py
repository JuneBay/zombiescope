"""
Eighth review: load balancers fail open, age floors, credential errors,
redaction, disabled AMIs, backup snapshots, --no-redact warning, snapshot waits.

Only stubbed clients are used. No test calls AWS.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import boto3
import pytest
from botocore.exceptions import (
    ClientError,
    NoCredentialsError,
    PartialCredentialsError,
    UnauthorizedSSOTokenError,
)

from zombiescope import cli
from zombiescope.detectors import ebs_unattached, stopped_instance
from zombiescope.detectors.base import BaseDetector, Finding
from zombiescope.detectors.ebs_unattached import (
    BACKUP_DESCRIPTION,
    EbsUnattachedDetector,
)
from zombiescope.detectors.elastic_ip import ElasticIpDetector
from zombiescope.detectors.load_balancer import LoadBalancerDetector
from zombiescope.detectors.orphan_snapshot import OrphanSnapshotDetector
from zombiescope.detectors.stopped_instance import StoppedInstanceDetector
from zombiescope.redact import make_display_id, new_redaction_key
from zombiescope.scan import CREDENTIAL_ERRORS, scan_all, scan_region

from .scaling_stub import EC2_META, EMPTY_SCALING, SCALING_SERVICES
from .test_review7 import _TG, _detect, _FakeElbv2, _lb

REGION = "us-east-1"


class _Pager:
    def __init__(self, fn: Any, record: list[dict[str, Any]] | None = None) -> None:
        self._fn = fn
        self._record = record

    def paginate(self, **kwargs: Any):
        if self._record is not None:
            self._record.append(kwargs)
        yield self._fn(**kwargs)


class _FakeEc2:
    """Minimal stubbed EC2 client."""

    meta = EC2_META

    def __init__(self) -> None:
        self.volumes: list[dict[str, Any]] = []
        self.instances: list[dict[str, Any]] = []
        self.snapshots: list[dict[str, Any]] = []
        self.images: list[dict[str, Any]] = []
        self.addresses: list[dict[str, Any]] = []
        self.existing_volumes: list[dict[str, Any]] = []
        self.image_calls: list[dict[str, Any]] = []
        # Answer of DescribeLockedSnapshots (fourteenth review, item 2).
        self.locked: list[dict[str, Any]] = []
        self.locked_calls: list[dict[str, Any]] = []

    def describe_locked_snapshots(self, **kwargs: Any) -> dict[str, Any]:
        self.locked_calls.append(kwargs)
        return {"Snapshots": self.locked}
    def get_paginator(self, name: str) -> _Pager:
        fns = {
            "describe_volumes": lambda **kw: {"Volumes": self.volumes},
            "describe_instances": lambda **kw: {
                "Reservations": [{"Instances": self.instances}]
            },
            "describe_snapshots": lambda **kw: {"Snapshots": self.snapshots},
            "describe_images": lambda **kw: {"Images": self.images},
            "describe_launch_templates": lambda **kw: {"LaunchTemplates": []},
            "describe_launch_template_versions": lambda **kw: {
                "LaunchTemplateVersions": []
            },
        }
        record = self.image_calls if name == "describe_images" else None
        return _Pager(fns[name], record)

    def describe_volumes(self, **kwargs: Any) -> dict[str, Any]:
        ids = kwargs.get("VolumeIds", [])
        found = [v for v in self.existing_volumes if v["VolumeId"] in ids]
        if not found:
            raise ClientError({"Error": {"Code": "InvalidVolume.NotFound"}}, "DescribeVolumes")
        return {"Volumes": found}

    def describe_addresses(self, **kwargs: Any) -> dict[str, Any]:
        return {"Addresses": self.addresses}


class _Session:
    def __init__(self, client: Any) -> None:
        self._client = client

    def client(self, name: str, region_name: str | None = None) -> Any:
        if name in SCALING_SERVICES:
            return EMPTY_SCALING
        return self._client


def _days_ago(n: float) -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=n)


# ---------------------------------------------------------------------------
# Item 1: load balancers fail open
# ---------------------------------------------------------------------------

def _health(*states: str) -> list[dict[str, Any]]:
    return [
        {"Target": {"Id": f"i-{n}"}, "TargetHealth": {"State": s}}
        for n, s in enumerate(states)
    ]


def test_all_unhealthy_targets_is_no_finding() -> None:
    assert _detect(_FakeElbv2([_lb()], _TG, _health("unhealthy", "unhealthy"))) == []


def test_all_initial_targets_is_no_finding() -> None:
    assert _detect(_FakeElbv2([_lb()], _TG, _health("initial", "initial"))) == []


def test_healthy_target_is_no_finding() -> None:
    assert _detect(_FakeElbv2([_lb()], _TG, _health("healthy"))) == []


def test_zero_registered_targets_is_a_finding_with_count() -> None:
    findings = _detect(_FakeElbv2([_lb()], _TG, []))
    assert len(findings) == 1
    assert "Registered targets: 0" in findings[0].evidence


def test_no_target_groups_is_a_finding_with_count() -> None:
    client = _FakeElbv2([_lb()], [], [])
    findings = _detect(client)
    assert len(findings) == 1
    assert "Registered targets: 0" in findings[0].evidence


def test_only_draining_targets_is_a_finding_and_evidence_shows_states() -> None:
    findings = _detect(_FakeElbv2([_lb()], _TG, _health("draining", "draining")))
    assert len(findings) == 1
    assert "Registered targets: 2 (draining 2)" in findings[0].evidence
    assert not any(line.startswith("Healthy targets") for line in findings[0].evidence)


def test_draining_and_unused_mix_is_a_finding() -> None:
    findings = _detect(_FakeElbv2([_lb()], _TG, _health("draining", "unused")))
    assert len(findings) == 1
    assert "Registered targets: 2 (draining 1, unused 1)" in findings[0].evidence


def test_load_balancer_plan_text_matches_the_rule() -> None:
    plan = LoadBalancerDetector.exorcism("alb-x", REGION, cost=1.0)
    assert "No Registered Targets" in plan
    assert "Healthy Targets" not in plan
    assert "Delete the idle load balancer" in plan


def test_load_balancer_coroner_text_matches_the_rule() -> None:
    from zombiescope.coroner.rule_based import RuleBasedCoroner

    c = RuleBasedCoroner.EXPLANATIONS["load_balancer"]
    text = " ".join([c["cause_of_death"], *c["check_first"]])
    text += RuleBasedCoroner.NO_AGE_CAUSE_OF_DEATH["load_balancer"]
    assert "no healthy targets" not in text
    assert "intentionally emptied" not in text
    assert "draining" in text


# ---------------------------------------------------------------------------
# Item 2: age floors and Auto Scaling
# ---------------------------------------------------------------------------

@pytest.fixture
def real_age_floors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ebs_unattached, "MIN_VOLUME_AGE_DAYS", 14)
    monkeypatch.setattr(stopped_instance, "MIN_STOPPED_DAYS", 14)


def _volume(vid: str, created: datetime) -> dict[str, Any]:
    return {"VolumeId": vid, "VolumeType": "gp3", "Size": 10, "CreateTime": created}


def test_volume_created_today_is_skipped(real_age_floors: None) -> None:
    ec2 = _FakeEc2()
    ec2.volumes = [_volume("vol-new", _days_ago(0.1))]
    assert EbsUnattachedDetector().detect(_Session(ec2), REGION) == []  # type: ignore[arg-type]


def test_volume_13_days_old_is_skipped_and_15_days_old_is_found(real_age_floors: None) -> None:
    ec2 = _FakeEc2()
    ec2.volumes = [_volume("vol-13", _days_ago(13)), _volume("vol-15", _days_ago(15))]
    findings = EbsUnattachedDetector().detect(_Session(ec2), REGION)  # type: ignore[arg-type]
    assert len(findings) == 1
    assert findings[0].age_days == 15


def _instance(
    iid: str,
    stopped_days_ago: float | None,
    tags: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    inst: dict[str, Any] = {
        "InstanceId": iid,
        "LaunchTime": _days_ago(200),
        "BlockDeviceMappings": [
            {"DeviceName": "/dev/xvda", "Ebs": {"VolumeId": "vol-1", "DeleteOnTermination": True}}
        ],
        "Tags": tags or [],
    }
    if stopped_days_ago is not None:
        when = _days_ago(stopped_days_ago).strftime("%Y-%m-%d %H:%M:%S")
        inst["StateTransitionReason"] = f"User initiated ({when} GMT)"
    return inst


def _stopped_findings(instances: list[dict[str, Any]]) -> list[Finding]:
    ec2 = _FakeEc2()
    ec2.instances = instances
    ec2.existing_volumes = [{"VolumeId": "vol-1", "Size": 8, "VolumeType": "gp3"}]
    return StoppedInstanceDetector().detect(_Session(ec2), REGION)  # type: ignore[arg-type]


def test_instance_stopped_today_is_skipped(real_age_floors: None) -> None:
    assert _stopped_findings([_instance("i-new", 0)]) == []


def test_instance_stopped_a_long_time_ago_is_found(real_age_floors: None) -> None:
    findings = _stopped_findings([_instance("i-old", 40)])
    assert len(findings) == 1
    assert findings[0].age_days >= 39


def test_auto_scaling_instance_is_skipped(real_age_floors: None) -> None:
    asg = _instance("i-asg", 40, [{"Key": "aws:autoscaling:groupName", "Value": "web"}])
    assert _stopped_findings([asg]) == []


def test_unknown_stop_time_keeps_old_behaviour(real_age_floors: None) -> None:
    findings = _stopped_findings([_instance("i-unknown", None)])
    assert len(findings) == 1
    assert any("since launch" in line for line in findings[0].evidence)


# ---------------------------------------------------------------------------
# Item 3: credential errors stop the scan
# ---------------------------------------------------------------------------

class _RaisingDetector(BaseDetector):
    DETECTOR_ID = "ebs_unattached"
    RESOURCE_TYPE = "AWS::EC2::Volume"

    def __init__(self, exc: BaseException) -> None:
        self._exc = exc

    def detect(self, session: Any, region: str, redact: bool = True) -> list[Finding]:
        raise self._exc

    @staticmethod
    def monthly_cost(*args: Any, **kwargs: Any) -> float:
        return 0.0

    @staticmethod
    def exorcism(*args: Any, **kwargs: Any) -> str:
        return ""


_CREDENTIAL_EXCS: list[BaseException] = [
    UnauthorizedSSOTokenError(),
    NoCredentialsError(),
    PartialCredentialsError(provider="env", cred_var="AWS_SECRET_ACCESS_KEY"),
]


@pytest.mark.parametrize("exc", _CREDENTIAL_EXCS, ids=lambda e: type(e).__name__)
def test_scan_region_propagates_credential_errors(exc: BaseException) -> None:
    with pytest.raises(type(exc)):
        scan_region(boto3.Session(region_name=REGION), REGION, [_RaisingDetector(exc)])  # type: ignore[list-item]


@pytest.mark.parametrize("exc", _CREDENTIAL_EXCS, ids=lambda e: type(e).__name__)
def test_scan_all_stops_on_credential_errors(exc: BaseException) -> None:
    with pytest.raises(type(exc)):
        scan_all([REGION], [_RaisingDetector(exc)])  # type: ignore[list-item]


def test_credential_error_list_has_the_known_classes() -> None:
    names = {c.__name__ for c in CREDENTIAL_ERRORS}
    assert {"NoCredentialsError", "UnauthorizedSSOTokenError"} <= names


@pytest.mark.parametrize("exc", _CREDENTIAL_EXCS, ids=lambda e: type(e).__name__)
def test_cli_exits_1_and_writes_no_report_on_credential_errors(
    exc: BaseException,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "report.json"
    monkeypatch.setattr(cli, "DETECTORS", [_RaisingDetector(exc)])
    monkeypatch.setattr(
        "sys.argv", ["zombiescope", "scan", "--regions", REGION, "--out", str(out)]
    )
    with pytest.raises(SystemExit) as info:
        cli.main()
    assert info.value.code == 1
    assert not out.exists()
    err = capsys.readouterr().err
    assert "missing or expired" in err
    assert "Regions scanned" not in err


# ---------------------------------------------------------------------------
# Item 4: redaction
# ---------------------------------------------------------------------------

def _eip_findings(redact: bool) -> list[Finding]:
    ec2 = _FakeEc2()
    ec2.addresses = [{"AllocationId": "eipalloc-0abc", "PublicIp": "203.0.113.77", "Domain": "vpc"}]
    return ElasticIpDetector().detect(_Session(ec2), REGION, redact=redact)  # type: ignore[arg-type]


def test_redacted_eip_has_no_public_ip_anywhere() -> None:
    (f,) = _eip_findings(True)
    blob = json.dumps(f.__dict__)
    assert "203.0.113.77" not in blob
    assert not any(line.startswith("Public IP") for line in f.evidence)
    assert any(line.startswith("Allocation ID: eipalloc-") for line in f.evidence)
    assert f.display_id.startswith("eipalloc-") and f.display_id != "eipalloc-0abc"
    assert make_display_id("203.0.113.77", "ip") not in blob


def test_unredacted_eip_keeps_public_ip() -> None:
    (f,) = _eip_findings(False)
    assert "Public IP: 203.0.113.77" in f.evidence


def test_redaction_is_stable_within_a_key_and_differs_between_keys() -> None:
    new_redaction_key()
    a1 = make_display_id("vol-0abc", "vol")
    a2 = make_display_id("vol-0abc", "vol")
    new_redaction_key()
    b = make_display_id("vol-0abc", "vol")
    assert a1 == a2
    assert a1 != b
    assert re.fullmatch(r"vol-[0-9a-f]{12}", b)


def test_redaction_is_not_plain_sha256() -> None:
    import hashlib

    plain = hashlib.sha256(b"203.0.113.77").hexdigest()[:12]
    assert make_display_id("203.0.113.77", "ip") != f"ip-{plain}"


def test_scan_all_creates_a_new_key_per_scan() -> None:
    before = make_display_id("x", "p")
    scan_all([], [])
    assert make_display_id("x", "p") != before


# ---------------------------------------------------------------------------
# Item 5 and 6: disabled AMIs, ZombieScope backup snapshots
# ---------------------------------------------------------------------------

def _snapshot(
    sid: str,
    description: str = "",
    tags: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    snap: dict[str, Any] = {
        "SnapshotId": sid,
        "VolumeId": "vol-gone",
        "VolumeSize": 10,
        "StartTime": _days_ago(200),
        "Description": description,
    }
    if tags is not None:
        snap["Tags"] = tags
    return snap


def test_describe_images_is_called_with_include_disabled() -> None:
    ec2 = _FakeEc2()
    OrphanSnapshotDetector().detect(_Session(ec2), REGION)  # type: ignore[arg-type]
    assert ec2.image_calls
    assert all(call.get("IncludeDisabled") is True for call in ec2.image_calls)
    assert all(call.get("Owners") == ["self"] for call in ec2.image_calls)


def test_snapshot_behind_an_ami_from_the_listing_is_not_reported() -> None:
    ec2 = _FakeEc2()
    ec2.snapshots = [_snapshot("snap-ami")]
    ec2.images = [{"BlockDeviceMappings": [{"Ebs": {"SnapshotId": "snap-ami"}}]}]
    assert OrphanSnapshotDetector().detect(_Session(ec2), REGION) == []  # type: ignore[arg-type]


def test_backup_snapshot_with_tag_is_skipped() -> None:
    ec2 = _FakeEc2()
    ec2.snapshots = [_snapshot("snap-tag", tags=[{"Key": "zombiescope:backup", "Value": "true"}])]
    assert OrphanSnapshotDetector().detect(_Session(ec2), REGION) == []  # type: ignore[arg-type]


def test_backup_snapshot_with_description_is_skipped() -> None:
    ec2 = _FakeEc2()
    ec2.snapshots = [_snapshot("snap-desc", description=BACKUP_DESCRIPTION)]
    assert OrphanSnapshotDetector().detect(_Session(ec2), REGION) == []  # type: ignore[arg-type]


def test_ordinary_orphan_snapshot_is_still_found() -> None:
    ec2 = _FakeEc2()
    ec2.snapshots = [_snapshot("snap-plain", description="nightly")]
    assert len(OrphanSnapshotDetector().detect(_Session(ec2), REGION)) == 1  # type: ignore[arg-type]


_TAG_SPEC = "--tag-specifications 'ResourceType=snapshot,Tags=[{Key=zombiescope:backup,Value=true}]'"


def test_every_create_snapshot_in_plans_has_the_backup_tag() -> None:
    plans = [
        EbsUnattachedDetector.exorcism("vol-1", REGION),
        StoppedInstanceDetector.exorcism(
            "i-1", REGION, volume_ids=["vol-1", "vol-2"], keep_volume_ids=["vol-2"], redact=False
        ),
    ]
    for plan in plans:
        creates = plan.count("aws ec2 create-snapshot")
        assert creates >= 1
        assert plan.count(_TAG_SPEC) == creates
        assert plan.count(f'--description "{BACKUP_DESCRIPTION}"') == creates


# ---------------------------------------------------------------------------
# Item 7: --no-redact warning
# ---------------------------------------------------------------------------

def _run_cli(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, extra: list[str]
) -> int | None:
    monkeypatch.setattr(cli, "DETECTORS", [])
    monkeypatch.setattr(
        "sys.argv",
        ["zombiescope", "scan", "--regions", REGION, "--out", str(tmp_path / "r.json"), *extra],
    )
    with pytest.raises(SystemExit) as info:
        cli.main()
    code = info.value.code
    return code if isinstance(code, int) else None


def test_no_redact_prints_a_warning(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run_cli(monkeypatch, tmp_path, ["--no-redact"]) == 0
    err = capsys.readouterr().err
    assert "--no-redact" in err
    assert "account number" in err
    assert "do not share" in err


def test_default_run_prints_no_such_warning(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run_cli(monkeypatch, tmp_path, []) == 0
    assert "account number" not in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Item 8: snapshot wait is repeated
# ---------------------------------------------------------------------------

def _logical_aws_commands(plan: str) -> list[str]:
    lines = plan.splitlines()
    cmds: list[str] = []
    i = 0
    while i < len(lines):
        if "aws ec2" in lines[i] and not lines[i].lstrip().startswith("#"):
            parts = [lines[i]]
            while parts[-1].rstrip().endswith("\\") and i + 1 < len(lines):
                i += 1
                parts.append(lines[i])
            cmds.append("\n".join(parts))
        i += 1
    return cmds


@pytest.mark.parametrize(
    "plan",
    [
        EbsUnattachedDetector.exorcism("vol-1", REGION),
        StoppedInstanceDetector.exorcism(
            "i-1", REGION, volume_ids=["vol-1", "vol-2"], keep_volume_ids=["vol-2"], redact=False
        ),
    ],
    ids=["ebs", "stopped"],
)
def test_snapshot_wait_is_repeated_and_blocks_delete(plan: str) -> None:
    waits = plan.count("aws ec2 wait snapshot-completed")
    assert waits == plan.count("aws ec2 create-snapshot") >= 1
    assert plan.count("for attempt in 1 2 3 4 5 6; do") == waits
    if "Stopped EC2" in plan:
        # Twenty-second review: a stopped-instance plan says not to run the
        # remaining steps by hand instead of telling the user to reuse an ID.
        assert "Do not run the remaining steps by hand" in plan
        assert "reuse the snapshot ID printed above" not in plan
    else:
        assert "reuse" in plan.lower() and "snapshot ID printed" in plan
    assert plan.count("exit 1") == waits
    first_destructive = min(
        plan.index(c) for c in ("aws ec2 delete-volume", "aws ec2 terminate-instances") if c in plan
    )
    assert plan.rindex("exit 1", 0, first_destructive) < first_destructive
    assert plan.rindex("done\n", 0, first_destructive) < first_destructive
    plan.encode("ascii")
    for cmd in _logical_aws_commands(plan):
        assert "--no-cli-pager" in cmd, cmd
    assert "set -euo pipefail" in plan


def test_every_snapshot_id_is_printed() -> None:
    plan = StoppedInstanceDetector.exorcism(
        "i-1", REGION, volume_ids=["vol-1", "vol-2"], redact=False
    )
    assert plan.count('echo "Snapshot ID: $SNAPSHOT_ID_') == 2
