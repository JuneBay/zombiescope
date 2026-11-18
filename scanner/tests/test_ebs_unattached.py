"""
T09 – Tests for EbsUnattachedDetector using moto.
"""

from __future__ import annotations

import boto3
import pytest
from moto import mock_aws

from zombiescope.detectors.ebs_unattached import EbsUnattachedDetector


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


@mock_aws
def _create_volume(region: str, volume_type: str = "gp3", size: int = 100) -> str:
    """Create an unattached (available) EBS volume and return its ID."""
    ec2 = boto3.client(
        "ec2",
        region_name=region,
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
        aws_session_token="testing",
    )
    az = f"{region}a"
    resp = ec2.create_volume(
        AvailabilityZone=az,
        Size=size,
        VolumeType=volume_type,
    )
    return resp["VolumeId"]


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@mock_aws
def test_detect_unattached_volume_found() -> None:
    """An unattached volume should produce exactly one finding."""
    region = "us-east-1"
    session = _make_session(region)
    ec2 = session.client("ec2", region_name=region)

    ec2.create_volume(
        AvailabilityZone=f"{region}a",
        Size=50,
        VolumeType="gp3",
    )

    detector = EbsUnattachedDetector()
    findings = detector.detect(session, region)

    assert len(findings) == 1


@mock_aws
def test_detect_no_volumes() -> None:
    """With no volumes in the region, findings should be empty."""
    region = "us-east-1"
    session = _make_session(region)

    detector = EbsUnattachedDetector()
    findings = detector.detect(session, region)

    assert findings == []


@mock_aws
def test_finding_fields_populated() -> None:
    """Every required Finding field should be populated."""
    region = "us-east-1"
    session = _make_session(region)
    ec2 = session.client("ec2", region_name=region)

    ec2.create_volume(
        AvailabilityZone=f"{region}a",
        Size=200,
        VolumeType="gp2",
    )

    detector = EbsUnattachedDetector()
    findings = detector.detect(session, region)

    assert len(findings) == 1
    f = findings[0]

    assert f.detector_id == "ebs_unattached"
    assert f.resource_type == "AWS::EC2::Volume"
    assert f.display_id  # non-empty
    assert f.region == region
    assert f.size_label == "200 GiB"
    assert f.age_days >= 0
    assert len(f.evidence) >= 1
    assert f.monthly_cost_usd >= 0
    assert f.cost_is_estimate is True
    assert f.exorcism_plan.startswith("# REVIEW BEFORE RUNNING")
    # coroner is None by default
    assert f.coroner is None


@mock_aws
def test_ignore_tag_skips_volume() -> None:
    """Volume tagged zombiescope:ignore=true must be skipped."""
    region = "us-east-1"
    session = _make_session(region)
    ec2 = session.client("ec2", region_name=region)

    resp = ec2.create_volume(
        AvailabilityZone=f"{region}a",
        Size=100,
        VolumeType="gp3",
    )
    vol_id = resp["VolumeId"]
    ec2.create_tags(
        Resources=[vol_id],
        Tags=[{"Key": "zombiescope:ignore", "Value": "true"}],
    )

    detector = EbsUnattachedDetector()
    findings = detector.detect(session, region)

    assert findings == []


@mock_aws
def test_ignore_tag_case_insensitive() -> None:
    """Tag value 'True' (capital T) should also trigger the skip."""
    region = "us-east-1"
    session = _make_session(region)
    ec2 = session.client("ec2", region_name=region)

    resp = ec2.create_volume(
        AvailabilityZone=f"{region}a",
        Size=100,
        VolumeType="gp3",
    )
    vol_id = resp["VolumeId"]
    ec2.create_tags(
        Resources=[vol_id],
        Tags=[{"Key": "zombiescope:ignore", "Value": "True"}],
    )

    detector = EbsUnattachedDetector()
    findings = detector.detect(session, region)

    assert findings == []


@mock_aws
def test_multiple_volumes() -> None:
    """Multiple unattached volumes should all produce findings."""
    region = "us-east-1"
    session = _make_session(region)
    ec2 = session.client("ec2", region_name=region)

    for size in (10, 50, 100):
        ec2.create_volume(
            AvailabilityZone=f"{region}a",
            Size=size,
            VolumeType="gp3",
        )

    detector = EbsUnattachedDetector()
    findings = detector.detect(session, region)

    assert len(findings) == 3


@mock_aws
def test_cost_is_non_negative() -> None:
    """Finding cost should always be >= 0."""
    region = "us-east-1"
    session = _make_session(region)
    ec2 = session.client("ec2", region_name=region)

    ec2.create_volume(
        AvailabilityZone=f"{region}a",
        Size=100,
        VolumeType="sc1",
    )

    detector = EbsUnattachedDetector()
    findings = detector.detect(session, region)

    assert all(f.monthly_cost_usd >= 0 for f in findings)


@mock_aws
def test_exorcism_plan_starts_with_review() -> None:
    """P09: exorcism plan must start with '# REVIEW BEFORE RUNNING'."""
    region = "us-east-1"
    session = _make_session(region)
    ec2 = session.client("ec2", region_name=region)

    ec2.create_volume(
        AvailabilityZone=f"{region}a",
        Size=100,
        VolumeType="gp3",
    )

    detector = EbsUnattachedDetector()
    findings = detector.detect(session, region)

    assert all(f.exorcism_plan.startswith("# REVIEW BEFORE RUNNING") for f in findings)


@mock_aws
def test_fallback_region_cost_non_negative() -> None:
    """Cost function with an unknown region should still return >= 0."""
    cost = EbsUnattachedDetector.monthly_cost(100, "gp3", "xx-unknown-99")
    assert cost >= 0


def test_monthly_cost_zero_size() -> None:
    """P08: cost with size 0 must be 0.0."""
    for vt in ("gp2", "gp3", "io1", "io2", "st1", "sc1"):
        assert EbsUnattachedDetector.monthly_cost(0.0, vt, "us-east-1") == 0.0
