"""
Seventh review: false zombies (Lambda / redirect-only ALBs, gateway LBs,
provisioning LBs, young NAT gateways), cost-estimate disclosure, NAT Elastic IP
release step, and plan hygiene (ASCII only, --no-cli-pager on every aws command).
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import boto3
import pytest
from botocore.client import BaseClient
from botocore.exceptions import ClientError
from moto import mock_aws
from unittest.mock import patch

from zombiescope.detectors import nat_gateway as nat_module
from zombiescope.detectors.base import Finding
from zombiescope.detectors.ebs_unattached import (
    PROVISIONED_PERF_NOTE,
    EbsUnattachedDetector,
)
from zombiescope.detectors.elastic_ip import ElasticIpDetector
from zombiescope.detectors.load_balancer import LoadBalancerDetector
from zombiescope.detectors.nat_gateway import NatGatewayDetector
from zombiescope.detectors.orphan_snapshot import (
    SNAPSHOT_COST_NOTE,
    OrphanSnapshotDetector,
)
from zombiescope.detectors.stopped_instance import StoppedInstanceDetector
from zombiescope.scan import scan_region

from .scaling_stub import EMPTY_SCALING, SCALING_SERVICES
REGION = "us-east-1"
DEMO_REPORT_PATH = (
    Path(__file__).parent.parent.parent / "web" / "public" / "demo" / "report.json"
)


def _session(region: str = REGION) -> boto3.Session:
    return boto3.Session(
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
        aws_session_token="testing",
        region_name=region,
    )


_real_api_call = BaseClient._make_api_call


def _fail_operation(operation: str, code: str = "InternalError"):
    def fake(self, operation_name, api_params):
        if operation_name == operation:
            raise ClientError({"Error": {"Code": code, "Message": "boom"}}, operation_name)
        return _real_api_call(self, operation_name, api_params)

    return patch.object(BaseClient, "_make_api_call", fake)


def _subnets(ec2: Any) -> tuple[str, list[str]]:
    vpc_id = ec2.create_vpc(CidrBlock="10.0.0.0/16")["Vpc"]["VpcId"]
    ids = []
    for i, az in enumerate((f"{REGION}a", f"{REGION}b")):
        s = ec2.create_subnet(VpcId=vpc_id, CidrBlock=f"10.0.{i}.0/24", AvailabilityZone=az)
        ids.append(s["Subnet"]["SubnetId"])
    return vpc_id, ids


# ---------------------------------------------------------------------------
# Item 1: load balancers, fake elbv2 client
# ---------------------------------------------------------------------------

class _FakePaginator:
    def __init__(self, fn: Any) -> None:
        self._fn = fn

    def paginate(self, **kwargs: Any):
        yield self._fn(**kwargs)


class _FakeElbv2:
    def __init__(
        self,
        lbs: list[dict[str, Any]],
        target_groups: list[dict[str, Any]] | None = None,
        health: list[dict[str, Any]] | None = None,
    ) -> None:
        self.lbs = lbs
        self.target_groups = target_groups or []
        self.health = health or []
        self.listeners: list[dict[str, Any]] = []
        self.rules: list[dict[str, Any]] = []
        self.fail_rules = False

    def get_paginator(self, name: str) -> _FakePaginator:
        def rules(**kw: Any) -> dict[str, Any]:
            if self.fail_rules:
                raise ClientError({"Error": {"Code": "InternalError"}}, "DescribeRules")
            return {"Rules": self.rules}

        fns = {
            "describe_load_balancers": lambda **kw: {"LoadBalancers": self.lbs},
            "describe_target_groups": lambda **kw: {"TargetGroups": self.target_groups},
            "describe_listeners": lambda **kw: {"Listeners": self.listeners},
            "describe_rules": rules,
        }
        return _FakePaginator(fns[name])

    def describe_tags(self, **kwargs: Any) -> dict[str, Any]:
        return {"TagDescriptions": [{"Tags": []}]}

    def describe_target_groups(self, **kwargs: Any) -> dict[str, Any]:
        return {"TargetGroups": self.target_groups}

    def describe_target_health(self, **kwargs: Any) -> dict[str, Any]:
        return {"TargetHealthDescriptions": self.health}


class _FakeSession:
    def __init__(self, client: Any) -> None:
        self._client = client

    def client(self, name: str, region_name: str | None = None) -> Any:
        if name in SCALING_SERVICES:
            return EMPTY_SCALING
        return self._client


def _lb(name: str = "lb", lb_type: str = "application", state: str = "active") -> dict[str, Any]:
    return {
        "LoadBalancerArn": f"arn:aws:elasticloadbalancing:{REGION}:111111111111:loadbalancer/app/{name}/1",
        "LoadBalancerName": name,
        "Type": lb_type,
        "State": {"Code": state},
    }


_TG = [{"TargetGroupArn": "arn:tg/1"}]


def _detect(client: _FakeElbv2) -> list[Finding]:
    return LoadBalancerDetector()._detect_elbv2(_FakeSession(client), REGION)  # type: ignore[arg-type]


def test_lambda_target_with_health_check_disabled_is_in_use() -> None:
    client = _FakeElbv2(
        [_lb()],
        _TG,
        [{"Target": {"Id": "arn:lambda"},
          "TargetHealth": {"State": "unavailable", "Reason": "Target.HealthCheckDisabled"}}],
    )
    assert _detect(client) == []


def test_unavailable_target_with_other_reason_is_not_idle_either() -> None:
    # Changed on purpose (review 8, item 1): only "unused" and "draining"
    # targets count as idle, so any other registered state keeps the LB alive.
    client = _FakeElbv2(
        [_lb()],
        _TG,
        [{"Target": {"Id": "i-1"},
          "TargetHealth": {"State": "unavailable", "Reason": "Target.NotRegistered"}}],
    )
    assert _detect(client) == []


def test_target_group_with_all_targets_unhealthy_is_not_a_finding() -> None:
    # Changed on purpose (review 8, item 1): the load balancer fails open and
    # routes to unhealthy targets. Was ..._is_still_a_finding.
    client = _FakeElbv2(
        [_lb()],
        _TG,
        [
            {"Target": {"Id": "i-1"}, "TargetHealth": {"State": "unhealthy"}},
            {"Target": {"Id": "i-2"}, "TargetHealth": {"State": "unhealthy"}},
        ],
    )
    assert _detect(client) == []


def test_unhealthy_plus_draining_mix_is_not_a_finding() -> None:
    client = _FakeElbv2(
        [_lb()],
        _TG,
        [
            {"Target": {"Id": "i-1"}, "TargetHealth": {"State": "unhealthy"}},
            {"Target": {"Id": "i-2"}, "TargetHealth": {"State": "draining"}},
        ],
    )
    assert _detect(client) == []


def test_gateway_load_balancer_is_skipped() -> None:
    assert _detect(_FakeElbv2([_lb("gw", "gateway")])) == []


def test_provisioning_load_balancer_is_skipped() -> None:
    assert _detect(_FakeElbv2([_lb("new", "application", "provisioning")])) == []
    assert _detect(_FakeElbv2([_lb("new2", "network", "provisioning")])) == []
    # Control: the same LB once active is reported.
    assert len(_detect(_FakeElbv2([_lb("old", "application", "active")]))) == 1


# ---------------------------------------------------------------------------
# Item 1: redirect / fixed-response ALB, moto
# ---------------------------------------------------------------------------

def _empty_alb(session: boto3.Session, name: str = "static-alb") -> str:
    ec2 = session.client("ec2", region_name=REGION)
    _, subnet_ids = _subnets(ec2)
    return session.client("elbv2", region_name=REGION).create_load_balancer(
        Name=name, Subnets=subnet_ids, Type="application", Scheme="internal"
    )["LoadBalancers"][0]["LoadBalancerArn"]


_REDIRECT = {
    "Type": "redirect",
    "RedirectConfig": {"Protocol": "HTTPS", "Port": "443", "StatusCode": "HTTP_301"},
}
_FIXED = {
    "Type": "fixed-response",
    "FixedResponseConfig": {"StatusCode": "200", "ContentType": "text/plain",
                            "MessageBody": "ok"},
}


@mock_aws
def test_alb_without_target_groups_but_redirect_listener_is_not_a_zombie() -> None:
    session = _session()
    arn = _empty_alb(session)
    session.client("elbv2", region_name=REGION).create_listener(
        LoadBalancerArn=arn, Protocol="HTTP", Port=80, DefaultActions=[_REDIRECT]
    )
    assert LoadBalancerDetector().detect(session, REGION) == []


@mock_aws
def test_alb_without_target_groups_but_fixed_response_default_is_not_a_zombie() -> None:
    session = _session()
    arn = _empty_alb(session)
    session.client("elbv2", region_name=REGION).create_listener(
        LoadBalancerArn=arn, Protocol="HTTP", Port=80, DefaultActions=[_FIXED]
    )
    assert LoadBalancerDetector().detect(session, REGION) == []


def _alb_client_with_listener(
    default_actions: list[dict[str, Any]], rule_actions: list[dict[str, Any]]
) -> _FakeElbv2:
    client = _FakeElbv2([_lb()])
    client.listeners = [{"ListenerArn": "arn:l/1", "DefaultActions": default_actions}]
    client.rules = [{"Actions": rule_actions}]
    return client


def test_alb_without_target_groups_but_fixed_response_rule_is_not_a_zombie() -> None:
    client = _alb_client_with_listener(
        [{"Type": "authenticate-oidc"}], [{"Type": "fixed-response"}]
    )
    assert _detect(client) == []


def test_alb_without_target_groups_but_redirect_rule_is_not_a_zombie() -> None:
    client = _alb_client_with_listener([{"Type": "authenticate-oidc"}], [{"Type": "redirect"}])
    assert _detect(client) == []


def test_alb_without_target_groups_and_only_other_actions_is_a_finding() -> None:
    client = _alb_client_with_listener([{"Type": "authenticate-oidc"}], [{"Type": "authenticate-cognito"}])
    assert len(_detect(client)) == 1


def test_rule_lookup_failure_propagates_and_gives_no_finding() -> None:
    client = _alb_client_with_listener([{"Type": "authenticate-oidc"}], [])
    client.fail_rules = True
    with pytest.raises(ClientError):
        _detect(client)


@mock_aws
def test_alb_without_target_groups_and_without_listeners_is_a_finding() -> None:
    session = _session()
    _empty_alb(session)
    assert len(LoadBalancerDetector().detect(session, REGION)) == 1


@mock_aws
def test_listener_lookup_failure_records_detector_failed_and_no_finding() -> None:
    session = _session()
    _empty_alb(session)
    failed: list[dict[str, str]] = []
    with _fail_operation("DescribeListeners"):
        with pytest.raises(ClientError):
            LoadBalancerDetector().detect(session, REGION)
        findings, skipped = scan_region(
            session, REGION, [LoadBalancerDetector(), ElasticIpDetector()], failed=failed
        )
    assert findings == []
    assert skipped is None
    assert [f["detector_id"] for f in failed] == ["load_balancer"]


# ---------------------------------------------------------------------------
# Item 3: cost evidence
# ---------------------------------------------------------------------------

@mock_aws
def test_orphan_snapshot_finding_has_cost_note() -> None:
    session = _session()
    ec2 = session.client("ec2", region_name=REGION)
    vol = ec2.create_volume(AvailabilityZone=f"{REGION}a", Size=20, VolumeType="gp3")["VolumeId"]
    snap = ec2.create_snapshot(VolumeId=vol)["SnapshotId"]
    ec2.delete_volume(VolumeId=vol)
    later = datetime.now(timezone.utc) + timedelta(days=100)
    with patch("zombiescope.detectors.orphan_snapshot._now_utc", return_value=later):
        findings = [
            f for f in OrphanSnapshotDetector().detect(session, REGION, redact=False)
            if f.display_id == snap
        ]
    assert len(findings) == 1
    assert SNAPSHOT_COST_NOTE in findings[0].evidence
    joined = " ".join(findings[0].evidence)
    assert "full source volume size" in joined and "blocks stored" in joined


def _create_volume(ec2: Any, **kwargs: Any) -> str:
    return ec2.create_volume(AvailabilityZone=f"{REGION}a", **kwargs)["VolumeId"]


@mock_aws
def test_unattached_volume_notes_for_provisioned_performance() -> None:
    session = _session()
    ec2 = session.client("ec2", region_name=REGION)
    _create_volume(ec2, Size=10, VolumeType="io1", Iops=500)
    _create_volume(ec2, Size=10, VolumeType="io2", Iops=500)
    _create_volume(ec2, Size=10, VolumeType="gp3", Iops=4000)
    _create_volume(ec2, Size=10, VolumeType="gp3", Iops=3000, Throughput=250)
    _create_volume(ec2, Size=10, VolumeType="gp3", Iops=3000, Throughput=125)
    _create_volume(ec2, Size=10, VolumeType="gp2")
    findings = EbsUnattachedDetector().detect(session, REGION)
    assert len(findings) == 6
    noted = sorted(
        next(e for e in f.evidence if e.startswith("Volume type: ")) for f in findings
        if PROVISIONED_PERF_NOTE in f.evidence
    )
    assert noted == [
        "Volume type: gp3",
        "Volume type: gp3",
        "Volume type: io1",
        "Volume type: io2",
    ]
    quiet = [f for f in findings if PROVISIONED_PERF_NOTE not in f.evidence]
    assert len(quiet) == 2
    assert all("charges are not included" not in " ".join(f.evidence) for f in quiet)


@mock_aws
def test_stopped_instance_with_io1_volume_has_note_and_gp2_does_not() -> None:
    session = _session()
    ec2 = session.client("ec2", region_name=REGION)
    ami = ec2.describe_images(Owners=["amazon"])["Images"][0]["ImageId"]
    for dev_type, extra in (("io1", {"Iops": 500}), ("gp2", {})):
        inst = ec2.run_instances(
            ImageId=ami, MinCount=1, MaxCount=1, InstanceType="t2.micro",
            BlockDeviceMappings=[{
                "DeviceName": "/dev/sdf",
                "Ebs": {"VolumeSize": 10, "VolumeType": "gp2"},
            }],
        )["Instances"][0]["InstanceId"]
        if dev_type == "io1":
            # moto's RunInstances ignores Iops, so switch the volume afterwards.
            desc = ec2.describe_instances(InstanceIds=[inst])["Reservations"][0]["Instances"][0]
            for bdm in desc["BlockDeviceMappings"]:
                if bdm["DeviceName"] == "/dev/sdf":
                    ec2.modify_volume(
                        VolumeId=bdm["Ebs"]["VolumeId"], VolumeType="io1", **extra
                    )
        ec2.stop_instances(InstanceIds=[inst])
    findings = StoppedInstanceDetector().detect(session, REGION)
    assert len(findings) == 2
    with_note = [f for f in findings if PROVISIONED_PERF_NOTE in f.evidence]
    assert len(with_note) == 1


def test_perf_note_on_stopped_instance_evidence_builder() -> None:
    ev = StoppedInstanceDetector.build_evidence(
        REGION, [10.0, 10.0], ["gp3", "io2"], 5, True, 0, [(6000, None), (1000, None)]
    )
    assert ev.count(PROVISIONED_PERF_NOTE) == 1
    ev = StoppedInstanceDetector.build_evidence(REGION, [10.0], ["gp3"], 5, True, 0, [(3000, 125)])
    assert PROVISIONED_PERF_NOTE not in ev


def test_price_table_and_readme_disclose_estimate_bias() -> None:
    root = Path(__file__).parent.parent.parent
    note = json.loads(
        (root / "scanner" / "zombiescope" / "prices" / "ebs.json").read_text(encoding="utf-8")
    )["note"]
    assert "IOPS" in note and "blocks stored" in note
    readme = (root / "README.md").read_text(encoding="utf-8")
    assert "How costs are estimated" in readme


# ---------------------------------------------------------------------------
# Item 8: young NAT gateways
# ---------------------------------------------------------------------------

def _make_nat(session: boto3.Session) -> str:
    ec2 = session.client("ec2", region_name=REGION)
    _, subnet_ids = _subnets(ec2)
    alloc = ec2.allocate_address(Domain="vpc")["AllocationId"]
    nat = ec2.create_nat_gateway(SubnetId=subnet_ids[0], AllocationId=alloc)
    return alloc


@mock_aws
def test_nat_gateway_younger_than_14_days_is_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    session = _session()
    _make_nat(session)
    for days, expected in ((1, 0), (13, 0), (15, 1)):
        monkeypatch.setattr(
            nat_module, "_now_utc",
            lambda d=days: datetime.now(timezone.utc) + timedelta(days=d),
        )
        with patch.object(NatGatewayDetector, "_get_total_bytes", return_value=0):
            assert len(NatGatewayDetector().detect(session, REGION)) == expected, days


# ---------------------------------------------------------------------------
# Item 5: NAT Elastic IP release step
# ---------------------------------------------------------------------------

@mock_aws
def test_nat_plan_lists_allocation_and_has_commented_release_step() -> None:
    session = _session()
    alloc = _make_nat(session)
    with patch.object(NatGatewayDetector, "_get_total_bytes", return_value=0):
        [finding] = NatGatewayDetector().detect(session, REGION, redact=False)
    plan = finding.exorcism_plan
    assert alloc in plan
    assert plan.index("aws ec2 wait nat-gateway-deleted") > plan.index("aws ec2 delete-nat-gateway")
    release_at = plan.index("aws ec2 release-address")
    assert release_at > plan.index("aws ec2 wait nat-gateway-deleted")
    release_line_start = plan.rfind("\n", 0, release_at) + 1
    assert plan[release_line_start:release_at].lstrip().startswith("#")
    assert "WARNING" in plan and "a released address goes back to the pool" in plan  # item 6a
    # No uncommented release-address line.
    for line in plan.splitlines():
        if "release-address" in line:
            assert line.lstrip().startswith("#")


def test_nat_plan_without_allocation_ids_uses_placeholder() -> None:
    plan = NatGatewayDetector.exorcism("nat-x", REGION, cost=1.0)
    assert "<allocation-id>" in plan


# ---------------------------------------------------------------------------
# Item 9: ASCII plans, --no-cli-pager on every aws command
# ---------------------------------------------------------------------------

_AWS_CMD = re.compile(r"(?<![\w-])aws (ec2|elb|elbv2)\b")


def _logical_lines(plan: str) -> list[str]:
    """Join backslash-continued lines (also inside commented-out commands)."""
    out: list[str] = []
    cur = ""
    for raw in plan.splitlines():
        line = raw.strip()
        if line.startswith("#"):
            line = line.lstrip("#").strip()
        cur = f"{cur} {line}".strip() if cur else line
        if cur.endswith("\\"):
            cur = cur[:-1].rstrip()
            continue
        out.append(cur)
        cur = ""
    if cur:
        out.append(cur)
    return out


def _assert_plan_clean(label: str, plan: str) -> None:
    assert plan.isascii(), f"{label}: plan contains non-ASCII characters"
    commands = [ln for ln in _logical_lines(plan) if _AWS_CMD.search(ln)]
    assert commands, f"{label}: no aws command found"
    for ln in commands:
        assert "--no-cli-pager" in ln, f"{label}: missing --no-cli-pager in {ln!r}"


def test_logical_lines_helper_detects_missing_flag() -> None:
    bad = "aws ec2 delete-volume \\\n  --volume-id vol-1\n"
    assert not all("--no-cli-pager" in ln for ln in _logical_lines(bad) if _AWS_CMD.search(ln))


def test_demo_plans_are_ascii_and_have_no_cli_pager() -> None:
    report = json.loads(DEMO_REPORT_PATH.read_text(encoding="utf-8"))
    assert len(report["findings"]) == 19
    for f in report["findings"]:
        _assert_plan_clean(f["display_id"], f["exorcism_plan"])


@mock_aws
@pytest.mark.parametrize("redact", [True, False])
def test_moto_scan_plans_are_ascii_and_have_no_cli_pager(redact: bool) -> None:
    session = _session()
    ec2 = session.client("ec2", region_name=REGION)
    elbv2 = session.client("elbv2", region_name=REGION)
    elb = session.client("elb", region_name=REGION)

    _create_volume(ec2, Size=10, VolumeType="gp2")
    ec2.allocate_address(Domain="vpc")

    ami = ec2.describe_images(Owners=["amazon"])["Images"][0]["ImageId"]
    inst = ec2.run_instances(
        ImageId=ami, MinCount=1, MaxCount=1, InstanceType="t2.micro",
        BlockDeviceMappings=[{
            "DeviceName": "/dev/sdf",
            "Ebs": {"VolumeSize": 10, "DeleteOnTermination": False},
        }],
    )["Instances"][0]["InstanceId"]
    ec2.stop_instances(InstanceIds=[inst])

    vol = _create_volume(ec2, Size=5)
    ec2.create_snapshot(VolumeId=vol)
    ec2.delete_volume(VolumeId=vol)

    _, subnet_ids = _subnets(ec2)
    elbv2.create_load_balancer(Name="alb1", Subnets=subnet_ids, Type="application")
    elb.create_load_balancer(
        LoadBalancerName="clb1",
        Listeners=[{"Protocol": "HTTP", "LoadBalancerPort": 80,
                    "InstanceProtocol": "HTTP", "InstancePort": 80}],
        Subnets=subnet_ids,
    )
    alloc = ec2.allocate_address(Domain="vpc")["AllocationId"]
    ec2.create_nat_gateway(SubnetId=subnet_ids[0], AllocationId=alloc)

    detectors = [
        EbsUnattachedDetector(), ElasticIpDetector(), StoppedInstanceDetector(),
        OrphanSnapshotDetector(), LoadBalancerDetector(), NatGatewayDetector(),
    ]
    later = datetime.now(timezone.utc) + timedelta(days=100)
    plans: dict[str, str] = {}
    with patch("zombiescope.detectors.orphan_snapshot._now_utc", return_value=later), patch.object(
        NatGatewayDetector, "_get_total_bytes", return_value=0
    ):
        for det in detectors:
            for f in det.detect(session, REGION, redact=redact):  # type: ignore[call-arg]
                plans[f"{f.detector_id}:{f.display_id}"] = f.exorcism_plan
    kinds = {k.split(":")[0] for k in plans}
    assert kinds == {
        "ebs_unattached", "elastic_ip", "stopped_instance",
        "orphan_snapshot", "load_balancer", "nat_gateway",
    }
    for label, plan in plans.items():
        _assert_plan_clean(label, plan)
