"""
T11 – Tests for StoppedInstanceDetector using moto.
"""

from __future__ import annotations

import boto3
import pytest
from moto import mock_aws

from zombiescope.detectors.stopped_instance import StoppedInstanceDetector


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


def _get_default_ami(ec2_client, region: str) -> str:
    """Get the first available Amazon Linux AMI from moto."""
    resp = ec2_client.describe_images(
        Filters=[{"Name": "name", "Values": ["amzn2-ami-kernel-*"]}]
    )
    if resp["Images"]:
        return resp["Images"][0]["ImageId"]
    # moto always provides at least one image
    resp = ec2_client.describe_images(Owners=["amazon"])
    if resp["Images"]:
        return resp["Images"][0]["ImageId"]
    # Fallback: moto stock AMI
    return "ami-12345678"


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@mock_aws
def test_detect_stopped_instance_found() -> None:
    """A stopped instance with EBS volumes should produce one finding."""
    region = "us-east-1"
    session = _make_session(region)
    ec2 = session.client("ec2", region_name=region)

    ami_id = _get_default_ami(ec2, region)
    run_resp = ec2.run_instances(
        ImageId=ami_id,
        MinCount=1,
        MaxCount=1,
        InstanceType="t2.micro",
    )
    inst_id = run_resp["Instances"][0]["InstanceId"]
    ec2.stop_instances(InstanceIds=[inst_id])

    detector = StoppedInstanceDetector()
    findings = detector.detect(session, region)

    assert len(findings) >= 1


@mock_aws
def test_no_stopped_instances_no_findings() -> None:
    """With no stopped instances, findings should be empty."""
    region = "us-east-1"
    session = _make_session(region)

    detector = StoppedInstanceDetector()
    findings = detector.detect(session, region)

    assert findings == []


@mock_aws
def test_finding_fields_populated() -> None:
    """All required Finding fields should be populated."""
    region = "us-east-1"
    session = _make_session(region)
    ec2 = session.client("ec2", region_name=region)

    ami_id = _get_default_ami(ec2, region)
    run_resp = ec2.run_instances(
        ImageId=ami_id,
        MinCount=1,
        MaxCount=1,
        InstanceType="t2.micro",
    )
    inst_id = run_resp["Instances"][0]["InstanceId"]
    ec2.stop_instances(InstanceIds=[inst_id])

    detector = StoppedInstanceDetector()
    findings = detector.detect(session, region)

    assert len(findings) >= 1
    f = findings[0]

    assert f.detector_id == "stopped_instance"
    assert f.resource_type == "AWS::EC2::Instance"
    assert f.display_id  # non-empty
    assert f.region == region
    assert f.age_days >= 0
    assert len(f.evidence) >= 1
    assert f.monthly_cost_usd >= 0
    assert f.cost_is_estimate is True
    assert f.exorcism_plan.startswith("# REVIEW BEFORE RUNNING")
    assert f.coroner is None


@mock_aws
def test_ignore_tag_skips_instance() -> None:
    """Instance tagged zombiescope:ignore=true must be skipped."""
    region = "us-east-1"
    session = _make_session(region)
    ec2 = session.client("ec2", region_name=region)

    ami_id = _get_default_ami(ec2, region)
    run_resp = ec2.run_instances(
        ImageId=ami_id,
        MinCount=1,
        MaxCount=1,
        InstanceType="t2.micro",
        TagSpecifications=[
            {
                "ResourceType": "instance",
                "Tags": [{"Key": "zombiescope:ignore", "Value": "true"}],
            }
        ],
    )
    inst_id = run_resp["Instances"][0]["InstanceId"]
    ec2.stop_instances(InstanceIds=[inst_id])

    detector = StoppedInstanceDetector()
    findings = detector.detect(session, region)

    assert findings == []


@mock_aws
def test_exorcism_plan_starts_with_review() -> None:
    """P09: exorcism plan must start with '# REVIEW BEFORE RUNNING'."""
    region = "us-east-1"
    session = _make_session(region)
    ec2 = session.client("ec2", region_name=region)

    ami_id = _get_default_ami(ec2, region)
    run_resp = ec2.run_instances(
        ImageId=ami_id,
        MinCount=1,
        MaxCount=1,
        InstanceType="t2.micro",
    )
    inst_id = run_resp["Instances"][0]["InstanceId"]
    ec2.stop_instances(InstanceIds=[inst_id])

    detector = StoppedInstanceDetector()
    findings = detector.detect(session, region)

    for f in findings:
        assert f.exorcism_plan.startswith("# REVIEW BEFORE RUNNING")


def test_monthly_cost_zero_volumes() -> None:
    """Cost with empty volume lists is 0.0."""
    cost = StoppedInstanceDetector.monthly_cost([], [], "us-east-1")
    assert cost == 0.0


def test_monthly_cost_non_negative() -> None:
    """Cost is always >= 0."""
    cost = StoppedInstanceDetector.monthly_cost([100.0, 50.0], ["gp3", "gp2"], "us-east-1")
    assert cost >= 0


def test_monthly_cost_fallback_region() -> None:
    """Cost function falls back gracefully for unknown regions."""
    cost = StoppedInstanceDetector.monthly_cost([100.0], ["gp3"], "xx-unknown-99")
    assert cost >= 0
