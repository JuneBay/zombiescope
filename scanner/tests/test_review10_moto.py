"""
Tenth review, item 1, with moto: a snapshot copied from another region is
reported without claiming its source volume is gone, and snapshots tagged by
AWS Backup or Data Lifecycle Manager are skipped.

EC2 API reference, Snapshot.VolumeId
(https://docs.aws.amazon.com/AWSEC2/latest/APIReference/API_Snapshot.html):
snapshots created by a copy snapshot operation have an arbitrary volume ID.

No test calls AWS.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import boto3
import pytest
from moto import mock_aws

from zombiescope.detectors.orphan_snapshot import OrphanSnapshotDetector


def _session() -> boto3.Session:
    return boto3.Session(
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
        aws_session_token="testing",
        region_name="us-east-1",
    )


def _detect_200_days_later(session: boto3.Session, region: str):
    later = datetime.now(timezone.utc) + timedelta(days=200)
    with patch("zombiescope.detectors.orphan_snapshot._now_utc", return_value=later):
        return OrphanSnapshotDetector().detect(session, region, redact=False)


def _snapshot_in(ec2, region: str) -> str:
    vol = ec2.create_volume(AvailabilityZone=f"{region}a", Size=8, VolumeType="gp3")
    return ec2.create_snapshot(VolumeId=vol["VolumeId"], Description="src")["SnapshotId"]


@mock_aws
def test_cross_region_copy_is_reported_as_not_found_and_maybe_a_copy() -> None:
    session = _session()
    src = session.client("ec2", region_name="us-west-2")
    src_snap = _snapshot_in(src, "us-west-2")  # source volume stays in us-west-2

    dst = session.client("ec2", region_name="us-east-1")
    copy_id = dst.copy_snapshot(SourceRegion="us-west-2", SourceSnapshotId=src_snap)["SnapshotId"]

    findings = _detect_200_days_later(session, "us-east-1")
    # moto also serves its own default snapshots; pick ours by ID.
    mine = [f for f in findings if f.display_id == copy_id]
    assert len(mine) == 1
    source_lines = [line for line in mine[0].evidence if line.startswith("Source volume:")]
    assert len(source_lines) == 1
    assert "not found" in source_lines[0]
    assert "copy" in source_lines[0]
    assert "no longer exists" not in " ".join(mine[0].evidence)
    assert "copy you keep on purpose" in mine[0].exorcism_plan


@pytest.mark.parametrize("key", ["aws:backup:source-resource"])
@mock_aws
def test_snapshot_tagged_by_a_backup_service_is_skipped(key: str) -> None:
    session = _session()
    ec2 = session.client("ec2", region_name="us-east-1")
    vol = ec2.create_volume(AvailabilityZone="us-east-1a", Size=8, VolumeType="gp3")
    snap = ec2.create_snapshot(
        VolumeId=vol["VolumeId"],
        Description="managed",
        TagSpecifications=[
            {"ResourceType": "snapshot", "Tags": [{"Key": key, "Value": "x"}]}
        ],
    )["SnapshotId"]
    ec2.delete_volume(VolumeId=vol["VolumeId"])

    tags = ec2.describe_snapshots(SnapshotIds=[snap])["Snapshots"][0].get("Tags", [])
    assert {t["Key"] for t in tags} == {key}  # moto kept the tag

    findings = _detect_200_days_later(session, "us-east-1")
    assert [f for f in findings if f.display_id == snap] == []
    # Control: the same detector run still reports other old snapshots.
    assert findings


# Changed on purpose (eleventh review, item 1): aws:dlm: is no longer skipped.
@mock_aws
def test_dlm_tagged_snapshot_with_deleted_volume_is_reported() -> None:
    session = _session()
    ec2 = session.client("ec2", region_name="us-east-1")
    vol = ec2.create_volume(AvailabilityZone="us-east-1a", Size=8, VolumeType="gp3")
    snap = ec2.create_snapshot(
        VolumeId=vol["VolumeId"],
        Description="dlm",
        TagSpecifications=[
            {
                "ResourceType": "snapshot",
                "Tags": [{"Key": "aws:dlm:lifecycle-policy-id", "Value": "x"}],
            }
        ],
    )["SnapshotId"]
    ec2.delete_volume(VolumeId=vol["VolumeId"])

    mine = [f for f in _detect_200_days_later(session, "us-east-1") if f.display_id == snap]
    assert len(mine) == 1
    assert any("Tagged by Data Lifecycle Manager with no aws:dlm:expirationTime" in e for e in mine[0].evidence)
