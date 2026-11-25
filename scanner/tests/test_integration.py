"""
Integration test for the full scanning pipeline.

Uses moto to mock AWS APIs for all six service areas (EC2, ELB, VPC).
Scans end-to-end and verifies:
  - Report passes schema validation
  - Property P10: all age_days >= 0
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import boto3
import pytest
from moto import mock_aws
import json

from zombiescope.scan import scan_all
from zombiescope.detectors.ebs_unattached import EbsUnattachedDetector
from zombiescope.detectors.elastic_ip import ElasticIpDetector
from zombiescope.detectors.stopped_instance import StoppedInstanceDetector
from zombiescope.detectors.orphan_snapshot import OrphanSnapshotDetector
from zombiescope.detectors.load_balancer import LoadBalancerDetector
from zombiescope.detectors.nat_gateway import NatGatewayDetector
from zombiescope.report import ReportBuilder, _validate_against_schema


DETECTORS = [
    EbsUnattachedDetector(),
    ElasticIpDetector(),
    StoppedInstanceDetector(),
    OrphanSnapshotDetector(),
    LoadBalancerDetector(),
    NatGatewayDetector(),
]


@mock_aws
def test_integration_full_scan_produces_valid_report():
    """Full end-to-end scan with moto: report is valid and findings are reasonable."""
    # Setup: create some zombie resources in moto-mocked AWS
    ec2 = boto3.client("ec2", region_name="us-east-1")
    elbv2 = boto3.client("elbv2", region_name="us-east-1")
    elb = boto3.client("elb", region_name="us-east-1")
    cw = boto3.client("cloudwatch", region_name="us-east-1")

    # Create an unattached EBS volume
    vol = ec2.create_volume(Size=100, AvailabilityZone="us-east-1a")
    vol_id = vol["VolumeId"]

    # Create an unassociated Elastic IP
    eip = ec2.allocate_address(Domain="vpc")
    eip_id = eip["AllocationId"]

    # Create a stopped instance with EBS storage
    img = ec2.describe_images(Filters=[{"Name": "name", "Values": ["*amzn*"]}])
    if img["Images"]:
        image_id = img["Images"][0]["ImageId"]
    else:
        # Fallback: use a dummy AMI ID (moto accepts any ID)
        image_id = "ami-12345678"
    
    instance = ec2.run_instances(ImageId=image_id, MinCount=1, MaxCount=1)
    instance_id = instance["Instances"][0]["InstanceId"]
    ec2.stop_instances(InstanceIds=[instance_id])

    # Create an orphan snapshot (volume does not exist)
    snap = ec2.create_snapshot(VolumeId=vol_id, Description="Test snapshot")
    snap_id = snap["SnapshotId"]
    
    # Delete the volume so the snapshot becomes orphaned
    ec2.delete_volume(VolumeId=vol_id)

    # Create a NAT gateway (will have no traffic, hence be idle)
    vpc = ec2.create_vpc(CidrBlock="10.0.0.0/16")
    vpc_id = vpc["Vpc"]["VpcId"]
    
    subnet = ec2.create_subnet(VpcId=vpc_id, CidrBlock="10.0.1.0/24", AvailabilityZone="us-east-1a")
    subnet_id = subnet["Subnet"]["SubnetId"]
    
    eip2 = ec2.allocate_address(Domain="vpc", NetworkBorderGroup="us-east-1")
    nat = ec2.create_nat_gateway(SubnetId=subnet_id, AllocationId=eip2["AllocationId"])
    nat_id = nat["NatGateway"]["NatGatewayId"]

    # Create an empty ALB (ALBv2 with no targets)
    try:
        lb = elbv2.create_load_balancer(
            Name="test-alb",
            Subnets=[subnet_id],
            Scheme="internet-facing",
        )
        alb_arn = lb["LoadBalancers"][0]["LoadBalancerArn"]
    except Exception:
        # If ALB creation fails in moto, skip this part
        alb_arn = None

    # ─────────────────────────────────────────────────────────────────────
    # Run the full scan
    # ─────────────────────────────────────────────────────────────────────
    result = scan_all(
        regions=["us-east-1"],
        detectors=DETECTORS,
        max_workers=1,
    )

    findings = result.findings
    regions_scanned = result.regions_scanned
    regions_skipped = result.regions_skipped

    # ─────────────────────────────────────────────────────────────────────
    # Verify findings exist
    # ─────────────────────────────────────────────────────────────────────
    assert len(findings) > 0, "Expected at least one finding from zombie resources"

    # ─────────────────────────────────────────────────────────────────────
    # Build report and validate against schema
    # ─────────────────────────────────────────────────────────────────────
    builder = ReportBuilder(
        findings=findings,
        regions_scanned=regions_scanned,
        regions_skipped=regions_skipped,
        coroner=None,
        redacted=True,
    )

    # This also validates
    builder.validate()
    report = builder.build()

    # ─────────────────────────────────────────────────────────────────────
    # Property P10: age_days >= 0 for all findings
    # ─────────────────────────────────────────────────────────────────────
    for finding in report["findings"]:
        assert finding["age_days"] >= 0, (
            f"Finding has negative age_days: {finding['display_id']} "
            f"in {finding['region']} (age={finding['age_days']})"
        )

    # ─────────────────────────────────────────────────────────────────────
    # Verify schema compliance more thoroughly
    # ─────────────────────────────────────────────────────────────────────
    assert report["schema_version"] == "1.1.0"
    assert "meta" in report
    assert "findings" in report
    
    meta = report["meta"]
    assert "scanned_at" in meta
    assert "scanner_version" in meta
    assert "regions_scanned" in meta
    assert "regions_skipped" in meta
    assert "coroner_enabled" in meta
    assert "redacted" in meta
    
    # Verify meta never contains account IDs or ARNs
    meta_str = json.dumps(meta)
    assert "arn:" not in meta_str.lower()


@mock_aws
def test_integration_empty_scan_produces_valid_report():
    """Scan with no zombie resources still produces a valid report."""
    # Create no zombie resources; just scan

    result = scan_all(
        regions=["us-east-1"],
        detectors=DETECTORS,
        max_workers=1,
    )

    findings = result.findings
    regions_scanned = result.regions_scanned
    regions_skipped = result.regions_skipped

    # Empty findings is valid
    assert len(findings) == 0, "No zombie resources created, so no findings expected"
    assert "us-east-1" in regions_scanned

    builder = ReportBuilder(
        findings=findings,
        regions_scanned=regions_scanned,
        regions_skipped=regions_skipped,
        coroner=None,
        redacted=True,
    )

    builder.validate()
    report = builder.build()

    assert report["schema_version"] == "1.1.0"
    assert len(report["findings"]) == 0


@mock_aws
def test_integration_multiple_regions():
    """Scan multiple regions and build valid report."""
    # Setup EBS volume in us-west-2
    ec2_west = boto3.client("ec2", region_name="us-west-2")
    ec2_west.create_volume(Size=50, AvailabilityZone="us-west-2a")

    # Scan both regions
    result = scan_all(
        regions=["us-east-1", "us-west-2"],
        detectors=DETECTORS,
        max_workers=2,
    )

    findings = result.findings
    regions_scanned = result.regions_scanned
    regions_skipped = result.regions_skipped

    # Check that both regions were scanned
    assert "us-east-1" in regions_scanned
    assert "us-west-2" in regions_scanned

    # Build and validate report
    builder = ReportBuilder(
        findings=findings,
        regions_scanned=regions_scanned,
        regions_skipped=regions_skipped,
        coroner=None,
        redacted=True,
    )

    builder.validate()
    report = builder.build()

    # Verify at least one finding exists (the volume we created)
    assert len(report["findings"]) >= 1

    # Verify all findings have valid age_days (P10)
    for finding in report["findings"]:
        assert finding["age_days"] >= 0
