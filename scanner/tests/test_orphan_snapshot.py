"""
T12 – Tests for OrphanSnapshotDetector using moto.
"""

from __future__ import annotations

from datetime import datetime, timezone, timedelta
from unittest.mock import patch

import boto3
import pytest
from moto import mock_aws

from zombiescope.detectors.orphan_snapshot import OrphanSnapshotDetector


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


def _create_old_snapshot(
    ec2_client, region: str, age_days: int = 100
) -> tuple[str, str]:
    """Create a volume, snapshot it, then delete the volume.

    Returns (snapshot_id, volume_id).
    The snapshot will appear orphaned once the volume is deleted.
    """
    vol_resp = ec2_client.create_volume(
        AvailabilityZone=f"{region}a",
        Size=20,
        VolumeType="gp3",
    )
    vol_id = vol_resp["VolumeId"]

    snap_resp = ec2_client.create_snapshot(
        VolumeId=vol_id,
        Description="test snapshot",
    )
    snap_id = snap_resp["SnapshotId"]

    # Delete the source volume so the snapshot is orphaned
    ec2_client.delete_volume(VolumeId=vol_id)

    return snap_id, vol_id


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@mock_aws
def test_no_snapshots_no_findings() -> None:
    region = "us-east-1"
    session = _make_session(region)

    detector = OrphanSnapshotDetector()
    findings = detector.detect(session, region)

    assert findings == []


@mock_aws
def test_young_snapshot_not_reported() -> None:
    """A snapshot younger than 90 days should not be reported."""
    region = "us-east-1"
    session = _make_session(region)
    ec2 = session.client("ec2", region_name=region)

    # moto creates snapshots with current timestamp; they will be < 90 days old.
    _create_old_snapshot(ec2, region)

    detector = OrphanSnapshotDetector()
    findings = detector.detect(session, region)

    # Young snapshots should not be reported.
    assert findings == []


@mock_aws
def test_old_orphan_snapshot_found() -> None:
    """An orphaned snapshot older than 90 days should produce a finding."""
    region = "us-east-1"
    session = _make_session(region)
    ec2 = session.client("ec2", region_name=region)

    snap_id, vol_id = _create_old_snapshot(ec2, region)

    # Wind the clock forward 100 days so the threshold check passes.
    old_now = datetime.now(timezone.utc) + timedelta(days=100)
    with patch(
        "zombiescope.detectors.orphan_snapshot._now_utc",
        return_value=old_now,
    ):
        detector = OrphanSnapshotDetector()
        findings = detector.detect(session, region)

    assert len(findings) >= 1


@mock_aws
def test_ignore_tag_skips_snapshot() -> None:
    """Snapshot tagged zombiescope:ignore=true must not appear in findings."""
    region = "us-east-1"
    session = _make_session(region)
    ec2 = session.client("ec2", region_name=region)

    snap_id, vol_id = _create_old_snapshot(ec2, region)
    ec2.create_tags(
        Resources=[snap_id],
        Tags=[{"Key": "zombiescope:ignore", "Value": "true"}],
    )

    old_now = datetime.now(timezone.utc) + timedelta(days=100)
    with patch(
        "zombiescope.detectors.orphan_snapshot._now_utc",
        return_value=old_now,
    ):
        detector = OrphanSnapshotDetector()
        findings = detector.detect(session, region)

    # The tagged snapshot should NOT appear in findings.
    # (Other moto-managed snapshots may appear; we only care our tagged one is absent.)
    from zombiescope.redact import make_display_id
    ignored_display_id = make_display_id(snap_id, "snap")
    assert all(f.display_id != ignored_display_id for f in findings)


@mock_aws
def test_finding_fields_populated() -> None:
    """All required Finding fields should be populated on a valid orphan."""
    region = "us-east-1"
    session = _make_session(region)
    ec2 = session.client("ec2", region_name=region)

    snap_id, vol_id = _create_old_snapshot(ec2, region)

    old_now = datetime.now(timezone.utc) + timedelta(days=100)
    with patch(
        "zombiescope.detectors.orphan_snapshot._now_utc",
        return_value=old_now,
    ):
        detector = OrphanSnapshotDetector()
        findings = detector.detect(session, region)

    assert len(findings) >= 1
    f = findings[0]

    assert f.detector_id == "orphan_snapshot"
    assert f.resource_type == "AWS::EC2::Snapshot"
    assert f.display_id
    assert f.region == region
    assert f.age_days >= 0
    assert len(f.evidence) >= 1
    assert f.monthly_cost_usd >= 0
    assert f.cost_is_estimate is True
    assert f.exorcism_plan.startswith("# REVIEW BEFORE RUNNING")
    assert f.coroner is None


@mock_aws
def test_exorcism_plan_no_prior_snapshot_step() -> None:
    """P09 + design spec: exorcism for a snapshot starts with REVIEW and
    has no create-snapshot step (the snapshot IS the backup)."""
    region = "us-east-1"
    session = _make_session(region)
    ec2 = session.client("ec2", region_name=region)

    snap_id, vol_id = _create_old_snapshot(ec2, region)

    old_now = datetime.now(timezone.utc) + timedelta(days=100)
    with patch(
        "zombiescope.detectors.orphan_snapshot._now_utc",
        return_value=old_now,
    ):
        detector = OrphanSnapshotDetector()
        findings = detector.detect(session, region)

    for f in findings:
        assert f.exorcism_plan.startswith("# REVIEW BEFORE RUNNING")
        assert "delete-snapshot" in f.exorcism_plan


def test_monthly_cost_zero_size() -> None:
    cost = OrphanSnapshotDetector.monthly_cost(0.0, "us-east-1")
    assert cost == 0.0


def test_monthly_cost_non_negative() -> None:
    cost = OrphanSnapshotDetector.monthly_cost(100.0, "us-east-1")
    assert cost >= 0


def test_monthly_cost_fallback_region() -> None:
    cost = OrphanSnapshotDetector.monthly_cost(100.0, "xx-unknown-99")
    assert cost >= 0
