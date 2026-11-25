"""
Detector: Orphaned EBS Snapshots (orphan_snapshot)

Finds snapshots that are:
  - owned by this account (owner-id=self)
  - older than 90 days
  - whose source volume is not found (copies have an arbitrary volume ID, so
    this does not prove the volume is gone)
  - not referenced by any AMI (disabled AMIs included)

Snapshots tagged `zombiescope:ignore=true` or `zombiescope:backup`, snapshots
with a tag key starting with `aws:backup:` (managed by AWS Backup), and
snapshots whose description starts with "ZombieScope pre-delete backup"
(made by the cleanup plans), are skipped.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

import boto3
from botocore.exceptions import ClientError

from zombiescope.detectors.base import BaseDetector, Finding
from zombiescope.detectors.ebs_unattached import BACKUP_DESCRIPTION, BACKUP_TAG_KEY
from zombiescope.redact import resolve_display_id, with_redaction_notice
from zombiescope.resources import load_price_table
from zombiescope.retry import aws_call, paginate_all

# ---------------------------------------------------------------------------
# Price table (snapshot rates from ebs.json)
# ---------------------------------------------------------------------------

_PRICE_DATA: dict[str, Any] = load_price_table("ebs")
_REGIONS: dict[str, dict[str, float]] = _PRICE_DATA["regions"]
_FALLBACK_REGION: str = _PRICE_DATA["fallback_region"]

_ORPHAN_AGE_THRESHOLD_DAYS = 90

# Tag key prefix set by AWS Backup (skipped). aws:dlm: snapshots are reported:
# DLM no longer manages a snapshot once its source volume is gone.
_MANAGED_TAG_PREFIXES = ("aws:backup:",)
_DLM_TAG_PREFIX = "aws:dlm:"

DLM_EVIDENCE = (
    "Tagged by Data Lifecycle Manager (aws:dlm:); DLM no longer manages a "
    "snapshot once its source volume is gone"
)
ARCHIVE_EVIDENCE = (
    "Storage tier: archive (estimate uses the standard snapshot rate; archived "
    "snapshots have a 90-day minimum archive period and an early deletion is "
    "charged pro rata)"
)

SNAPSHOT_COST_NOTE = (
    "Note: estimate uses the full source volume size; AWS bills only the "
    "blocks stored, so the real cost may be lower"
)


def _get_snapshot_rate(region: str) -> tuple[float, bool]:
    region_data = _REGIONS.get(region)
    fallback = False
    if region_data is None:
        region_data = _REGIONS[_FALLBACK_REGION]
        fallback = True
    return region_data.get("snapshot", 0.05), fallback


def _now_utc() -> datetime:
    """Return current UTC time. Extracted so tests can monkeypatch it."""
    return datetime.now(timezone.utc)


class OrphanSnapshotDetector(BaseDetector):
    """Detects orphaned EBS snapshots (source volume not found, no AMI ref, age > 90d)."""

    DETECTOR_ID = "orphan_snapshot"
    RESOURCE_TYPE = "AWS::EC2::Snapshot"

    # -- detect --------------------------------------------------------------

    def detect(
        self, session: boto3.Session, region: str, redact: bool = True
    ) -> list[Finding]:
        ec2 = session.client("ec2", region_name=region)
        findings: list[Finding] = []

        now = _now_utc()
        threshold = now - timedelta(days=_ORPHAN_AGE_THRESHOLD_DAYS)

        # Build the set of snapshot IDs referenced by account-owned AMIs once,
        # so we don't call DescribeImages per snapshot (and avoid the
        # block-device-mapping.snapshot-id filter which is not widely supported).
        # If the AMI listing fails, the error propagates: treating every
        # snapshot as unreferenced would report false orphans.
        ami_snap_ids: set[str] = set()
        ami_paginator = ec2.get_paginator("describe_images")
        # IncludeDisabled=True: by default DescribeImages leaves out disabled
        # AMIs, and a disabled AMI still references its snapshots.
        for ami_page in paginate_all(
            ami_paginator, Owners=["self"], IncludeDisabled=True
        ):
            for image in ami_page.get("Images", []):
                for bdm in image.get("BlockDeviceMappings", []):
                    ebs = bdm.get("Ebs", {})
                    snap_ref = ebs.get("SnapshotId")
                    if snap_ref:
                        ami_snap_ids.add(snap_ref)

        paginator = ec2.get_paginator("describe_snapshots")
        pages = paginate_all(paginator, OwnerIds=["self"])

        for page in pages:
            for snap in page["Snapshots"]:
                # Skip ignored
                tags = {t["Key"]: t["Value"] for t in snap.get("Tags", [])}
                if tags.get("zombiescope:ignore", "").lower() == "true":
                    continue
                # Backups made by ZombieScope cleanup plans are not orphans.
                if BACKUP_TAG_KEY in tags or str(snap.get("Description", "")).startswith(
                    BACKUP_DESCRIPTION
                ):
                    continue
                # Snapshots managed by AWS Backup are owned by a backup service,
                # not orphans. aws:dlm: snapshots are not skipped: DLM stops
                # managing a snapshot once its source volume is gone.
                if any(k.startswith(_MANAGED_TAG_PREFIXES) for k in tags):
                    continue
                is_dlm = any(k.startswith(_DLM_TAG_PREFIX) for k in tags)
                is_archived = snap.get("StorageTier") == "archive"
                start_time: datetime = snap["StartTime"]
                if start_time.tzinfo is None:
                    start_time = start_time.replace(tzinfo=timezone.utc)

                # Only consider snapshots older than threshold
                if start_time > threshold:
                    continue

                snap_id: str = snap["SnapshotId"]
                volume_id: str = snap.get("VolumeId", "")
                size_gib: int = snap.get("VolumeSize", 0)
                age_days = max(0, (now - start_time).days)

                # Check if source volume still exists. "Not found" means it is
                # gone; any other error propagates (no false orphan).
                volume_exists = False
                if volume_id:
                    try:
                        resp = aws_call(ec2.describe_volumes, VolumeIds=[volume_id])
                        volume_exists = len(resp.get("Volumes", [])) > 0
                    except ClientError as exc:
                        code = exc.response.get("Error", {}).get("Code", "")
                        if code != "InvalidVolume.NotFound":
                            raise
                        volume_exists = False

                if volume_exists:
                    continue  # Source volume alive; not orphaned.

                # Check if referenced by any AMI (using pre-built set)
                if snap_id in ami_snap_ids:
                    continue  # Still referenced by an AMI.

                monthly = self.monthly_cost(size_gib, region)

                display_id = resolve_display_id(snap_id, "snap", redact)
                source_display = (
                    resolve_display_id(volume_id, "vol", redact)
                    if volume_id
                    else "unknown"
                )

                evidence = self.build_evidence(
                    region, age_days, size_gib, source_display,
                    dlm=is_dlm, archived=is_archived,
                )

                findings.append(
                    Finding(
                        detector_id=self.DETECTOR_ID,
                        resource_type=self.RESOURCE_TYPE,
                        display_id=display_id,
                        region=region,
                        size_label=f"{size_gib} GiB",
                        age_days=age_days,
                        evidence=evidence,
                        monthly_cost_usd=monthly,
                        cost_is_estimate=True,
                        exorcism_plan=with_redaction_notice(
                            self.exorcism(
                                display_id, region, cost=monthly,
                                dlm=is_dlm, archived=is_archived,
                            ),
                            redact,
                        ),
                    )
                )

        return findings

    # -- evidence ------------------------------------------------------------

    @staticmethod
    def build_evidence(
        region: str,
        age_days: int,
        size_gib: int,
        source_display: str,
        dlm: bool = False,
        archived: bool = False,
    ) -> list[str]:
        """Evidence lines for an orphan snapshot (also used by the demo)."""
        _, used_fallback = _get_snapshot_rate(region)
        evidence = [
            f"Snapshot age: {age_days} days",
            f"Size: {size_gib} GiB",
            f"Source volume: {source_display} not found (this snapshot may be a "
            "copy; copies have an arbitrary volume ID)",
            "Not referenced by any AMI",
            SNAPSHOT_COST_NOTE,
        ]
        if dlm:
            evidence.append(DLM_EVIDENCE)
        if archived:
            evidence.append(ARCHIVE_EVIDENCE)
        if used_fallback:
            evidence.append(
                f"Note: price used us-east-1 fallback rate "
                f"(region '{region}' not in price table)"
            )
        return evidence

    # -- monthly_cost --------------------------------------------------------

    @staticmethod
    def monthly_cost(size_gib: float, region: str) -> float:
        """Return estimated monthly snapshot storage cost.

        Formula: snapshot_rate[region] * size_gib
        """
        if size_gib <= 0:
            return 0.0
        rate, _ = _get_snapshot_rate(region)
        return round(rate * size_gib, 2)

    # -- exorcism ------------------------------------------------------------

    @staticmethod
    def exorcism(
        display_id: str,
        region: str,
        *,
        cost: float = 0.0,
        dlm: bool = False,
        archived: bool = False,
        **kwargs: Any,
    ) -> str:
        extra = ""
        if dlm:
            extra += (
                "# Tagged by Data Lifecycle Manager (aws:dlm:); DLM no longer manages a\n"
                "# snapshot once its source volume is gone.\n"
            )
        if archived:
            extra += (
                "# Storage tier: archive. The estimate uses the standard snapshot rate;\n"
                "# archived snapshots have a 90-day minimum archive period and an early\n"
                "# deletion is charged pro rata.\n"
            )
        return f"""\
# REVIEW BEFORE RUNNING
set -euo pipefail
# Zombie: Orphaned EBS Snapshot (Tombstone)
# Estimated monthly savings: ${cost:.2f}
# Note: the snapshot IS the backup - no prior snapshot step is needed.
# The source volume ID was not found, but a copy of a snapshot (for example a
# cross-region or cross-account disaster-recovery copy) has an arbitrary volume
# ID. Check that this snapshot is not a copy you keep on purpose.
# Verify there are no AMI dependencies before deleting.
{extra}
# Delete the orphaned snapshot
aws ec2 delete-snapshot \\
  --snapshot-id {display_id} \\
  --region {region} \\
  --no-cli-pager
"""
