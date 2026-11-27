"""
Fifteenth round (fourteenth independent review): regional NAT gateways on an
older botocore, locked snapshots, service-managed Elastic IPs, Spot Instances,
Auto Scaling membership and warm pools, wording, filter names.

No test calls AWS: moto or stubbed clients only.
"""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

import zombiescope.detectors.base as base
from zombiescope import cli
from zombiescope.coroner.rule_based import RuleBasedCoroner
from zombiescope.detectors import orphan_snapshot
from zombiescope.detectors.base import NO_COMMAND_EVIDENCE, Finding, has_runnable_command
from zombiescope.detectors.ebs_unattached import EbsUnattachedDetector
from zombiescope.detectors.elastic_ip import ElasticIpDetector
from zombiescope.detectors.load_balancer import LoadBalancerDetector
from zombiescope.detectors.nat_gateway import NatGatewayDetector
from zombiescope.detectors.orphan_snapshot import OrphanSnapshotDetector
from zombiescope.detectors.stopped_instance import StoppedInstanceDetector
from zombiescope.scan import ScanResult, scan_region

from .scaling_stub import EC2_META, EMPTY_SCALING, SCALING_SERVICES
from .test_review8 import REGION, _FakeEc2, _instance, _Session, _volume, _days_ago
from .test_review10 import _snapshot
from .test_review14 import _Cw, _nat

ROOT = Path(__file__).resolve().parents[2]
REAL_BOTOCORE_VERSION = __import__("botocore").__version__


@pytest.fixture(autouse=True)
def _fresh_model_warnings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each test starts with no "warned once" state."""
    monkeypatch.setattr(base, "_model_warnings_shown", set())


def _meta_without(*missing: tuple[str, str]) -> Any:
    """A client `meta` built from the real EC2 model with some members removed.

    Stands in for an older botocore (1.34.0 has no NatGateway.AvailabilityMode
    and no Address.ServiceManaged).
    """
    real = EC2_META.service_model

    class _ServiceModel:
        def shape_for(self, name: str) -> Any:
            members = dict(real.shape_for(name).members)
            for shape, member in missing:
                if shape == name:
                    members.pop(member, None)
            return SimpleNamespace(members=members)

        def operation_model(self, name: str) -> Any:
            return real.operation_model(name)

    return SimpleNamespace(service_model=_ServiceModel())


def _denied(operation: str) -> ClientError:
    return ClientError(
        {"Error": {"Code": "UnauthorizedOperation", "Message": "denied"}}, operation
    )


# ---------------------------------------------------------------------------
# Item 1: regional NAT gateways on an older botocore
# ---------------------------------------------------------------------------


class _NatPager:
    def __init__(self, nat: dict[str, Any], record: list[dict[str, Any]]) -> None:
        self._nat = nat
        self._record = record

    def paginate(self, **kwargs: Any):
        self._record.append(kwargs)
        yield {"NatGateways": [self._nat]}


class _NatClient:
    def __init__(self, nat: dict[str, Any], meta: Any) -> None:
        self.meta = meta
        self._nat = nat
        self.paginate_calls: list[dict[str, Any]] = []

    def get_paginator(self, name: str) -> _NatPager:
        assert name == "describe_nat_gateways"
        return _NatPager(self._nat, self.paginate_calls)


class _NatSess:
    def __init__(self, nat: dict[str, Any], meta: Any = EC2_META) -> None:
        self.ec2 = _NatClient(nat, meta)
        self.cw = _Cw()

    def client(self, name: str, region_name: str | None = None) -> Any:
        return self.ec2 if name == "ec2" else self.cw


NAT_OLD_MODEL_WARNING = (
    "has no NatGateway AvailabilityMode field; regional NAT gateways cannot be "
    "told apart from zonal ones, so NAT gateway findings get no delete command. "
    "Upgrade boto3/botocore."
)


def test_old_model_nat_gateway_is_kept_without_a_delete_command(
    capsys: pytest.CaptureFixture[str],
) -> None:
    session = _NatSess(_nat(), _meta_without(("NatGateway", "AvailabilityMode")))
    [finding] = NatGatewayDetector().detect(session, REGION)  # type: ignore[arg-type]
    plan = finding.exorcism_plan
    assert not has_runnable_command(plan)
    assert "delete-nat-gateway" not in plan
    assert finding.monthly_cost_usd == 0.0
    assert "Estimated monthly savings: $0.00" in plan
    assert NO_COMMAND_EVIDENCE in finding.evidence
    unknown = [e for e in finding.evidence if e.startswith("Regional or zonal is not known")]
    assert unknown == [
        f"Regional or zonal is not known (botocore {REAL_BOTOCORE_VERSION} has no "
        "AvailabilityMode). A regional NAT gateway has no data under the "
        "NatGatewayId-only query."
    ]
    # The route-table and Elastic IP warnings stay, as comments.
    assert "route table entries" in plan
    assert "does NOT release its address" in plan
    assert plan.startswith("# REVIEW BEFORE RUNNING")
    err = capsys.readouterr().err
    assert err == f"botocore {REAL_BOTOCORE_VERSION} {NAT_OLD_MODEL_WARNING}\n"


def test_old_model_nat_warning_is_printed_once(
    capsys: pytest.CaptureFixture[str],
) -> None:
    meta = _meta_without(("NatGateway", "AvailabilityMode"))
    for _ in range(3):
        NatGatewayDetector().detect(_NatSess(_nat(), meta), REGION)  # type: ignore[arg-type]
    assert capsys.readouterr().err.count(NAT_OLD_MODEL_WARNING) == 1


@pytest.mark.parametrize("extra", [{}, {"AvailabilityMode": "zonal"}])
def test_model_with_the_field_keeps_the_delete_plan(
    extra: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    session = _NatSess(_nat(**extra))
    # CloudWatch returns a datapoint: with no datapoints the plan has no
    # delete command (sixteenth-review item 2), so give it a value here.
    session.cw = SimpleNamespace(  # type: ignore[assignment]
        get_metric_data=lambda **kw: {
            "MetricDataResults": [
                {"Id": "nat_bytes", "StatusCode": "Complete", "Values": [100.0]}
            ]
        }
    )
    [finding] = NatGatewayDetector().detect(session, REGION)  # type: ignore[arg-type]
    assert has_runnable_command(finding.exorcism_plan)
    assert any(
        line.strip().startswith("aws ec2 delete-nat-gateway")
        for line in finding.exorcism_plan.splitlines()
    )
    assert finding.monthly_cost_usd > 0
    assert NO_COMMAND_EVIDENCE not in finding.evidence
    assert capsys.readouterr().err == ""


def test_model_with_the_field_still_skips_a_regional_gateway() -> None:
    session = _NatSess(_nat(AvailabilityMode="regional"))
    assert NatGatewayDetector().detect(session, REGION) == []  # type: ignore[arg-type]
    assert session.cw.requests == []


def test_nat_source_comment_cites_both_pages() -> None:
    text = (ROOT / "scanner/zombiescope/detectors/nat_gateway.py").read_text(encoding="utf-8")
    assert "metrics-dimensions-nat-gateway.html" in text
    assert "cloudwatch_concepts.html" in text
    assert "Dimension" in text and "combinations" in text


# ---------------------------------------------------------------------------
# Item 2: locked snapshots
# ---------------------------------------------------------------------------


def _detect_snapshots(ec2: _FakeEc2) -> list[Finding]:
    return OrphanSnapshotDetector().detect(_Session(ec2), REGION)  # type: ignore[arg-type]


@pytest.mark.parametrize("state", ["governance", "compliance", "compliance-cooloff"])
def test_locked_snapshot_is_not_reported(state: str) -> None:
    ec2 = _FakeEc2()
    ec2.snapshots = [_snapshot("snap-locked")]
    ec2.locked = [{"SnapshotId": "snap-locked", "LockState": state}]
    assert _detect_snapshots(ec2) == []


def test_expired_lock_state_is_reported() -> None:
    ec2 = _FakeEc2()
    ec2.snapshots = [_snapshot("snap-expired")]
    ec2.locked = [{"SnapshotId": "snap-expired", "LockState": "expired"}]
    assert len(_detect_snapshots(ec2)) == 1


def test_snapshot_returned_without_a_lock_state_is_judged_as_before() -> None:
    ec2 = _FakeEc2()
    ec2.snapshots = [_snapshot("snap-nostate")]
    ec2.locked = [{"SnapshotId": "snap-nostate"}]
    assert len(_detect_snapshots(ec2)) == 1


def test_only_the_locked_snapshot_is_dropped() -> None:
    ec2 = _FakeEc2()
    ec2.snapshots = [_snapshot("snap-locked"), _snapshot("snap-free")]
    ec2.locked = [{"SnapshotId": "snap-locked", "LockState": "compliance"}]
    findings = _detect_snapshots(ec2)
    assert len(findings) == 1
    assert findings[0].display_id != "snap-locked"


def test_lock_request_is_max_results_1000_without_snapshot_ids_and_read_once() -> None:
    ec2 = _FakeEc2()
    ec2.snapshots = [_snapshot("snap-a"), _snapshot("snap-b"), _snapshot("snap-c")]
    assert len(_detect_snapshots(ec2)) == 3
    assert ec2.locked_calls == [{"MaxResults": 1000}]
    # The request names exist in the botocore model.
    members = EC2_META.service_model.operation_model("DescribeLockedSnapshots").input_shape.members
    assert set(ec2.locked_calls[0]) <= set(members)
    assert "SnapshotIds" in members and "NextToken" in members


def test_lock_lookup_is_skipped_when_no_snapshot_would_be_reported() -> None:
    ec2 = _FakeEc2()
    ec2.snapshots = [_snapshot("snap-in-ami")]
    ec2.images = [{"BlockDeviceMappings": [{"Ebs": {"SnapshotId": "snap-in-ami"}}]}]
    assert _detect_snapshots(ec2) == []
    assert ec2.locked_calls == []


class _PagedLocked(_FakeEc2):
    def describe_locked_snapshots(self, **kwargs: Any) -> dict[str, Any]:
        self.locked_calls.append(kwargs)
        if kwargs.get("NextToken") == "page-2":
            return {"Snapshots": [{"SnapshotId": "snap-b", "LockState": "governance"}]}
        return {
            "Snapshots": [{"SnapshotId": "snap-a", "LockState": "compliance"}],
            "NextToken": "page-2",
        }


def test_lock_lookup_follows_next_token() -> None:
    ec2 = _PagedLocked()
    ec2.snapshots = [_snapshot("snap-a"), _snapshot("snap-b"), _snapshot("snap-c")]
    findings = _detect_snapshots(ec2)
    assert len(findings) == 1  # only snap-c is not locked
    assert ec2.locked_calls == [
        {"MaxResults": 1000},
        {"MaxResults": 1000, "NextToken": "page-2"},
    ]


class _FailingLocked(_FakeEc2):
    def describe_locked_snapshots(self, **kwargs: Any) -> dict[str, Any]:
        raise _denied("DescribeLockedSnapshots")


def test_failed_lock_lookup_is_not_read_as_not_locked() -> None:
    ec2 = _FailingLocked()
    ec2.snapshots = [_snapshot("snap-a")]
    with pytest.raises(ClientError):
        _detect_snapshots(ec2)


def _moto_old_snapshot(session: boto3.Session) -> str:
    ec2 = session.client("ec2", region_name=REGION)
    vol = ec2.create_volume(AvailabilityZone=f"{REGION}a", Size=8, VolumeType="gp3")
    snap = ec2.create_snapshot(VolumeId=vol["VolumeId"], Description="old")["SnapshotId"]
    ec2.delete_volume(VolumeId=vol["VolumeId"])
    return snap


def _moto_session() -> boto3.Session:
    return boto3.Session(
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
        aws_session_token="testing",
        region_name=REGION,
    )


def _later() -> Any:
    return patch.object(
        orphan_snapshot, "_now_utc", return_value=datetime.now(timezone.utc) + timedelta(days=200)
    )


@pytest.mark.parametrize("state", ["governance", "compliance", "compliance-cooloff"])
@mock_aws
def test_moto_locked_snapshot_is_not_reported(state: str, locked_snapshots: Any) -> None:
    session = _moto_session()
    snap = _moto_old_snapshot(session)
    locked_snapshots.pages[None] = {"Snapshots": [{"SnapshotId": snap, "LockState": state}]}
    with _later():
        findings = OrphanSnapshotDetector().detect(session, REGION, redact=False)
    assert snap not in {f.display_id for f in findings}
    assert findings  # moto's own old snapshots are still reported (control)


@mock_aws
def test_moto_expired_lock_is_reported(locked_snapshots: Any) -> None:
    session = _moto_session()
    snap = _moto_old_snapshot(session)
    locked_snapshots.pages[None] = {"Snapshots": [{"SnapshotId": snap, "LockState": "expired"}]}
    with _later():
        findings = OrphanSnapshotDetector().detect(session, REGION, redact=False)
    assert snap in {f.display_id for f in findings}


@mock_aws
def test_moto_lock_lookup_reads_two_pages_and_sends_the_expected_request(
    locked_snapshots: Any,
) -> None:
    session = _moto_session()
    snap = _moto_old_snapshot(session)
    locked_snapshots.pages[None] = {
        "Snapshots": [{"SnapshotId": "snap-unrelated", "LockState": "governance"}],
        "NextToken": "t2",
    }
    locked_snapshots.pages["t2"] = {
        "Snapshots": [{"SnapshotId": snap, "LockState": "compliance"}]
    }
    with _later():
        findings = OrphanSnapshotDetector().detect(session, REGION, redact=False)
    assert snap not in {f.display_id for f in findings}
    first, second = locked_snapshots.requests
    assert str(first["MaxResults"]) == "1000"
    assert "NextToken" not in first
    assert not any(key.startswith("SnapshotId") for key in first)
    assert second["NextToken"] == "t2" and str(second["MaxResults"]) == "1000"


@mock_aws
def test_moto_lock_lookup_error_records_the_check_as_failed(locked_snapshots: Any) -> None:
    session = _moto_session()
    snap = _moto_old_snapshot(session)
    locked_snapshots.error = _denied("DescribeLockedSnapshots")
    failed: list[dict[str, str]] = []
    with _later():
        findings, skipped = scan_region(
            session, REGION, [OrphanSnapshotDetector(), ElasticIpDetector()], failed=failed
        )
    assert skipped is None
    assert [f["detector_id"] for f in failed] == ["orphan_snapshot"]
    assert all(f.detector_id != "orphan_snapshot" for f in findings)
    assert snap not in {f.display_id for f in findings}


# ---------------------------------------------------------------------------
# Items 3, 4, 16: Elastic IPs
# ---------------------------------------------------------------------------


def _eip_findings(
    addresses: list[dict[str, Any]], redact: bool = False, meta: Any = None
) -> list[Finding]:
    ec2 = _FakeEc2()
    ec2.addresses = addresses
    if meta is not None:
        ec2.meta = meta
    return ElasticIpDetector().detect(_Session(ec2), REGION, redact=redact)  # type: ignore[arg-type]


def _address(**extra: Any) -> dict[str, Any]:
    return {"AllocationId": "eipalloc-1", "PublicIp": "198.51.100.7", "Domain": "vpc", **extra}


def test_service_managed_eip_costs_nothing_and_says_so() -> None:
    [managed] = _eip_findings([_address(ServiceManaged="alb")])
    assert managed.monthly_cost_usd == 0.0
    assert NO_COMMAND_EVIDENCE in managed.evidence
    assert not has_runnable_command(managed.exorcism_plan)
    assert "Estimated monthly savings: $0.00" in managed.exorcism_plan
    [plain] = _eip_findings([_address()])
    assert plain.monthly_cost_usd > 0
    assert NO_COMMAND_EVIDENCE not in plain.evidence
    assert has_runnable_command(plain.exorcism_plan)


def test_service_managed_eip_coroner_risk_does_not_call_the_release_low_risk() -> None:
    [managed] = _eip_findings([_address(ServiceManaged="alb")])
    risk = RuleBasedCoroner().explain(managed)["risk"]
    assert risk == "No release command is given: the address is managed by alb."
    assert "low-risk" not in risk


def test_service_managed_eip_is_left_out_of_the_cli_total(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    [managed] = _eip_findings([_address(ServiceManaged="alb")])
    [plain] = _eip_findings([_address(AllocationId="eipalloc-2")])
    result = ScanResult(
        findings=[managed, plain],
        regions_scanned=[REGION],
        regions_skipped=[],
        scanned_at="2026-01-02T03:04:05+00:00",
    )
    out = tmp_path / "r.json"
    monkeypatch.setattr("zombiescope.cli.scan_all", lambda *a, **k: result)
    monkeypatch.setattr(
        "sys.argv", ["zombiescope", "scan", "--regions", REGION, "--out", str(out)]
    )
    with pytest.raises(SystemExit):
        cli.main()
    err = capsys.readouterr().err
    assert f"Estimated monthly total: ${plain.monthly_cost_usd:.2f}" in err
    report = json.loads(out.read_text())
    by_id = {f["display_id"]: f for f in report["findings"]}
    assert by_id[managed.display_id]["monthly_cost_usd"] == 0.0
    assert sum(f["monthly_cost_usd"] for f in report["findings"]) == pytest.approx(
        plain.monthly_cost_usd
    )


def test_eip_coroner_risk_uses_the_release_page_wording() -> None:
    [finding] = _eip_findings([_address()])
    risk = RuleBasedCoroner().explain(finding)["risk"]
    assert (
        "A released address goes back to the pool. AWS says you might be able to "
        "recover it, but not if it was allocated to another account or recovery "
        "would exceed your Elastic IP quota." in risk
    )
    assert "you must allocate a new address" not in risk


def test_byoip_eip_coroner_does_not_say_aws_charges_for_it() -> None:
    [finding] = _eip_findings([_address(PublicIpv4Pool="ipv4pool-ec2-0123456789abcdef0")])
    assert finding.monthly_cost_usd == 0.0
    cause = RuleBasedCoroner().explain(finding)["cause_of_death"]
    assert (
        "AWS does not charge for BYOIP public IPv4 addresses (VPC pricing, Public "
        "IPv4 Address); this address is reported because it is not associated."
        in cause
    )
    assert "charges an hourly fee" not in cause
    [plain] = _eip_findings([_address()])
    assert "AWS charges an hourly fee for every public IPv4 address" in (
        RuleBasedCoroner().explain(plain)["cause_of_death"]
    )


def test_old_model_without_service_managed_warns_once(
    capsys: pytest.CaptureFixture[str],
) -> None:
    meta = _meta_without(("Address", "ServiceManaged"))
    for _ in range(3):
        _eip_findings([_address()], meta=meta)
    err = capsys.readouterr().err
    text = (
        "has no Address ServiceManaged field; Elastic IP addresses managed by AWS "
        "services cannot be recognised, so Elastic IP findings get no release "
        "command. Upgrade boto3/botocore."
    )
    assert err == f"botocore {REAL_BOTOCORE_VERSION} {text}\n"


def test_model_with_service_managed_does_not_warn(
    capsys: pytest.CaptureFixture[str],
) -> None:
    _eip_findings([_address()])
    assert capsys.readouterr().err == ""


# ---------------------------------------------------------------------------
# Item 5: stopped Spot Instances
# ---------------------------------------------------------------------------


def _stopped(
    instances: list[dict[str, Any]], scaling: Any = None, redact: bool = True
) -> list[Finding]:
    ec2 = _FakeEc2()
    ec2.instances = instances
    ec2.existing_volumes = [{"VolumeId": "vol-1", "Size": 8, "VolumeType": "gp3"}]

    class _Sess:
        def client(self, name: str, region_name: str | None = None) -> Any:
            if name == "autoscaling" and scaling is not None:
                return scaling
            if name in SCALING_SERVICES:
                return EMPTY_SCALING
            return ec2

    return StoppedInstanceDetector().detect(_Sess(), REGION, redact=redact)  # type: ignore[arg-type]


def _spot(**extra: Any) -> dict[str, Any]:
    inst = _instance("i-spot", 40)
    inst["InstanceLifecycle"] = "spot"
    inst["SpotInstanceRequestId"] = "sir-0abc1234"
    inst.update(extra)
    return inst


def test_stopped_spot_instance_has_no_command_and_no_cost() -> None:
    [finding] = _stopped([_spot()], redact=False)
    plan = finding.exorcism_plan
    assert not has_runnable_command(plan)
    assert "terminate-instances" not in plan
    assert "cancel-spot-instance-requests" not in plan
    assert "# Spot Instance from request sir-0abc1234 (InstanceLifecycle spot)." in plan
    assert (
        "# AWS: the request of a stopped Spot Instance is disabled (or cancelled "
        "if it expired).\n"
        "# Cancelling a disabled request makes the Spot service terminate the "
        "stopped instance;\n"
        "# volumes set to delete on termination are then deleted and cannot be "
        "recovered.\n"
        "# Terminating the instance instead re-opens a persistent request so that "
        "a new Spot\n"
        "# Instance can be launched. Snapshot the volumes you need before either "
        "step.\n"
        "# No command is given.\n" in plan
    )
    assert finding.monthly_cost_usd == 0.0
    assert NO_COMMAND_EVIDENCE in finding.evidence


def test_spot_request_id_is_redacted_like_other_ids() -> None:
    [finding] = _stopped([_spot()], redact=True)
    assert "sir-0abc1234" not in finding.exorcism_plan
    assert all("sir-0abc1234" not in line for line in finding.evidence)
    assert "# Spot Instance from request sir-" in finding.exorcism_plan


def test_on_demand_stopped_instance_is_unchanged() -> None:
    [finding] = _stopped([_instance("i-od", 40)], redact=False)
    assert any(
        line.strip().startswith("aws ec2 terminate-instances")
        for line in finding.exorcism_plan.splitlines()
    )
    assert finding.monthly_cost_usd > 0
    assert NO_COMMAND_EVIDENCE not in finding.evidence
    lifecycle = _instance("i-sched", 40)
    lifecycle["InstanceLifecycle"] = "scheduled"
    [other] = _stopped([lifecycle], redact=False)
    assert has_runnable_command(other.exorcism_plan)


# ---------------------------------------------------------------------------
# Item 6: Auto Scaling membership and warm pools
# ---------------------------------------------------------------------------


class _Pages:
    def __init__(self, page: dict[str, Any], record: list[dict[str, Any]]) -> None:
        self._page = page
        self._record = record

    def paginate(self, **kwargs: Any):
        self._record.append(kwargs)
        yield self._page


class _Scaling:
    """Stub Auto Scaling client: groups, warm pools by group name, or an error."""

    def __init__(
        self,
        groups: list[dict[str, Any]],
        warm: dict[str, list[dict[str, Any]]] | None = None,
        fail: str | None = None,
    ) -> None:
        self.groups = groups
        self.warm = warm or {}
        self.fail = fail
        self.group_calls: list[dict[str, Any]] = []
        self.warm_calls: list[dict[str, Any]] = []

    def get_paginator(self, name: str) -> Any:
        if self.fail == name:
            raise _denied(name)
        if name == "describe_auto_scaling_groups":
            return _Pages({"AutoScalingGroups": self.groups}, self.group_calls)
        if name == "describe_warm_pool":
            outer = self

            class _Warm:
                def paginate(self, **kwargs: Any):
                    outer.warm_calls.append(kwargs)
                    yield {"Instances": outer.warm.get(kwargs["AutoScalingGroupName"], [])}

            return _Warm()
        raise AssertionError(name)


def test_untagged_auto_scaling_group_member_is_not_reported() -> None:
    scaling = _Scaling(
        [{"AutoScalingGroupName": "web", "Instances": [{"InstanceId": "i-member"}]}]
    )
    findings = _stopped([_instance("i-member", 40), _instance("i-free", 40)], scaling)
    assert [f.display_id for f in findings] != []
    assert len(findings) == 1
    assert scaling.warm_calls == []  # no WarmPoolConfiguration, no DescribeWarmPool


def test_warm_pool_instance_is_not_reported() -> None:
    scaling = _Scaling(
        [
            {
                "AutoScalingGroupName": "pooled",
                "Instances": [],
                "WarmPoolConfiguration": {"PoolState": "Stopped"},
            },
            {"AutoScalingGroupName": "plain", "Instances": []},
        ],
        warm={"pooled": [{"InstanceId": "i-warm"}]},
    )
    findings = _stopped([_instance("i-warm", 40), _instance("i-free", 40)], scaling)
    assert len(findings) == 1
    assert scaling.warm_calls == [{"AutoScalingGroupName": "pooled"}]


def test_instance_with_the_group_tag_is_still_skipped() -> None:
    tagged = _instance("i-tag", 40, [{"Key": "aws:autoscaling:groupName", "Value": "web"}])
    assert _stopped([tagged], _Scaling([])) == []


def test_auto_scaling_is_read_once_and_only_for_a_stopped_candidate() -> None:
    scaling = _Scaling([])
    assert len(_stopped([_instance("i-a", 40), _instance("i-b", 40)], scaling)) == 2
    assert len(scaling.group_calls) == 1
    scaling = _Scaling([])
    assert _stopped([], scaling) == []
    assert scaling.group_calls == []


@pytest.mark.parametrize("failing", ["describe_auto_scaling_groups", "describe_warm_pool"])
def test_auto_scaling_error_fails_the_check(failing: str) -> None:
    scaling = _Scaling(
        [{"AutoScalingGroupName": "w", "Instances": [], "WarmPoolConfiguration": {}}],
        fail=failing,
    )
    # WarmPoolConfiguration {} is falsy; give it content for the warm pool case.
    scaling.groups[0]["WarmPoolConfiguration"] = {"PoolState": "Stopped"}
    with pytest.raises(ClientError):
        _stopped([_instance("i-a", 40)], scaling)


def test_auto_scaling_request_names_exist_in_the_model() -> None:
    client = boto3.client(
        "autoscaling",
        region_name=REGION,
        aws_access_key_id="x",
        aws_secret_access_key="y",
    )
    model = client.meta.service_model
    assert "AutoScalingGroupName" in model.operation_model("DescribeWarmPool").input_shape.members
    assert client.can_paginate("describe_auto_scaling_groups")
    assert client.can_paginate("describe_warm_pool")
    groups = model.shape_for("AutoScalingGroup").members
    assert "WarmPoolConfiguration" in groups and "Instances" in groups


@mock_aws
def test_moto_auto_scaling_error_is_recorded_as_a_failed_check() -> None:
    session = _moto_session()

    def raiser(**kwargs: Any) -> None:
        raise _denied("DescribeAutoScalingGroups")

    session.events.register("before-call.autoscaling.DescribeAutoScalingGroups", raiser)
    ec2 = session.client("ec2", region_name=REGION)
    image = ec2.describe_images(Owners=["amazon"])["Images"][0]["ImageId"]
    run = ec2.run_instances(ImageId=image, MinCount=1, MaxCount=1)
    iid = run["Instances"][0]["InstanceId"]
    ec2.stop_instances(InstanceIds=[iid])
    failed: list[dict[str, str]] = []
    findings, skipped = scan_region(
        session, REGION, [StoppedInstanceDetector(), ElasticIpDetector()], failed=failed
    )
    assert skipped is None
    assert [f["detector_id"] for f in failed] == ["stopped_instance"]
    assert all(f.detector_id != "stopped_instance" for f in findings)


# ---------------------------------------------------------------------------
# Item 7: DLM wording is also covered in test_review12; item 8 and 13: coroner
# ---------------------------------------------------------------------------

RECYCLE_BIN_BILLING = (
    "While it is in the Recycle Bin it is billed at the same rate, so the savings "
    "start when the retention period ends."
)


def _coroner_text(detector_id: str, age_days: int = 0) -> dict[str, Any]:
    finding = Finding(
        detector_id=detector_id,
        resource_type="AWS::Test::Resource",
        display_id="x-demo0001",
        region=REGION,
        size_label="8 GiB",
        age_days=age_days,
        evidence=["e"],
        monthly_cost_usd=1.0,
    )
    return RuleBasedCoroner().explain(finding)


@pytest.mark.parametrize("detector_id", ["ebs_unattached", "orphan_snapshot"])
def test_recycle_bin_text_says_it_is_billed(detector_id: str) -> None:
    risk = _coroner_text(detector_id, 100)["risk"]
    assert "Recycle Bin" in risk
    assert RECYCLE_BIN_BILLING in risk


def test_nat_coroner_does_not_say_likely_abandoned() -> None:
    sentence = (
        "Less than 1 MiB was sent out through it to destinations in the last 14 "
        "days (BytesOutToDestination); check whether anything still routes "
        "through it."
    )
    for age in (0, 30):
        text = _coroner_text("nat_gateway", age)["cause_of_death"]
        assert sentence in text
        assert "likely abandoned" not in text
    source = (ROOT / "scanner/zombiescope/coroner/rule_based.py").read_text(encoding="utf-8")
    assert "likely abandoned" not in source


# ---------------------------------------------------------------------------
# Item 9, 11, 12: text
# ---------------------------------------------------------------------------


def test_fast_launch_comment_and_readme() -> None:
    source = (ROOT / "scanner/zombiescope/detectors/orphan_snapshot.py").read_text(
        encoding="utf-8"
    )
    assert "EC2 owns them" not in source
    assert "made by EC2 Fast Launch (tag CreatedBy = EC2 Fast Launch)" in " ".join(
        source.replace("#", " ").split()
    )
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "the AWS page does not say whether you may delete them" in readme
    assert "made by EC2 Fast Launch" in readme


def test_readme_says_protection_stops_the_plan_and_backups_stay() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert (
        "If termination or deletion protection is on, the plan stops at the delete; "
        "the backup snapshots it made stay and keep costing."
        in readme
    )
    assert "until you delete" not in readme


def test_readme_lists_new_permissions_and_cases() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "`ec2:DescribeLockedSnapshots`" in readme
    assert "`autoscaling:DescribeWarmPool`" in readme
    assert "AWS lists several causes, among them:" in readme
    assert "AWS lists these causes" not in readme
    assert "Locked snapshots (EBS snapshot lock: compliance, governance or cooling-off)" in readme
    assert "AWS refuses to delete a load balancer with deletion protection on" in readme
    assert "has no NatGateway AvailabilityMode field" in readme
    assert "has no Address ServiceManaged field" in readme


def test_load_balancer_plan_header_mentions_protection_and_endpoint_service() -> None:
    plan = LoadBalancerDetector.exorcism("arn-x", REGION, cost=16.0)
    flat = plan.replace("\n# ", " ")
    assert (
        "AWS refuses to delete a load balancer with deletion protection on, or a "
        "Network Load Balancer in use by another service (for example a VPC "
        "endpoint service)." in flat
    )
    assert has_runnable_command(plan)


# ---------------------------------------------------------------------------
# Item 10: filter names sent to AWS
# ---------------------------------------------------------------------------


class _RecordingEc2(_FakeEc2):
    def __init__(self) -> None:
        super().__init__()
        self.paginate_calls: dict[str, list[dict[str, Any]]] = {}

    def get_paginator(self, name: str) -> Any:
        pager = super().get_paginator(name)
        inner = pager.paginate

        def paginate(**kwargs: Any) -> Any:
            self.paginate_calls.setdefault(name, []).append(kwargs)
            return inner(**kwargs)

        pager.paginate = paginate  # type: ignore[method-assign]
        return pager


def test_filters_sent_for_instances_volumes_nat_gateways_and_regions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ec2 = _RecordingEc2()
    ec2.volumes = [_volume("vol-x", _days_ago(40))]
    ec2.instances = [_instance("i-x", 40)]
    ec2.existing_volumes = [{"VolumeId": "vol-1", "Size": 8, "VolumeType": "gp3"}]
    session = _Session(ec2)
    StoppedInstanceDetector().detect(session, REGION)  # type: ignore[arg-type]
    EbsUnattachedDetector().detect(session, REGION)  # type: ignore[arg-type]
    assert ec2.paginate_calls["describe_instances"] == [
        {"Filters": [{"Name": "instance-state-name", "Values": ["stopped"]}]}
    ]
    assert ec2.paginate_calls["describe_volumes"] == [
        {"Filters": [{"Name": "status", "Values": ["available"]}]}
    ]

    nat = _NatSess(_nat())
    NatGatewayDetector().detect(nat, REGION)  # type: ignore[arg-type]
    assert nat.ec2.paginate_calls == [
        {"Filters": [{"Name": "state", "Values": ["available"]}]}
    ]

    class _Regions:
        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []

        def describe_regions(self, **kwargs: Any) -> dict[str, Any]:
            self.calls.append(kwargs)
            return {"Regions": [{"RegionName": "us-east-1"}, {"RegionName": "eu-west-1"}]}

    regions = _Regions()
    monkeypatch.setattr(cli.boto3, "client", lambda *a, **k: regions)
    assert cli._discover_regions() == ["eu-west-1", "us-east-1"]
    assert regions.calls == [
        {"Filters": [{"Name": "opt-in-status", "Values": ["opt-in-not-required", "opted-in"]}]}
    ]


# ---------------------------------------------------------------------------
# Item 14: price refresh prefers the zonal NAT gateway usage type
# ---------------------------------------------------------------------------


def _load_refresh_prices() -> Any:
    spec = importlib.util.spec_from_file_location(
        "refresh_prices_under_test", ROOT / "scanner/tools/refresh_prices.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _nat_index(usage_prices: dict[str, str]) -> dict[str, Any]:
    products: dict[str, Any] = {}
    on_demand: dict[str, Any] = {}
    for n, (usage, price) in enumerate(usage_prices.items()):
        sku = f"SKU{n}"
        products[sku] = {
            "productFamily": "NAT Gateway",
            "attributes": {"locationType": "AWS Region", "usagetype": usage},
        }
        on_demand[sku] = {
            f"{sku}.T": {
                "priceDimensions": {
                    f"{sku}.T.D": {"unit": "Hrs", "pricePerUnit": {"USD": price}}
                }
            }
        }
    return {"products": products, "terms": {"OnDemand": on_demand}}


@pytest.mark.parametrize("order", [0, 1])
def test_nat_price_prefers_the_zonal_usage_type(order: int) -> None:
    module = _load_refresh_prices()
    items = [("USE1-RegionalNatGateway-Hours", "0.07"), ("USE1-NatGateway-Hours", "0.045")]
    if order:
        items.reverse()
    assert module._extract_nat_price(_nat_index(dict(items))) == 0.045


def test_nat_price_falls_back_to_regional_when_there_is_no_zonal_one() -> None:
    module = _load_refresh_prices()
    index = _nat_index({"USE1-RegionalNatGateway-Hours": "0.07"})
    assert module._extract_nat_price(index) == 0.07
