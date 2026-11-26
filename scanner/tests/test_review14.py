"""
Fourteenth round (thirteenth independent review): NAT gateway metric name and
regional NAT gateways, resources managed by AWS services, service-managed
Elastic IPs, and the wording of release and deletion warnings.

No test calls AWS: moto or stubbed clients only.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import boto3
import pytest
from moto import mock_aws

import zombiescope.detectors.base as base
from zombiescope.detectors import nat_gateway
from zombiescope.detectors.elastic_ip import ElasticIpDetector
from zombiescope.detectors.nat_gateway import NatGatewayDetector
from zombiescope.detectors.orphan_snapshot import OrphanSnapshotDetector

from .test_review8 import (
    REGION,
    _FakeEc2,
    _Session,
    _instance,
    _stopped_findings,
    _volume,
    real_age_floors,  # noqa: F401  (fixture)
)
from .test_review10 import _snapshot, _snapshot_findings
from .scaling_stub import EC2_META
from .test_review8 import EbsUnattachedDetector, _days_ago


# ---------------------------------------------------------------------------
# Items 1 and 2: NAT gateway metric name and regional gateways
# ---------------------------------------------------------------------------


class _Pager:
    def __init__(self, nat: dict[str, Any]) -> None:
        self._nat = nat

    def paginate(self, **kwargs: Any):
        yield {"NatGateways": [self._nat]}


class _NatEc2:
    # The real botocore model (fourteenth review, item 1: the detector reads it).
    meta = EC2_META

    def __init__(self, nat: dict[str, Any]) -> None:
        self._nat = nat

    def get_paginator(self, name: str) -> _Pager:
        return _Pager(self._nat)


class _Cw:
    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []

    def get_metric_data(self, **kwargs: Any) -> dict[str, Any]:
        self.requests.append(kwargs)
        return {
            "MetricDataResults": [{"Id": "nat_bytes", "StatusCode": "Complete", "Values": []}]
        }


class _NatSession:
    def __init__(self, nat: dict[str, Any], cw: _Cw) -> None:
        self._nat = nat
        self._cw = cw

    def client(self, name: str, region_name: str | None = None) -> Any:
        return _NatEc2(self._nat) if name == "ec2" else self._cw


def _nat(**extra: Any) -> dict[str, Any]:
    return {
        "NatGatewayId": "nat-0abc",
        "State": "available",
        "CreateTime": datetime.now(timezone.utc) - timedelta(days=60),
        "Tags": [],
        **extra,
    }


def test_get_metric_data_uses_the_real_metric_name() -> None:
    cw = _Cw()
    findings = NatGatewayDetector().detect(_NatSession(_nat(), cw), REGION)  # type: ignore[arg-type]
    assert len(findings) == 1
    [request] = cw.requests
    [query] = request["MetricDataQueries"]
    metric = query["MetricStat"]["Metric"]
    assert metric["MetricName"] == "BytesOutToDestination"
    assert metric["Namespace"] == "AWS/NATGateway"
    assert metric["Dimensions"] == [{"Name": "NatGatewayId", "Value": "nat-0abc"}]


def test_nat_source_has_no_prefixed_metric_name() -> None:
    from pathlib import Path

    text = Path(nat_gateway.__file__).read_text(encoding="utf-8")
    assert "NatGatewayBytesOutToDestination" not in text


def _moto_nat(metric_name: str | None) -> tuple[boto3.Session, str, datetime]:
    """A moto NAT gateway plus 45 GB under *metric_name* (None: no data).

    The gateway is new, so "now" is moved 20 days ahead (older than 14 days);
    the data point lies inside the window that ends at that time.
    """
    session = boto3.Session(
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
        aws_session_token="testing",
        region_name=REGION,
    )
    ec2 = session.client("ec2", region_name=REGION)
    vpc = ec2.create_vpc(CidrBlock="10.0.0.0/16")["Vpc"]["VpcId"]
    subnet = ec2.create_subnet(VpcId=vpc, CidrBlock="10.0.0.0/24")["Subnet"]["SubnetId"]
    alloc = ec2.allocate_address(Domain="vpc")["AllocationId"]
    nat_id = ec2.create_nat_gateway(SubnetId=subnet, AllocationId=alloc)["NatGateway"][
        "NatGatewayId"
    ]
    future = datetime.now(timezone.utc) + timedelta(days=20)
    if metric_name:
        session.client("cloudwatch", region_name=REGION).put_metric_data(
            Namespace="AWS/NATGateway",
            MetricData=[
                {
                    "MetricName": metric_name,
                    "Dimensions": [{"Name": "NatGatewayId", "Value": nat_id}],
                    "Timestamp": future - timedelta(days=3),
                    "Value": 45 * 1024**3,
                    "Unit": "Bytes",
                }
            ],
        )
    return session, nat_id, future


@mock_aws
def test_busy_nat_gateway_with_real_metric_is_not_reported() -> None:
    session, _, future = _moto_nat("BytesOutToDestination")
    with patch.object(nat_gateway, "_now_utc", return_value=future):
        assert NatGatewayDetector().detect(session, REGION, redact=False) == []


@mock_aws
def test_control_gateway_without_real_metric_data_is_reported() -> None:
    # Data under the old, wrong name does not count: shows the name matters.
    session, _, future = _moto_nat("NatGatewayBytesOutToDestination")
    with patch.object(nat_gateway, "_now_utc", return_value=future):
        assert len(NatGatewayDetector().detect(session, REGION, redact=False)) == 1

def test_regional_nat_gateway_is_not_reported() -> None:
    cw = _Cw()
    nat = _nat(AvailabilityMode="regional")
    assert NatGatewayDetector().detect(_NatSession(nat, cw), REGION) == []  # type: ignore[arg-type]
    assert cw.requests == []


@pytest.mark.parametrize("extra", [{"AvailabilityMode": "zonal"}, {}])
def test_zonal_or_unknown_availability_mode_is_unchanged(extra: dict[str, Any]) -> None:
    cw = _Cw()
    findings = NatGatewayDetector().detect(_NatSession(_nat(**extra), cw), REGION)  # type: ignore[arg-type]
    assert len(findings) == 1
    assert len(cw.requests) == 1


# ---------------------------------------------------------------------------
# Item 3: resources managed by AWS services
# ---------------------------------------------------------------------------


def test_managed_stopped_instance_is_skipped_and_unmanaged_is_found(
    real_age_floors: None,
) -> None:
    managed = _instance("i-managed", 40)
    managed["Operator"] = {"Managed": True, "Principal": "ecs.amazonaws.com"}
    plain = _instance("i-plain", 40)
    not_managed = _instance("i-flag-false", 40)
    not_managed["Operator"] = {"Managed": False}
    findings = _stopped_findings([managed, plain, not_managed])
    assert len(findings) == 2


def test_managed_available_volume_is_skipped_and_unmanaged_is_found(
    real_age_floors: None,
) -> None:
    ec2 = _FakeEc2()
    managed = _volume("vol-managed", _days_ago(40))
    managed["Operator"] = {"Managed": True}
    ec2.volumes = [managed, _volume("vol-plain", _days_ago(40))]
    findings = EbsUnattachedDetector().detect(_Session(ec2), REGION)  # type: ignore[arg-type]
    assert len(findings) == 1


def _meta(*, include_managed: bool, operator: bool = True) -> Any:
    class _ServiceModel:
        def operation_model(self, name: str) -> Any:
            members = {"IncludeManagedResources": object()} if include_managed else {}
            return SimpleNamespace(input_shape=SimpleNamespace(members=members))

        def shape_for(self, name: str) -> Any:
            return SimpleNamespace(members={"Operator": object()} if operator else {})

    return SimpleNamespace(service_model=_ServiceModel())


class _RecordingEc2(_FakeEc2):
    def __init__(self, meta: Any) -> None:
        super().__init__()
        self.meta = meta
        self.calls: dict[str, list[dict[str, Any]]] = {}

    def get_paginator(self, name: str) -> Any:
        pager = super().get_paginator(name)
        record = self.calls.setdefault(name, [])
        inner = pager.paginate

        def paginate(**kwargs: Any) -> Any:
            record.append(kwargs)
            return inner(**kwargs)

        pager.paginate = paginate
        return pager


def _lt_calls(meta: Any) -> dict[str, list[dict[str, Any]]]:
    ec2 = _RecordingEc2(meta)
    ec2.snapshots = [_snapshot("snap-x")]
    # A template so that the versions call happens too.
    original = ec2.get_paginator

    def get_paginator(name: str) -> Any:
        pager = original(name)
        if name == "describe_launch_templates":
            pager._fn = lambda **kw: {"LaunchTemplates": [{"LaunchTemplateId": "lt-1"}]}
        return pager

    ec2.get_paginator = get_paginator  # type: ignore[method-assign]
    assert len(OrphanSnapshotDetector().detect(_Session(ec2), REGION)) == 1  # type: ignore[arg-type]
    return ec2.calls


def test_include_managed_resources_is_sent_when_the_model_has_it() -> None:
    calls = _lt_calls(_meta(include_managed=True))
    assert calls["describe_launch_templates"][0]["IncludeManagedResources"] is True
    assert calls["describe_launch_template_versions"][0]["IncludeManagedResources"] is True


def test_include_managed_resources_is_not_sent_when_the_model_lacks_it() -> None:
    calls = _lt_calls(_meta(include_managed=False))
    assert "IncludeManagedResources" not in calls["describe_launch_templates"][0]
    assert "IncludeManagedResources" not in calls["describe_launch_template_versions"][0]


def test_real_botocore_model_decides_the_parameter() -> None:
    from .scaling_stub import EC2_META

    members = EC2_META.service_model.operation_model("DescribeLaunchTemplates").input_shape.members
    calls = _lt_calls(EC2_META)
    assert ("IncludeManagedResources" in calls["describe_launch_templates"][0]) == (
        "IncludeManagedResources" in members
    )


def test_fast_launch_snapshot_is_skipped() -> None:
    fast = _snapshot("snap-fast", [{"Key": "CreatedBy", "Value": "EC2 Fast Launch"}])
    other = _snapshot("snap-other", [{"Key": "CreatedBy", "Value": "someone"}])
    findings = _snapshot_findings([fast, other])
    assert len(findings) == 1


def test_warning_when_botocore_has_no_operator_field(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(base, "_operator_warning_shown", False)
    ec2 = SimpleNamespace(meta=_meta(include_managed=False, operator=False))
    base.warn_if_operator_unknown(ec2)
    base.warn_if_operator_unknown(ec2)  # only once
    err = capsys.readouterr().err
    assert err.count("has no Operator field") == 1
    assert (
        "resources managed by AWS services cannot be recognised. Upgrade boto3/botocore."
        in err
    )
    assert err.startswith("botocore ")


def test_no_warning_when_the_model_has_the_operator_field(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(base, "_operator_warning_shown", False)
    base.warn_if_operator_unknown(SimpleNamespace(meta=_meta(include_managed=True)))
    assert capsys.readouterr().err == ""


# ---------------------------------------------------------------------------
# Item 4: service-managed Elastic IP has no runnable line
# ---------------------------------------------------------------------------


def test_service_managed_plan_has_no_aws_command() -> None:
    plan = ElasticIpDetector.exorcism("eipalloc-1", REGION, cost=3.65, service_managed="alb")
    assert "# Managed by service: alb (DescribeAddresses ServiceManaged)." in plan
    assert (
        "# No release command is given for a service-managed address; manage it in that service."
        in plan
    )
    assert not any(line.strip().startswith("aws ") for line in plan.splitlines())
    assert plan.startswith("# REVIEW BEFORE RUNNING")


def test_plain_elastic_ip_plan_keeps_the_release_command() -> None:
    plan = ElasticIpDetector.exorcism("eipalloc-1", REGION, cost=3.65)
    assert any(line.strip().startswith("aws ec2 release-address") for line in plan.splitlines())
    assert "might be able to recover it" in plan.replace("\n# ", " ")


# ---------------------------------------------------------------------------
# Items 6, 9, 10: wording
# ---------------------------------------------------------------------------


def test_no_plan_or_coroner_text_says_permanent() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "zombiescope"
    for rel in ("detectors/elastic_ip.py", "detectors/nat_gateway.py", "coroner/rule_based.py"):
        text = (root / rel).read_text(encoding="utf-8")
        assert "permanent" not in text.lower(), rel


def test_load_balancer_plan_header_lists_what_is_not_checked() -> None:
    from zombiescope.detectors.load_balancer import LoadBalancerDetector

    plan = LoadBalancerDetector.exorcism("arn-x", REGION, cost=16.0)
    flat = plan.replace("\n# ", " ")
    assert (
        "Not checked: Spot Fleet LoadBalancersConfig, target groups managed from "
        "Kubernetes, or any other owner that can scale to zero." in flat
    )
