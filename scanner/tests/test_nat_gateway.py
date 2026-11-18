"""
T14 – Tests for NatGatewayDetector using moto and mocked CloudWatch.
"""

from __future__ import annotations

from unittest.mock import patch, MagicMock

import boto3
import pytest
from moto import mock_aws

from zombiescope.detectors.nat_gateway import NatGatewayDetector, _BYTES_THRESHOLD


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


def _create_nat_gateway(session: boto3.Session, region: str) -> str:
    """Create a NAT gateway in the first available subnet and return its ID."""
    ec2 = session.client("ec2", region_name=region)

    # Create a VPC and subnet
    vpc = ec2.create_vpc(CidrBlock="10.0.0.0/16")
    vpc_id = vpc["Vpc"]["VpcId"]

    subnet = ec2.create_subnet(
        VpcId=vpc_id,
        CidrBlock="10.0.0.0/24",
        AvailabilityZone=f"{region}a",
    )
    subnet_id = subnet["Subnet"]["SubnetId"]

    # Allocate an EIP for the NAT gateway
    eip = ec2.allocate_address(Domain="vpc")
    alloc_id = eip["AllocationId"]

    resp = ec2.create_nat_gateway(
        SubnetId=subnet_id,
        AllocationId=alloc_id,
    )
    return resp["NatGateway"]["NatGatewayId"]


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@mock_aws
def test_no_nat_gateways_no_findings() -> None:
    region = "us-east-1"
    session = _make_session(region)

    detector = NatGatewayDetector()
    findings = detector.detect(session, region)

    assert findings == []


@mock_aws
def test_low_traffic_nat_gateway_found() -> None:
    """A NAT gateway with zero traffic (< 1 MiB) should produce a finding."""
    region = "us-east-1"
    session = _make_session(region)
    nat_id = _create_nat_gateway(session, region)

    # Patch CloudWatch to return 0 bytes
    with patch.object(
        NatGatewayDetector, "_get_total_bytes", return_value=0
    ):
        detector = NatGatewayDetector()
        findings = detector.detect(session, region)

    assert len(findings) >= 1


@mock_aws
def test_high_traffic_nat_gateway_not_reported() -> None:
    """A NAT gateway with traffic above threshold should not be reported."""
    region = "us-east-1"
    session = _make_session(region)
    _create_nat_gateway(session, region)

    # Patch CloudWatch to return lots of bytes
    with patch.object(
        NatGatewayDetector, "_get_total_bytes", return_value=10_000_000
    ):
        detector = NatGatewayDetector()
        findings = detector.detect(session, region)

    assert findings == []


@mock_aws
def test_finding_fields_populated() -> None:
    """All required Finding fields should be populated."""
    region = "us-east-1"
    session = _make_session(region)
    _create_nat_gateway(session, region)

    with patch.object(
        NatGatewayDetector, "_get_total_bytes", return_value=0
    ):
        detector = NatGatewayDetector()
        findings = detector.detect(session, region)

    assert len(findings) >= 1
    f = findings[0]

    assert f.detector_id == "nat_gateway"
    assert f.resource_type == "AWS::EC2::NatGateway"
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
def test_ignore_tag_skips_nat_gateway() -> None:
    """NAT gateway tagged zombiescope:ignore=true must be skipped."""
    region = "us-east-1"
    session = _make_session(region)
    ec2 = session.client("ec2", region_name=region)
    nat_id = _create_nat_gateway(session, region)

    ec2.create_tags(
        Resources=[nat_id],
        Tags=[{"Key": "zombiescope:ignore", "Value": "true"}],
    )

    with patch.object(
        NatGatewayDetector, "_get_total_bytes", return_value=0
    ):
        detector = NatGatewayDetector()
        findings = detector.detect(session, region)

    assert findings == []


@mock_aws
def test_exorcism_plan_starts_with_review() -> None:
    """P09: exorcism plan must start with '# REVIEW BEFORE RUNNING'."""
    region = "us-east-1"
    session = _make_session(region)
    _create_nat_gateway(session, region)

    with patch.object(
        NatGatewayDetector, "_get_total_bytes", return_value=0
    ):
        detector = NatGatewayDetector()
        findings = detector.detect(session, region)

    for f in findings:
        assert f.exorcism_plan.startswith("# REVIEW BEFORE RUNNING")


def test_monthly_cost_non_negative() -> None:
    for region in ("us-east-1", "ap-northeast-2", "eu-central-1", "xx-unknown-1"):
        assert NatGatewayDetector.monthly_cost(region) >= 0


def test_monthly_cost_fallback_region() -> None:
    cost = NatGatewayDetector.monthly_cost("xx-unknown-99")
    assert cost >= 0


@mock_aws
def test_threshold_boundary_exactly_at_threshold_not_reported() -> None:
    """Traffic exactly at or above threshold should not create a finding."""
    region = "us-east-1"
    session = _make_session(region)
    _create_nat_gateway(session, region)

    with patch.object(
        NatGatewayDetector, "_get_total_bytes", return_value=_BYTES_THRESHOLD
    ):
        detector = NatGatewayDetector()
        findings = detector.detect(session, region)

    assert findings == []


@mock_aws
def test_threshold_boundary_just_below_threshold_reported() -> None:
    """Traffic just below threshold should create a finding."""
    region = "us-east-1"
    session = _make_session(region)
    _create_nat_gateway(session, region)

    with patch.object(
        NatGatewayDetector, "_get_total_bytes", return_value=_BYTES_THRESHOLD - 1
    ):
        detector = NatGatewayDetector()
        findings = detector.detect(session, region)

    assert len(findings) >= 1
