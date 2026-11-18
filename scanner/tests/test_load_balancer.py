"""
T13 – Tests for LoadBalancerDetector using moto.
"""

from __future__ import annotations

import boto3
import pytest
from moto import mock_aws

from zombiescope.detectors.load_balancer import LoadBalancerDetector


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_session(region: str = "us-east-1") -> boto3.Session:
    return boto3.Session(
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
        aws_session_token="testing",
        region_name=region,
    )


def _create_vpc_and_subnets(ec2_client, region: str) -> tuple[str, list[str]]:
    """Create a VPC with two subnets in different AZs for LB creation."""
    vpc = ec2_client.create_vpc(CidrBlock="10.0.0.0/16")
    vpc_id = vpc["Vpc"]["VpcId"]

    azs = [f"{region}a", f"{region}b"]
    subnet_ids = []
    for i, az in enumerate(azs):
        s = ec2_client.create_subnet(
            VpcId=vpc_id,
            CidrBlock=f"10.0.{i}.0/24",
            AvailabilityZone=az,
        )
        subnet_ids.append(s["Subnet"]["SubnetId"])

    return vpc_id, subnet_ids


# ---------------------------------------------------------------------------
# Tests – ALB/NLB (elbv2)
# ---------------------------------------------------------------------------

@mock_aws
def test_detect_empty_alb_found() -> None:
    """An ALB with no target groups should produce a finding."""
    region = "us-east-1"
    session = _make_session(region)
    ec2 = session.client("ec2", region_name=region)
    elbv2 = session.client("elbv2", region_name=region)

    _, subnet_ids = _create_vpc_and_subnets(ec2, region)

    elbv2.create_load_balancer(
        Name="test-alb",
        Subnets=subnet_ids,
        Type="application",
        Scheme="internal",
    )

    detector = LoadBalancerDetector()
    findings = detector.detect(session, region)

    assert len(findings) >= 1
    alb_findings = [f for f in findings if "ALB" in " ".join(f.evidence)]
    assert len(alb_findings) >= 1


@mock_aws
def test_no_load_balancers_no_findings() -> None:
    region = "us-east-1"
    session = _make_session(region)

    detector = LoadBalancerDetector()
    findings = detector.detect(session, region)

    assert findings == []


@mock_aws
def test_finding_fields_populated() -> None:
    """All required Finding fields should be populated for an ALB finding."""
    region = "us-east-1"
    session = _make_session(region)
    ec2 = session.client("ec2", region_name=region)
    elbv2 = session.client("elbv2", region_name=region)

    _, subnet_ids = _create_vpc_and_subnets(ec2, region)

    elbv2.create_load_balancer(
        Name="test-alb",
        Subnets=subnet_ids,
        Type="application",
        Scheme="internal",
    )

    detector = LoadBalancerDetector()
    findings = detector.detect(session, region)

    assert len(findings) >= 1
    f = findings[0]

    assert f.detector_id == "load_balancer"
    assert f.resource_type == "AWS::ElasticLoadBalancingV2::LoadBalancer"
    assert f.display_id
    assert f.region == region
    assert f.size_label == "N/A"
    assert f.age_days >= 0
    assert len(f.evidence) >= 1
    assert f.monthly_cost_usd >= 0
    assert f.cost_is_estimate is True
    assert f.exorcism_plan.startswith("# REVIEW BEFORE RUNNING")
    assert f.coroner is None


@mock_aws
def test_ignore_tag_skips_alb() -> None:
    """ALB tagged zombiescope:ignore=true must be skipped."""
    region = "us-east-1"
    session = _make_session(region)
    ec2 = session.client("ec2", region_name=region)
    elbv2 = session.client("elbv2", region_name=region)

    _, subnet_ids = _create_vpc_and_subnets(ec2, region)

    lb_resp = elbv2.create_load_balancer(
        Name="test-ignored-alb",
        Subnets=subnet_ids,
        Type="application",
        Scheme="internal",
    )
    lb_arn = lb_resp["LoadBalancers"][0]["LoadBalancerArn"]

    elbv2.add_tags(
        ResourceArns=[lb_arn],
        Tags=[{"Key": "zombiescope:ignore", "Value": "true"}],
    )

    detector = LoadBalancerDetector()
    findings = detector.detect(session, region)

    lb_findings = [f for f in findings if "test-ignored-alb" in f.exorcism_plan or "ALB" in " ".join(f.evidence)]
    # The ignored ALB should not appear in the ignored result.
    # Note: Since there is only one LB and it's ignored, findings should be empty.
    assert len(findings) == 0


@mock_aws
def test_exorcism_plan_starts_with_review() -> None:
    """P09: exorcism plan must start with '# REVIEW BEFORE RUNNING'."""
    region = "us-east-1"
    session = _make_session(region)
    ec2 = session.client("ec2", region_name=region)
    elbv2 = session.client("elbv2", region_name=region)

    _, subnet_ids = _create_vpc_and_subnets(ec2, region)

    elbv2.create_load_balancer(
        Name="test-alb2",
        Subnets=subnet_ids,
        Type="application",
        Scheme="internal",
    )

    detector = LoadBalancerDetector()
    findings = detector.detect(session, region)

    for f in findings:
        assert f.exorcism_plan.startswith("# REVIEW BEFORE RUNNING")


def test_monthly_cost_non_negative() -> None:
    for lb_type in ("alb", "nlb", "clb"):
        for region in ("us-east-1", "ap-northeast-2", "xx-unknown-1"):
            assert LoadBalancerDetector.monthly_cost(lb_type, region) >= 0


def test_monthly_cost_fallback_region() -> None:
    cost = LoadBalancerDetector.monthly_cost("alb", "xx-unknown-99")
    assert cost >= 0


# ---------------------------------------------------------------------------
# Tests – CLB (classic)
# ---------------------------------------------------------------------------

@mock_aws
def test_detect_empty_clb_found() -> None:
    """A CLB with no instances should produce a finding."""
    region = "us-east-1"
    session = _make_session(region)
    ec2 = session.client("ec2", region_name=region)
    elb = session.client("elb", region_name=region)

    _, subnet_ids = _create_vpc_and_subnets(ec2, region)

    elb.create_load_balancer(
        LoadBalancerName="test-clb",
        Listeners=[
            {
                "Protocol": "HTTP",
                "LoadBalancerPort": 80,
                "InstanceProtocol": "HTTP",
                "InstancePort": 80,
            }
        ],
        Subnets=subnet_ids,
    )

    detector = LoadBalancerDetector()
    findings = detector.detect(session, region)

    clb_findings = [f for f in findings if "CLB" in " ".join(f.evidence)]
    assert len(clb_findings) >= 1
