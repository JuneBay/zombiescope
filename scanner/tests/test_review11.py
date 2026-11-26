"""
Eleventh review: aws:dlm: snapshots, load balancers owned by Auto Scaling
groups or ECS services, archived snapshots, Elastic IP and NAT gateway plan
warnings, and a DescribeRegions error log without the error message.

moto or stubbed clients only. No test calls AWS.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

import boto3
import pytest
from botocore.client import BaseClient
from botocore.exceptions import ClientError
from moto import mock_aws
from unittest.mock import patch

from zombiescope import cli
from zombiescope.detectors.elastic_ip import ElasticIpDetector
from zombiescope.detectors.load_balancer import LoadBalancerDetector
from zombiescope.detectors.nat_gateway import NatGatewayDetector
from zombiescope.detectors.orphan_snapshot import (
    ARCHIVE_EVIDENCE,
    DLM_COUNT_EVIDENCE,
    OrphanSnapshotDetector,
)
from zombiescope.scan import scan_region

from .test_review10 import _snapshot, _snapshot_findings

REGION = "us-east-1"

_real_api_call = BaseClient._make_api_call


def _session() -> boto3.Session:
    return boto3.Session(
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
        aws_session_token="testing",
        region_name=REGION,
    )


# ---------------------------------------------------------------------------
# Item 1: aws:dlm: snapshots
# ---------------------------------------------------------------------------


def test_dlm_evidence_text_is_exact() -> None:
    # Changed on purpose (twelfth review, item 1): the old unconditional
    # DLM_EVIDENCE sentence is replaced by the count-based and age-based rule.
    # Changed on purpose (thirteenth review, item 7): the DLM copy sentence was added.
    assert DLM_COUNT_EVIDENCE == (
        "Tagged by Data Lifecycle Manager with no aws:dlm:expirationTime tag; AWS "
        "documents that tag for age-based schedules, so this is taken to be a "
        "count-based schedule snapshot, which DLM no longer manages once the "
        "source volume is deleted; it may also be a DLM copy whose copy rule "
        "still keeps it; check the policy before deleting"
    )


def test_dlm_snapshot_plan_header_has_the_comment_and_plain_snapshot_has_not() -> None:
    dlm = _snapshot_findings([_snapshot("snap-d", [{"Key": "aws:dlm:policy", "Value": "x"}])])[0]
    plain = _snapshot_findings([_snapshot("snap-p")])[0]
    assert f"# {DLM_COUNT_EVIDENCE}" in dlm.exorcism_plan
    assert DLM_COUNT_EVIDENCE in dlm.evidence
    assert DLM_COUNT_EVIDENCE not in plain.evidence
    assert "Data Lifecycle Manager" not in plain.exorcism_plan


def test_snapshot_with_backup_tag_and_dlm_tag_is_still_skipped() -> None:
    # The aws:backup: skip is unchanged, even when a aws:dlm: tag is also there.
    tags = [{"Key": "aws:backup:source-resource", "Value": "x"},
            {"Key": "aws:dlm:policy", "Value": "x"}]
    assert _snapshot_findings([_snapshot("snap-both", tags)]) == []


# ---------------------------------------------------------------------------
# Item 3: archived snapshots
# ---------------------------------------------------------------------------


def test_archived_snapshot_has_evidence_and_plan_warning() -> None:
    snap = _snapshot("snap-arch")
    snap["StorageTier"] = "archive"
    finding = _snapshot_findings([snap])[0]
    assert ARCHIVE_EVIDENCE in finding.evidence
    assert ARCHIVE_EVIDENCE.startswith(
        "Storage tier: archive (estimate uses the standard snapshot rate; "
        "archived snapshots have a 90-day minimum archive period and an early "
        "deletion is charged pro rata)"
    )
    assert "90-day minimum archive period" in finding.exorcism_plan
    # Standard rate: same cost as a standard-tier snapshot of the same size.
    standard = _snapshot_findings([_snapshot("snap-std")])[0]
    assert finding.monthly_cost_usd == standard.monthly_cost_usd
    assert ARCHIVE_EVIDENCE not in standard.evidence
    assert "archive period" not in standard.exorcism_plan


def test_archived_snapshot_plan_is_ascii() -> None:
    assert OrphanSnapshotDetector.exorcism("snap-x", REGION, archived=True, dlm=True).isascii()


# ---------------------------------------------------------------------------
# Item 4 and 5: plan warnings
# ---------------------------------------------------------------------------


def test_elastic_ip_plan_warns_release_is_permanent() -> None:
    # Changed on purpose (thirteenth review, item 6a): AWS says a released address
    # might be recovered, so the plan no longer says "permanent".
    plan = ElasticIpDetector.exorcism("eipalloc-1", REGION, cost=3.65)
    assert "a released address goes back to the pool" in plan
    assert "you might be able" in plan.replace("\n# ", " ")
    assert "not if it was allocated to another account" in plan.replace("\n# ", " ")
    assert "permanent" not in plan
    assert plan.startswith("# REVIEW BEFORE RUNNING")


def test_nat_plan_warns_about_routes_and_the_metric() -> None:
    plan = NatGatewayDetector.exorcism("nat-1", REGION, cost=32.85)
    assert "route table entries that point at this NAT gateway" in plan
    assert "without a target" in plan
    # Changed on purpose (thirteenth review, item 1 and 11): real metric name.
    assert "only at BytesOutToDestination" in plan
    assert "NatGatewayBytesOutToDestination" not in plan
    assert "(bytes sent out through the NAT gateway to the destination)" in plan
    assert plan.isascii()


# ---------------------------------------------------------------------------
# Item 2: Auto Scaling groups and ECS services
# ---------------------------------------------------------------------------


def _alb_with_tg(session: boto3.Session) -> str:
    ec2 = session.client("ec2", region_name=REGION)
    elbv2 = session.client("elbv2", region_name=REGION)
    vpc = ec2.create_vpc(CidrBlock="10.0.0.0/16")["Vpc"]["VpcId"]
    subnets = [
        ec2.create_subnet(
            VpcId=vpc, CidrBlock=f"10.0.{i}.0/24", AvailabilityZone=f"{REGION}{az}"
        )["Subnet"]["SubnetId"]
        for i, az in enumerate("ab")
    ]
    lb_arn = elbv2.create_load_balancer(
        Name="idle-alb", Subnets=subnets, Type="application", Scheme="internal"
    )["LoadBalancers"][0]["LoadBalancerArn"]
    tg_arn = elbv2.create_target_group(
        Name="idle-tg", Protocol="HTTP", Port=80, VpcId=vpc
    )["TargetGroups"][0]["TargetGroupArn"]
    elbv2.create_listener(
        LoadBalancerArn=lb_arn,
        Protocol="HTTP",
        Port=80,
        DefaultActions=[{"Type": "forward", "TargetGroupArn": tg_arn}],
    )
    return tg_arn


def _asg(session: boto3.Session, **kwargs: Any) -> None:
    asg = session.client("autoscaling", region_name=REGION)
    asg.create_launch_configuration(
        LaunchConfigurationName="lc", ImageId="ami-12c6146b", InstanceType="t2.micro"
    )
    asg.create_auto_scaling_group(
        AutoScalingGroupName="asg",
        LaunchConfigurationName="lc",
        MinSize=0,
        MaxSize=1,
        DesiredCapacity=0,
        AvailabilityZones=[f"{REGION}a"],
        **kwargs,
    )


@mock_aws
def test_alb_without_asg_or_ecs_is_a_finding_and_plan_has_the_condition() -> None:
    session = _session()
    _alb_with_tg(session)
    findings = LoadBalancerDetector().detect(session, REGION)
    assert len(findings) == 1
    assert "Registered targets: 0" in findings[0].evidence
    plan = findings[0].exorcism_plan
    assert "Auto Scaling group or ECS" in plan
    assert "so it is not serving traffic" not in plan


@mock_aws
def test_alb_whose_target_group_is_in_an_asg_scaled_to_zero_is_not_reported() -> None:
    session = _session()
    tg_arn = _alb_with_tg(session)
    _asg(session, TargetGroupARNs=[tg_arn])
    assert LoadBalancerDetector().detect(session, REGION) == []


@mock_aws
def test_alb_whose_target_group_is_used_by_an_ecs_service_at_zero_is_not_reported() -> None:
    session = _session()
    tg_arn = _alb_with_tg(session)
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
        loadBalancers=[
            {"targetGroupArn": tg_arn, "containerName": "web", "containerPort": 80}
        ],
    )
    assert LoadBalancerDetector().detect(session, REGION) == []


@mock_aws
def test_clb_named_in_an_asg_with_zero_instances_is_not_reported() -> None:
    session = _session()
    ec2 = session.client("ec2", region_name=REGION)
    elb = session.client("elb", region_name=REGION)
    vpc = ec2.create_vpc(CidrBlock="10.0.0.0/16")["Vpc"]["VpcId"]
    subnet = ec2.create_subnet(
        VpcId=vpc, CidrBlock="10.0.0.0/24", AvailabilityZone=f"{REGION}a"
    )["Subnet"]["SubnetId"]
    listeners = [
        {"Protocol": "HTTP", "LoadBalancerPort": 80, "InstanceProtocol": "HTTP", "InstancePort": 80}
    ]
    elb.create_load_balancer(LoadBalancerName="old-clb", Listeners=listeners, Subnets=[subnet])
    # Control: without an Auto Scaling group the CLB is a finding.
    assert len(LoadBalancerDetector().detect(session, REGION)) == 1
    _asg(session, LoadBalancerNames=["old-clb"])
    assert LoadBalancerDetector().detect(session, REGION) == []


@mock_aws
def test_describe_auto_scaling_groups_denied_gives_no_finding_and_a_failed_check() -> None:
    session = _session()
    _alb_with_tg(session)

    def fake(self: Any, operation_name: str, api_params: Any) -> Any:
        if operation_name == "DescribeAutoScalingGroups":
            raise ClientError(
                {"Error": {"Code": "AccessDenied", "Message": "no"}}, operation_name
            )
        return _real_api_call(self, operation_name, api_params)

    failed: list[dict[str, str]] = []
    with patch.object(BaseClient, "_make_api_call", fake):
        with pytest.raises(ClientError):
            LoadBalancerDetector().detect(session, REGION)
        findings, skipped = scan_region(
            session, REGION, [LoadBalancerDetector(), ElasticIpDetector()], failed=failed
        )
    assert [f for f in findings if f.detector_id == "load_balancer"] == []
    assert skipped is None
    assert [f["detector_id"] for f in failed] == ["load_balancer"]


def test_ecs_services_are_described_in_batches_of_at_most_ten() -> None:
    from zombiescope.detectors.load_balancer import _ScaledToZeroLookup

    calls: list[int] = []

    class _Pag:
        def __init__(self, page: dict[str, Any]) -> None:
            self._page = page

        def paginate(self, **kw: Any):
            yield self._page

    class _Ecs:
        def get_paginator(self, name: str) -> _Pag:
            if name == "list_clusters":
                return _Pag({"clusterArns": ["c1"]})
            return _Pag({"serviceArns": [f"s{i}" for i in range(23)]})

        def describe_services(self, cluster: str, services: list[str]) -> dict[str, Any]:
            calls.append(len(services))
            return {"services": [{"loadBalancers": [{"targetGroupArn": "tg-last"}]}]}

    class _Sess:
        def client(self, name: str, region_name: str | None = None) -> Any:
            return _Ecs()

    lookup = _ScaledToZeroLookup(_Sess(), REGION)  # type: ignore[arg-type]
    assert lookup.target_group_in_use(["tg-last"]) is True
    assert calls == [10, 10, 3]


# ---------------------------------------------------------------------------
# Item 7: DescribeRegions error log
# ---------------------------------------------------------------------------


def test_describe_regions_error_log_has_code_and_operation_not_message(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    secret = "User: arn:aws:iam::123456789012:user/alice is not authorized"

    class _Ec2:
        def describe_regions(self, **kwargs: Any) -> dict[str, Any]:
            raise ClientError(
                {"Error": {"Code": "UnauthorizedOperation", "Message": secret}},
                "DescribeRegions",
            )

    monkeypatch.setattr(cli.boto3, "client", lambda *a, **k: _Ec2())
    with caplog.at_level(logging.ERROR, logger=cli.logger.name):
        with pytest.raises(ClientError):
            cli._discover_regions()
    text = " ".join(r.getMessage() for r in caplog.records)
    assert "UnauthorizedOperation" in text
    assert "DescribeRegions" in text
    assert "123456789012" not in text
    assert "alice" not in text
