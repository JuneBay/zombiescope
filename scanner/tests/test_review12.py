"""
Twelfth review: aws:dlm: expiration rule, ECS/Auto Scaling references of load
balancers, launch template and launch configuration snapshots, BYOIP and
service-managed Elastic IPs, error logs without messages, plan wording.

moto or stubbed clients only. No test calls AWS.
"""

from __future__ import annotations

import logging
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import patch

import boto3
import pytest
from botocore.client import BaseClient
from botocore.exceptions import ClientError
from moto import mock_aws

from zombiescope import cli
from zombiescope.detectors import nat_gateway as nat_module
from zombiescope.detectors.elastic_ip import ElasticIpDetector
from zombiescope.detectors.load_balancer import LoadBalancerDetector, _ScaledToZeroLookup
from zombiescope.detectors.nat_gateway import NatGatewayDetector
from zombiescope.detectors.orphan_snapshot import (
    DLM_COUNT_EVIDENCE,
    OrphanSnapshotDetector,
    dlm_age_evidence,
)
from zombiescope.detectors.stopped_instance import StoppedInstanceDetector
from zombiescope.scan import scan_region

from .test_review7 import _subnets
from .test_review8 import _FakeEc2, _Session
from .test_review10 import _snapshot, _snapshot_findings
from .test_review11 import _alb_with_tg, _asg

REGION = "us-east-1"

_real_api_call = BaseClient._make_api_call


def _session() -> boto3.Session:
    return boto3.Session(
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
        aws_session_token="testing",
        region_name=REGION,
    )


def _iso(delta: timedelta, fmt: str = "%Y-%m-%dT%H:%M:%SZ") -> str:
    return (datetime.now(timezone.utc) + delta).strftime(fmt)


# ---------------------------------------------------------------------------
# Item 1: aws:dlm:expirationTime
# ---------------------------------------------------------------------------


def _dlm(expiration: str | None) -> list[Any]:
    tags = [{"Key": "aws:dlm:lifecycle-policy-id", "Value": "policy-1"}]
    if expiration is not None:
        tags.append({"Key": "aws:dlm:expirationTime", "Value": expiration})
    return _snapshot_findings([_snapshot("snap-dlm", tags)])


def test_dlm_without_expiration_tag_is_reported_as_count_based() -> None:
    [finding] = _dlm(None)
    assert DLM_COUNT_EVIDENCE in finding.evidence
    assert f"# {DLM_COUNT_EVIDENCE}" in finding.exorcism_plan
    assert "count-based" in finding.exorcism_plan


@pytest.mark.parametrize(
    "value",
    [
        _iso(-timedelta(days=3)),
        _iso(-timedelta(days=3), "%Y-%m-%dT%H:%M:%S.123456Z"),
        _iso(-timedelta(days=3), "%Y-%m-%dT%H:%M:%S+00:00"),
        "2020-01-01T09:00:00.5+09:00",
    ],
)
def test_dlm_with_expiration_in_the_past_is_reported_as_last_snapshot(value: str) -> None:
    [finding] = _dlm(value)
    expected = dlm_age_evidence(value)
    assert expected in finding.evidence
    assert f"# {expected}" in finding.exorcism_plan
    assert expected == (
        f"Tagged by Data Lifecycle Manager; aws:dlm:expirationTime {value} has "
        "passed and DLM has not deleted it. AWS lists several causes, among them: the last "
        "snapshot of a deleted volume, a policy in the error state, or an "
        "archive-enabled schedule (the tag is then the archive time). The scan "
        "does not read DLM policies; check the policy before deleting"
    )  # Changed on purpose (thirteenth review, item 8; fourteenth review, item 7).
    assert DLM_COUNT_EVIDENCE not in finding.evidence


@pytest.mark.parametrize(
    "value",
    [
        _iso(timedelta(days=3)),
        _iso(timedelta(days=3), "%Y-%m-%dT%H:%M:%S.250Z"),
        "2999-01-01T00:00:00+09:00",
    ],
)
def test_dlm_with_expiration_in_the_future_is_not_reported(value: str) -> None:
    assert _dlm(value) == []


@pytest.mark.parametrize(
    "value",
    ["", "tomorrow", "2020-01-01", "2020-01-01T00:00:00", "1577836800", "2020-13-45T00:00:00Z"],
)
def test_dlm_with_unparseable_expiration_is_not_reported(value: str) -> None:
    assert _dlm(value) == []


def test_snapshot_without_dlm_tag_is_unchanged() -> None:
    [finding] = _snapshot_findings([_snapshot("snap-plain")])
    assert not any("Data Lifecycle Manager" in e for e in finding.evidence)
    assert "Data Lifecycle Manager" not in finding.exorcism_plan
    assert "Not referenced by any AMI, launch template or launch configuration" in finding.evidence


def test_old_unconditional_dlm_sentence_is_gone() -> None:
    root = Path(__file__).resolve().parents[2]
    for rel in (
        "scanner/zombiescope/detectors/orphan_snapshot.py",
        "scanner/zombiescope/coroner/rule_based.py",
        "README.md",
        ".kiro/specs/scanner/requirements.md",
    ):
        text = (root / rel).read_text(encoding="utf-8")
        assert "once its source volume is gone" not in text, rel


@mock_aws
def test_dlm_moto_expiration_rule() -> None:
    session = _session()
    ec2 = session.client("ec2", region_name=REGION)
    ids: dict[str, str] = {}
    for label, expiration in (
        ("count", None),
        ("past", _iso(-timedelta(days=2))),
        ("future", _iso(timedelta(days=400))),  # still future at the patched +200 days
        ("bad", "soon"),
    ):
        tags = [{"Key": "aws:dlm:lifecycle-policy-id", "Value": "p"}]
        if expiration:
            tags.append({"Key": "aws:dlm:expirationTime", "Value": expiration})
        vol = ec2.create_volume(AvailabilityZone=f"{REGION}a", Size=8)["VolumeId"]
        ids[label] = ec2.create_snapshot(
            VolumeId=vol, TagSpecifications=[{"ResourceType": "snapshot", "Tags": tags}]
        )["SnapshotId"]
        ec2.delete_volume(VolumeId=vol)
    shown = {f.display_id for f in _detect_200_days_later(session)}
    assert ids["count"] in shown
    assert ids["past"] in shown
    assert ids["future"] not in shown
    assert ids["bad"] not in shown


# ---------------------------------------------------------------------------
# Item 3: launch templates and launch configurations
# ---------------------------------------------------------------------------


def _detect_200_days_later(session: boto3.Session) -> list[Any]:
    later = datetime.now(timezone.utc) + timedelta(days=200)
    with patch("zombiescope.detectors.orphan_snapshot._now_utc", return_value=later):
        return OrphanSnapshotDetector().detect(session, REGION, redact=False)


def _orphan_snapshot(session: boto3.Session) -> str:
    ec2 = session.client("ec2", region_name=REGION)
    vol = ec2.create_volume(AvailabilityZone=f"{REGION}a", Size=8)["VolumeId"]
    snap = ec2.create_snapshot(VolumeId=vol)["SnapshotId"]
    ec2.delete_volume(VolumeId=vol)
    return snap


def _bdm(snap: str) -> list[dict[str, Any]]:
    return [{"DeviceName": "/dev/sdf", "Ebs": {"SnapshotId": snap}}]


@mock_aws
def test_control_orphan_snapshot_is_a_finding() -> None:
    session = _session()
    snap = _orphan_snapshot(session)
    assert snap in {f.display_id for f in _detect_200_days_later(session)}


@mock_aws
def test_snapshot_in_a_non_latest_launch_template_version_is_not_reported() -> None:
    session = _session()
    snap = _orphan_snapshot(session)
    ec2 = session.client("ec2", region_name=REGION)
    template = ec2.create_launch_template(
        LaunchTemplateName="lt",
        LaunchTemplateData={"ImageId": "ami-12c6146b", "BlockDeviceMappings": _bdm(snap)},
    )["LaunchTemplate"]["LaunchTemplateId"]
    ec2.create_launch_template_version(
        LaunchTemplateId=template,
        LaunchTemplateData={"ImageId": "ami-12c6146b", "InstanceType": "t2.micro"},
    )
    versions = ec2.describe_launch_template_versions(LaunchTemplateId=template)
    assert len(versions["LaunchTemplateVersions"]) == 2
    assert snap not in {f.display_id for f in _detect_200_days_later(session)}


@mock_aws
def test_snapshot_in_a_launch_configuration_is_not_reported() -> None:
    session = _session()
    snap = _orphan_snapshot(session)
    asg = session.client("autoscaling", region_name=REGION)
    asg.create_launch_configuration(
        LaunchConfigurationName="lc",
        ImageId="ami-12c6146b",
        InstanceType="t2.micro",
        BlockDeviceMappings=_bdm(snap),
    )
    assert snap not in {f.display_id for f in _detect_200_days_later(session)}


@mock_aws
def test_describe_launch_templates_denied_gives_no_snapshot_finding_and_a_failed_check() -> None:
    session = _session()
    snap = _orphan_snapshot(session)

    def fake(self: Any, operation_name: str, api_params: Any) -> Any:
        if operation_name == "DescribeLaunchTemplates":
            raise ClientError(
                {"Error": {"Code": "UnauthorizedOperation", "Message": "no"}}, operation_name
            )
        return _real_api_call(self, operation_name, api_params)

    failed: list[dict[str, str]] = []
    later = datetime.now(timezone.utc) + timedelta(days=200)
    with patch.object(BaseClient, "_make_api_call", fake), patch(
        "zombiescope.detectors.orphan_snapshot._now_utc", return_value=later
    ):
        with pytest.raises(ClientError):
            OrphanSnapshotDetector().detect(session, REGION, redact=False)
        findings, skipped = scan_region(
            session,
            REGION,
            [OrphanSnapshotDetector(), ElasticIpDetector()],
            redact=False,
            failed=failed,
        )
    assert snap not in {f.display_id for f in findings}
    assert skipped is None
    assert [f["detector_id"] for f in failed] == ["orphan_snapshot"]


def test_launch_lookups_are_skipped_when_no_snapshot_would_be_reported() -> None:
    class _NoLaunch(_FakeEc2):
        def get_paginator(self, name: str) -> Any:
            assert "launch_template" not in name
            return super().get_paginator(name)

    ec2 = _NoLaunch()
    ec2.snapshots = []
    assert OrphanSnapshotDetector().detect(_Session(ec2), REGION) == []  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Item 2: ECS services and Auto Scaling traffic sources
# ---------------------------------------------------------------------------


def _ecs_service(
    session: boto3.Session, load_balancers: list[dict[str, Any]], **kwargs: Any
) -> None:
    ecs = session.client("ecs", region_name=REGION)
    ecs.create_cluster(clusterName="c")
    ecs.register_task_definition(
        family="td",
        containerDefinitions=[{"name": "web", "image": "nginx", "memory": 128}],
    )
    ecs.create_service(
        cluster="c",
        serviceName="svc",
        taskDefinition="td",
        desiredCount=0,
        loadBalancers=load_balancers,
        **kwargs,
    )


def _clb(session: boto3.Session) -> None:
    ec2 = session.client("ec2", region_name=REGION)
    elb = session.client("elb", region_name=REGION)
    vpc = ec2.create_vpc(CidrBlock="10.0.0.0/16")["Vpc"]["VpcId"]
    subnet = ec2.create_subnet(
        VpcId=vpc, CidrBlock="10.0.0.0/24", AvailabilityZone=f"{REGION}a"
    )["Subnet"]["SubnetId"]
    elb.create_load_balancer(
        LoadBalancerName="old-clb",
        Listeners=[
            {"Protocol": "HTTP", "LoadBalancerPort": 80, "InstanceProtocol": "HTTP", "InstancePort": 80}
        ],
        Subnets=[subnet],
    )


@mock_aws
def test_clb_named_by_an_ecs_service_at_zero_is_not_reported() -> None:
    session = _session()
    _clb(session)
    # Control: no ASG and no ECS service -> a finding.
    [control] = LoadBalancerDetector().detect(session, REGION)
    assert control.resource_type == "AWS::ElasticLoadBalancing::LoadBalancer"
    _ecs_service(session, [{"loadBalancerName": "old-clb", "containerName": "web", "containerPort": 80}])
    assert LoadBalancerDetector().detect(session, REGION) == []


@mock_aws
def test_alb_with_target_group_only_in_an_external_task_set_is_not_reported() -> None:
    session = _session()
    tg_arn = _alb_with_tg(session)
    assert len(LoadBalancerDetector().detect(session, REGION)) == 1  # control
    ecs = session.client("ecs", region_name=REGION)
    _ecs_service(session, [], deploymentController={"type": "EXTERNAL"})
    ecs.create_task_set(
        cluster="c",
        service="svc",
        taskDefinition="td",
        loadBalancers=[{"targetGroupArn": tg_arn, "containerName": "web", "containerPort": 80}],
    )
    service = ecs.describe_services(cluster="c", services=["svc"])["services"][0]
    assert service.get("loadBalancers") in (None, [])
    assert service["taskSets"][0]["loadBalancers"][0]["targetGroupArn"] == tg_arn
    assert LoadBalancerDetector().detect(session, REGION) == []


class _Pages:
    def __init__(self, pages: list[dict[str, Any]]) -> None:
        self._pages = pages

    def paginate(self, **kwargs: Any):
        yield from self._pages


class _StubClient:
    def __init__(self, pages: dict[str, list[dict[str, Any]]], services: list[dict[str, Any]] | None = None):
        self._pages = pages
        self._services = services or []

    def get_paginator(self, name: str) -> _Pages:
        return _Pages(self._pages.get(name, [{}]))

    def describe_services(self, cluster: str, services: list[str]) -> dict[str, Any]:
        return {"services": self._services}


class _StubSession:
    def __init__(self, **clients: _StubClient) -> None:
        self._clients = clients

    def client(self, name: str, region_name: str | None = None) -> _StubClient:
        return self._clients[name]


def test_asg_traffic_sources_cover_target_groups_and_classic_load_balancers() -> None:
    asg = _StubClient(
        {
            "describe_auto_scaling_groups": [
                {
                    "AutoScalingGroups": [
                        {
                            "TrafficSources": [
                                {"Identifier": "arn:tg-1", "Type": "elbv2"},
                                {"Identifier": "old-clb", "Type": "elb"},
                                {"Type": "vpc-lattice"},
                            ]
                        },
                        {},
                    ]
                }
            ]
        }
    )
    lookup = _ScaledToZeroLookup(_StubSession(autoscaling=asg, ecs=_StubClient({})), REGION)  # type: ignore[arg-type]
    assert lookup.target_group_in_use(["arn:tg-1"]) is True
    assert lookup.target_group_in_use(["arn:other"]) is False
    assert lookup.clb_in_use("old-clb") is True
    assert lookup.clb_in_use("other-clb") is False


def test_ecs_task_sets_names_and_alternate_target_groups_are_collected() -> None:
    ecs = _StubClient(
        {
            "list_clusters": [{"clusterArns": ["c1"]}],
            "list_services": [{"serviceArns": ["s1"]}],
        },
        services=[
            {
                "loadBalancers": [
                    {
                        "targetGroupArn": "arn:tg-a",
                        "advancedConfiguration": {"alternateTargetGroupArn": "arn:tg-alt"},
                    },
                    {"loadBalancerName": "clb-service"},
                ],
                "taskSets": [
                    {"loadBalancers": [{"targetGroupArn": "arn:tg-ts"}]},
                    {"loadBalancers": [{"loadBalancerName": "clb-taskset"}]},
                    {},
                ],
            },
            {},
        ],
    )
    lookup = _ScaledToZeroLookup(
        _StubSession(autoscaling=_StubClient({}), ecs=ecs), REGION  # type: ignore[arg-type]
    )
    for arn in ("arn:tg-a", "arn:tg-alt", "arn:tg-ts"):
        assert lookup.target_group_in_use([arn]) is True
    assert lookup.target_group_in_use(["arn:none"]) is False
    assert lookup.clb_in_use("clb-service") is True
    assert lookup.clb_in_use("clb-taskset") is True
    assert lookup.clb_in_use("nope") is False


@mock_aws
def test_alb_with_target_group_only_in_asg_traffic_sources_is_not_reported() -> None:
    # moto's Auto Scaling does not store TrafficSources, so the lookup is
    # stubbed; the load balancer itself comes from moto.
    session = _session()
    tg_arn = _alb_with_tg(session)
    assert len(LoadBalancerDetector().detect(session, REGION)) == 1  # control

    class _Mixed:
        def client(self, name: str, region_name: str | None = None) -> Any:
            if name == "autoscaling":
                return _StubClient(
                    {
                        "describe_auto_scaling_groups": [
                            {"AutoScalingGroups": [{"TrafficSources": [{"Identifier": tg_arn}]}]}
                        ]
                    }
                )
            return session.client(name, region_name=region_name)

    assert LoadBalancerDetector().detect(_Mixed(), REGION) == []  # type: ignore[arg-type]


def test_clb_plan_names_asg_or_ecs() -> None:
    plan = LoadBalancerDetector.exorcism("clb-x", REGION, lb_type="clb", use_elbv2=False)
    assert "is not attached to an\n# Auto Scaling group or ECS service found by the scan" in plan


# ---------------------------------------------------------------------------
# Item 4: BYOIP and service-managed Elastic IPs
# ---------------------------------------------------------------------------


def _eip(**extra: Any) -> dict[str, Any]:
    return {"AllocationId": "eipalloc-1", "PublicIp": "198.51.100.7", "Domain": "vpc", **extra}


def _eip_findings(*addresses: dict[str, Any], redact: bool = True) -> list[Any]:
    ec2 = _FakeEc2()
    ec2.addresses = list(addresses)
    return ElasticIpDetector().detect(_Session(ec2), REGION, redact)  # type: ignore[arg-type]


def test_byoip_address_is_reported_at_zero_cost_with_evidence() -> None:
    # Changed on purpose (thirteenth review, B): runs with redact=False because the
    # pool ID is now hashed in redacted reports.
    [finding] = _eip_findings(
        _eip(PublicIpv4Pool="ipv4pool-ec2-0123456789abcdef"), redact=False
    )
    assert finding.monthly_cost_usd == 0
    # Changed on purpose (thirteenth review, item 12): wording is no longer "Bring Your Own IP".
    assert (
        "Address pool: ipv4pool-ec2-0123456789abcdef (a public IPv4 pool you own, not "
        "the Amazon pool; AWS does not charge for BYOIP addresses)"
    ) in finding.evidence


def test_amazon_pool_address_still_costs_3_65() -> None:
    [a, b] = _eip_findings(_eip(PublicIpv4Pool="amazon"), _eip())
    assert a.monthly_cost_usd == b.monthly_cost_usd == 3.65
    assert not any(e.startswith("Address pool") for e in a.evidence)


def test_service_managed_address_has_evidence_and_plan_warning() -> None:
    [finding] = _eip_findings(_eip(ServiceManaged="alb"))
    # Changed on purpose (thirteenth review, item 4): comments only, no release command.
    assert "Managed by service: alb (DescribeAddresses ServiceManaged)" in finding.evidence
    assert "# Managed by service: alb (DescribeAddresses ServiceManaged)." in finding.exorcism_plan
    assert (
        "# No release command is given for a service-managed address; manage it in that service."
        in finding.exorcism_plan
    )
    assert not any(
        line.strip().startswith("aws ") for line in finding.exorcism_plan.splitlines()
    )
    [plain] = _eip_findings(_eip())
    assert not any("Managed by service" in e for e in plain.evidence)
    assert "Managed by service" not in plain.exorcism_plan


def test_service_managed_value_cannot_inject_into_the_plan() -> None:
    [finding] = _eip_findings(_eip(ServiceManaged="alb\naws ec2 release-address"))
    assert "\naws ec2 release-address" not in finding.exorcism_plan.split("# Release")[0]


# ---------------------------------------------------------------------------
# Item 5: no messages in logs
# ---------------------------------------------------------------------------


def test_cli_fatal_error_log_has_no_arn_or_account_id(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, tmp_path: Path
) -> None:
    secret = "User: arn:aws:iam::123456789012:user/alice is not authorized"

    class _Ec2:
        def describe_regions(self, **kwargs: Any) -> dict[str, Any]:
            raise ClientError(
                {"Error": {"Code": "UnauthorizedOperation", "Message": secret}},
                "DescribeRegions",
            )

    monkeypatch.setattr(cli.boto3, "client", lambda *a, **k: _Ec2())
    monkeypatch.setattr(
        sys, "argv", ["zombiescope", "scan", "--regions", "all", "--out", str(tmp_path / "r.json")]
    )
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(SystemExit) as exit_info:
            cli.main()
    assert exit_info.value.code == 1
    text = " ".join(r.getMessage() for r in caplog.records)
    assert "Fatal error: ClientError" in text
    assert "UnauthorizedOperation" in text
    assert "DescribeRegions" in text
    assert "arn:aws" not in text
    assert "123456789012" not in text


def test_cli_fatal_error_for_other_exceptions_logs_only_the_class(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        cli, "_discover_regions", lambda: (_ for _ in ()).throw(RuntimeError("arn:aws:iam::123456789012:x"))
    )
    monkeypatch.setattr(
        sys, "argv", ["zombiescope", "scan", "--regions", "all", "--out", str(tmp_path / "r.json")]
    )
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(SystemExit):
            cli.main()
    text = " ".join(r.getMessage() for r in caplog.records)
    assert "Fatal error: RuntimeError" in text
    assert "123456789012" not in text


@mock_aws
def test_failed_nat_check_logs_no_raw_nat_id(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    session = _session()
    ec2 = session.client("ec2", region_name=REGION)
    _, subnet_ids = _subnets(ec2)
    alloc = ec2.allocate_address(Domain="vpc")["AllocationId"]
    nat_id = ec2.create_nat_gateway(SubnetId=subnet_ids[0], AllocationId=alloc)[
        "NatGateway"
    ]["NatGatewayId"]
    monkeypatch.setattr(
        nat_module, "_now_utc", lambda: datetime.now(timezone.utc) + timedelta(days=15)
    )

    def fake(self: Any, operation_name: str, api_params: Any) -> Any:
        if operation_name == "GetMetricData":
            return {"MetricDataResults": []}
        return _real_api_call(self, operation_name, api_params)

    failed: list[dict[str, str]] = []
    with caplog.at_level(logging.DEBUG, logger="zombiescope"), patch.object(
        BaseClient, "_make_api_call", fake
    ):
        with pytest.raises(RuntimeError) as err:
            NatGatewayDetector().detect(session, REGION, redact=True)
        scan_region(session, REGION, [NatGatewayDetector(), ElasticIpDetector()],
                    redact=True, failed=failed)
    assert nat_id not in str(err.value)
    assert "nat-" not in str(err.value)
    text = " ".join(
        r.getMessage() for r in caplog.records if r.name.startswith("zombiescope")
    )
    assert nat_id not in text
    assert "nat-" not in text
    assert "RuntimeError" in text
    assert [f["detector_id"] for f in failed] == ["nat_gateway"]


# ---------------------------------------------------------------------------
# Items 6 and 7: plan wording
# ---------------------------------------------------------------------------


def test_nat_plan_uses_the_elastic_ip_release_wording() -> None:
    plan = NatGatewayDetector.exorcism("nat-1", REGION, allocation_ids=["eipalloc-1"])
    assert "cannot get the same one back" not in plan
    assert "a released address goes back to the pool" in plan  # item 6a
    assert plan.isascii()


def test_stopped_instance_plan_says_an_associated_elastic_ip_stays_billed() -> None:
    plan = StoppedInstanceDetector.exorcism("i-1", REGION, volume_ids=["vol-1"])
    assert "Elastic IP associated with this instance stays allocated" in plan
    assert "reports" in plan and "separately" in plan
    assert plan.isascii()


# ---------------------------------------------------------------------------
# Item 8: failed checks are kept when a region is skipped
# ---------------------------------------------------------------------------


def test_region_skipped_on_auth_code_keeps_earlier_failed_checks() -> None:
    class _Boom:
        DETECTOR_ID = "second"
        RESOURCE_TYPE = "x"

        def detect(self, session: Any, region: str, redact: bool = True) -> list[Any]:
            raise ClientError({"Error": {"Code": "AuthFailure", "Message": "m"}}, "Op")

    class _Failing:
        DETECTOR_ID = "first"
        RESOURCE_TYPE = "x"

        def detect(self, session: Any, region: str, redact: bool = True) -> list[Any]:
            raise ValueError("boom")

    failed: list[dict[str, str]] = []
    findings, skipped = scan_region(
        object(), REGION, [_Failing(), _Boom()], failed=failed  # type: ignore[arg-type,list-item]
    )
    assert findings == []
    assert skipped is not None
    assert [f["detector_id"] for f in failed] == ["first"]
