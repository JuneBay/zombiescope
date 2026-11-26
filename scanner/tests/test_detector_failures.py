"""
Detector robustness tests (review 4, items 4, 5, 6 and 7).

- A failed lookup (target health, CloudWatch, AMI listing) must not create a
  finding; the error reaches scan_region, which drops that detector only.
- Classic load balancers use the classic resource type and a region-aware id.
- Types without a reliable age get coroner text without a day count.
- Redacted reports carry a notice at the top of every exorcism plan.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import boto3
import pytest
from botocore.client import BaseClient
from botocore.exceptions import ClientError
from moto import mock_aws

from zombiescope.coroner.rule_based import RuleBasedCoroner
from zombiescope.detectors.base import Finding
from zombiescope.detectors.ebs_unattached import EbsUnattachedDetector
from zombiescope.detectors.elastic_ip import ElasticIpDetector
from zombiescope.detectors.load_balancer import CLB_RESOURCE_TYPE, LoadBalancerDetector
from zombiescope.detectors.nat_gateway import NatGatewayDetector
from zombiescope.detectors.orphan_snapshot import OrphanSnapshotDetector
from zombiescope.detectors.stopped_instance import StoppedInstanceDetector
from zombiescope.redact import REDACTION_NOTICE
from zombiescope.scan import scan_region

REGION = "us-east-1"


def _session(region: str = REGION) -> boto3.Session:
    return boto3.Session(
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
        aws_session_token="testing",
        region_name=region,
    )


_real_api_call = BaseClient._make_api_call


def _fail_operation(operation: str, code: str = "InternalError"):
    """Patch botocore so *operation* raises ClientError(code); others pass through."""

    def fake(self, operation_name, api_params):
        if operation_name == operation:
            raise ClientError({"Error": {"Code": code, "Message": "boom"}}, operation_name)
        return _real_api_call(self, operation_name, api_params)

    return patch.object(BaseClient, "_make_api_call", fake)


def _subnets(ec2, region: str = REGION) -> tuple[str, list[str]]:
    vpc_id = ec2.create_vpc(CidrBlock="10.0.0.0/16")["Vpc"]["VpcId"]
    subnet_ids = []
    for i, az in enumerate((f"{region}a", f"{region}b")):
        s = ec2.create_subnet(VpcId=vpc_id, CidrBlock=f"10.0.{i}.0/24", AvailabilityZone=az)
        subnet_ids.append(s["Subnet"]["SubnetId"])
    return vpc_id, subnet_ids


def _alb_with_target_group(session: boto3.Session) -> None:
    ec2 = session.client("ec2", region_name=REGION)
    elbv2 = session.client("elbv2", region_name=REGION)
    vpc_id, subnet_ids = _subnets(ec2)
    lb_arn = elbv2.create_load_balancer(
        Name="alb-with-tg", Subnets=subnet_ids, Type="application", Scheme="internal"
    )["LoadBalancers"][0]["LoadBalancerArn"]
    tg_arn = elbv2.create_target_group(
        Name="tg1", Protocol="HTTP", Port=80, VpcId=vpc_id, TargetType="instance"
    )["TargetGroups"][0]["TargetGroupArn"]
    elbv2.create_listener(
        LoadBalancerArn=lb_arn,
        Protocol="HTTP",
        Port=80,
        DefaultActions=[{"Type": "forward", "TargetGroupArn": tg_arn}],
    )


def _clb(session: boto3.Session, region: str, name: str = "same-name-clb") -> None:
    ec2 = session.client("ec2", region_name=region)
    _, subnet_ids = _subnets(ec2, region)
    session.client("elb", region_name=region).create_load_balancer(
        LoadBalancerName=name,
        Listeners=[{"Protocol": "HTTP", "LoadBalancerPort": 80,
                    "InstanceProtocol": "HTTP", "InstancePort": 80}],
        Subnets=subnet_ids,
    )


# ---------------------------------------------------------------------------
# Item 4: lookup failures do not create false zombies
# ---------------------------------------------------------------------------

@mock_aws
def test_lb_target_health_failure_raises_and_no_finding() -> None:
    session = _session()
    _alb_with_target_group(session)
    # Sanity: without a failure the ALB (0 healthy targets) is a finding.
    assert len(LoadBalancerDetector()._detect_elbv2(session, REGION)) == 1

    with _fail_operation("DescribeTargetHealth"):
        with pytest.raises(ClientError):
            LoadBalancerDetector().detect(session, REGION)
        findings, skipped = scan_region(
            session, REGION, [LoadBalancerDetector(), ElasticIpDetector()]
        )
    assert findings == []
    assert skipped is None  # only this detector failed, the region is still scanned


@mock_aws
def test_lb_target_group_lookup_failure_raises() -> None:
    session = _session()
    _alb_with_target_group(session)
    with _fail_operation("DescribeTargetGroups"):
        with pytest.raises(ClientError):
            LoadBalancerDetector().detect(session, REGION)


@mock_aws
def test_clb_instance_health_failure_raises_and_no_finding() -> None:
    session = _session()
    _clb(session, REGION)
    with _fail_operation("DescribeInstanceHealth"):
        with pytest.raises(ClientError):
            LoadBalancerDetector().detect(session, REGION)
        findings, _ = scan_region(session, REGION, [LoadBalancerDetector()])
    assert findings == []


@mock_aws
def test_nat_cloudwatch_failure_raises_and_no_finding() -> None:
    session = _session()
    ec2 = session.client("ec2", region_name=REGION)
    vpc_id, subnet_ids = _subnets(ec2)
    alloc = ec2.allocate_address(Domain="vpc")["AllocationId"]
    ec2.create_nat_gateway(SubnetId=subnet_ids[0], AllocationId=alloc)

    with _fail_operation("GetMetricData"):
        with pytest.raises(ClientError):
            NatGatewayDetector().detect(session, REGION)
        findings, skipped = scan_region(
            session, REGION, [NatGatewayDetector(), ElasticIpDetector()]
        )
    assert findings == []
    assert skipped is None


def test_nat_get_total_bytes_does_not_swallow_errors() -> None:
    class FailingCW:
        def get_metric_data(self, **kwargs):
            raise ClientError({"Error": {"Code": "InternalFailure"}}, "GetMetricData")

    now = datetime.now(timezone.utc)
    with pytest.raises(ClientError):
        NatGatewayDetector._get_total_bytes(FailingCW(), "nat-1", now - timedelta(days=14), now)


def _old_orphan_snapshot(session: boto3.Session) -> None:
    ec2 = session.client("ec2", region_name=REGION)
    vol_id = ec2.create_volume(AvailabilityZone=f"{REGION}a", Size=20, VolumeType="gp3")["VolumeId"]
    ec2.create_snapshot(VolumeId=vol_id, Description="t")
    ec2.delete_volume(VolumeId=vol_id)


@mock_aws
def test_orphan_snapshot_ami_listing_failure_raises_and_no_finding() -> None:
    session = _session()
    _old_orphan_snapshot(session)
    later = datetime.now(timezone.utc) + timedelta(days=100)
    with patch("zombiescope.detectors.orphan_snapshot._now_utc", return_value=later):
        # Sanity: without a failure the orphan is found.
        assert len(OrphanSnapshotDetector().detect(session, REGION)) >= 1
        with _fail_operation("DescribeImages"):
            with pytest.raises(ClientError):
                OrphanSnapshotDetector().detect(session, REGION)
            findings, skipped = scan_region(
                session, REGION, [OrphanSnapshotDetector(), ElasticIpDetector()]
            )
    assert findings == []
    assert skipped is None


@mock_aws
def test_orphan_snapshot_volume_lookup_failure_raises() -> None:
    """Only 'volume not found' means orphan; other DescribeVolumes errors propagate."""
    session = _session()
    _old_orphan_snapshot(session)
    later = datetime.now(timezone.utc) + timedelta(days=100)
    with patch("zombiescope.detectors.orphan_snapshot._now_utc", return_value=later):
        with _fail_operation("DescribeVolumes"):
            with pytest.raises(ClientError):
                OrphanSnapshotDetector().detect(session, REGION)


# ---------------------------------------------------------------------------
# Item 5: classic load balancer resource type and region-aware display id
# ---------------------------------------------------------------------------

def _clb_findings(findings: list[Finding]) -> list[Finding]:
    return [f for f in findings if "CLB" in " ".join(f.evidence)]


@mock_aws
def test_clb_resource_type_is_classic() -> None:
    session = _session()
    _clb(session, REGION)
    clbs = _clb_findings(LoadBalancerDetector().detect(session, REGION))
    assert len(clbs) == 1
    assert clbs[0].resource_type == CLB_RESOURCE_TYPE == "AWS::ElasticLoadBalancing::LoadBalancer"


@mock_aws
def test_alb_resource_type_is_v2() -> None:
    session = _session()
    _alb_with_target_group(session)
    findings = LoadBalancerDetector()._detect_elbv2(session, REGION)
    assert findings[0].resource_type == "AWS::ElasticLoadBalancingV2::LoadBalancer"


@pytest.mark.parametrize("redact", [True, False])
@mock_aws
def test_same_clb_name_in_two_regions_has_distinct_display_ids(redact: bool) -> None:
    ids = []
    for region in ("us-east-1", "eu-west-1"):
        session = _session(region)
        _clb(session, region)
        clbs = _clb_findings(LoadBalancerDetector().detect(session, region, redact=redact))
        assert len(clbs) == 1
        ids.append(clbs[0].display_id)
        plan = clbs[0].exorcism_plan
        assert "aws elb delete-load-balancer" in plan
        if not redact:
            assert clbs[0].display_id == f"same-name-clb@{region}"
            # The command needs the real name, without the region suffix.
            assert "--load-balancer-name same-name-clb \\" in plan
    assert ids[0] != ids[1]


# ---------------------------------------------------------------------------
# Item 6: no day count for types without a reliable age
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("detector_id", ["elastic_ip", "load_balancer", "nat_gateway"])
def test_coroner_states_no_days_when_age_unknown(detector_id: str) -> None:
    finding = Finding(
        detector_id=detector_id,
        resource_type="AWS::Test::Resource",
        display_id="x-demo0001",
        region=REGION,
        size_label="N/A",
        age_days=0,
        evidence=["e"],
        monthly_cost_usd=1.0,
    )
    text = RuleBasedCoroner().explain(finding)["cause_of_death"]
    # Changed on purpose (fourteenth review, item 13): the NAT gateway text names
    # the fixed 14-day traffic window ("in the last 14 days"). That is the
    # observation window, not an idle age, so only that phrase is allowed.
    text = text.replace("in the last 14 days", "")
    assert not re.search(r"\d+\s+days?", text), text
    assert "0 days" not in text


@mock_aws
def test_scanned_eip_coroner_has_no_zero_days() -> None:
    session = _session()
    session.client("ec2", region_name=REGION).allocate_address(Domain="vpc")
    findings = ElasticIpDetector().detect(session, REGION)
    assert findings and findings[0].age_days == 0
    text = RuleBasedCoroner().explain(findings[0])["cause_of_death"]
    assert "0 days" not in text
    assert not re.search(r"\d+\s+days?", text)


# ---------------------------------------------------------------------------
# Item 7: redaction notice at the top of every exorcism plan
# ---------------------------------------------------------------------------

def test_redaction_notice_text() -> None:
    assert REDACTION_NOTICE == "# IDs are redacted; replace them with the real IDs before running."


@mock_aws
@pytest.mark.parametrize("redact", [True, False])
def test_every_detector_plan_has_notice_only_when_redacted(redact: bool) -> None:
    session = _session()
    ec2 = session.client("ec2", region_name=REGION)
    # One resource per detector type.
    ec2.create_volume(AvailabilityZone=f"{REGION}a", Size=10, VolumeType="gp3")
    ec2.allocate_address(Domain="vpc")
    image_id = ec2.describe_images(Owners=["amazon"])["Images"][0]["ImageId"]
    inst = ec2.run_instances(ImageId=image_id, MinCount=1, MaxCount=1)["Instances"][0]
    ec2.stop_instances(InstanceIds=[inst["InstanceId"]])
    _old_orphan_snapshot(session)
    _alb_with_target_group(session)
    _clb(session, REGION, name="notice-clb")
    vpc_id, subnet_ids = _subnets(ec2)
    alloc = ec2.allocate_address(Domain="vpc")["AllocationId"]
    ec2.create_nat_gateway(SubnetId=subnet_ids[0], AllocationId=alloc)

    later = datetime.now(timezone.utc) + timedelta(days=100)
    detectors = [
        EbsUnattachedDetector(),
        ElasticIpDetector(),
        StoppedInstanceDetector(),
        OrphanSnapshotDetector(),
        LoadBalancerDetector(),
        NatGatewayDetector(),
    ]
    seen: set[str] = set()
    with patch("zombiescope.detectors.orphan_snapshot._now_utc", return_value=later), \
            patch.object(NatGatewayDetector, "_get_total_bytes", return_value=0):
        for det in detectors:
            for f in det.detect(session, REGION, redact=redact):
                seen.add(f.detector_id)
                lines = f.exorcism_plan.splitlines()
                assert lines[0] == "# REVIEW BEFORE RUNNING"
                if redact:
                    assert lines[1] == REDACTION_NOTICE, f.detector_id
                else:
                    assert REDACTION_NOTICE not in f.exorcism_plan, f.detector_id
    assert seen == {d.DETECTOR_ID for d in detectors}
