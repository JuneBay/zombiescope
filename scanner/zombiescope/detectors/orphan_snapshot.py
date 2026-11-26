"""
Detector: Orphaned EBS Snapshots (orphan_snapshot)

Finds snapshots that are:
  - owned by this account (owner-id=self)
  - older than 90 days
  - whose source volume is not found (copies have an arbitrary volume ID, so
    this does not prove the volume is gone)
  - not referenced by an AMI (disabled AMIs included), a launch template
    version or a launch configuration
  - not locked (EBS snapshot lock: compliance, governance or cooling-off)

Snapshots tagged `zombiescope:ignore=true` or `zombiescope:backup`, snapshots
with a tag key starting with `aws:backup:` (managed by AWS Backup), and
snapshots whose description starts with "ZombieScope pre-delete backup"
(made by the cleanup plans), are skipped.
"""

from __future__ import annotations

import json
import re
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

# Tag key prefix set by AWS Backup (skipped). aws:dlm: snapshots follow the
# rule in _dlm_decision (EBS user guide, snapshot-ami-policy and dlm-elements).
_MANAGED_TAG_PREFIXES = ("aws:backup:",)
_DLM_TAG_PREFIX = "aws:dlm:"
_DLM_EXPIRATION_TAG = "aws:dlm:expirationTime"

_DLM_ARCHIVED_TAG = "aws:dlm:archived"

# Snapshot lock states in which AWS does not let the snapshot be deleted. The
# state "expired" is not in this set: the snapshot is then not locked.
_ACTIVE_LOCK_STATES = frozenset({"compliance", "governance", "compliance-cooloff"})

DLM_COUNT_EVIDENCE = (
    "Tagged by Data Lifecycle Manager with no aws:dlm:expirationTime tag; AWS "
    "documents that tag for age-based schedules, so this is taken to be a "
    "count-based schedule snapshot, which DLM no longer manages once the "
    "source volume is deleted; it may also be a DLM copy whose copy rule "
    "still keeps it; check the policy before deleting"
)

DLM_ARCHIVED_EVIDENCE = (
    "Archived by a Data Lifecycle Manager schedule (aws:dlm:archived); the "
    "policy's archive retention rule may still delete it, and the scan does "
    "not read DLM policies; check the policy before deleting"
)

# The AWS page does not give the tag's date format. Only ISO 8601 date-times
# with a Z or an offset, with or without fractional seconds, are parsed.
_ISO_DATETIME = re.compile(
    r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(\.\d+)?(Z|[+-]\d{2}:\d{2})$"
)


def dlm_age_evidence(value: str) -> str:
    """Evidence for an age-based DLM snapshot whose expiration time has passed."""
    return (
        f"Tagged by Data Lifecycle Manager; aws:dlm:expirationTime {value} has "
        "passed and DLM has not deleted it. AWS lists several causes, among them: the last "
        "snapshot of a deleted volume, a policy in the error state, or an "
        "archive-enabled schedule (the tag is then the archive time). The scan "
        "does not read DLM policies; check the policy before deleting"
    )


def _parse_expiration(value: str) -> datetime | None:
    """Parse an aws:dlm:expirationTime value; None if it is not ISO 8601."""
    match = _ISO_DATETIME.fullmatch(value.strip())
    if match is None:
        return None
    base, fraction, zone = match.groups()
    text = base + (fraction or "")[:7]  # keep at most 6 fractional digits
    text += "+00:00" if zone == "Z" else zone
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _dlm_decision(tags: dict[str, str], now: datetime) -> tuple[bool, str | None]:
    """For a snapshot with an aws:dlm: tag: (report, evidence sentence).

    Order: aws:dlm:archived -> report (archived line only). No expirationTime
    tag -> report. Expired -> report. In the future or unparseable -> do not
    report.
    """
    if _DLM_ARCHIVED_TAG in tags:
        return True, DLM_ARCHIVED_EVIDENCE
    if _DLM_EXPIRATION_TAG not in tags:
        return True, DLM_COUNT_EVIDENCE
    value = tags[_DLM_EXPIRATION_TAG].strip()
    expires = _parse_expiration(value)
    if expires is None or expires > now:
        return False, None
    return True, dlm_age_evidence(value)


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


def _include_managed(client: Any, operation: str) -> dict[str, Any]:
    """{"IncludeManagedResources": True} if the client's model has it, else {}."""
    members = client.meta.service_model.operation_model(operation).input_shape.members
    return {"IncludeManagedResources": True} if "IncludeManagedResources" in members else {}


def _now_utc() -> datetime:
    """Return current UTC time. Extracted so tests can monkeypatch it."""
    return datetime.now(timezone.utc)


class OrphanSnapshotDetector(BaseDetector):
    """Detects orphaned EBS snapshots (source volume not found, no AMI, launch template or launch configuration reference, age > 90d)."""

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
        lt_lc_ids: set[str] | None = None
        locked_ids: set[str] | None = None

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
                # not orphans. aws:dlm: snapshots are not skipped here: they
                # follow the aws:dlm:expirationTime rule (_dlm_decision) below.
                if any(k.startswith(_MANAGED_TAG_PREFIXES) for k in tags):
                    continue
                is_dlm = any(k.startswith(_DLM_TAG_PREFIX) for k in tags)
                # Pre-provisioned snapshots made by EC2 Fast Launch (Windows
                # guide, "Manage costs for EC2 Fast Launch underlying
                # resources"): made by EC2 Fast Launch (tag CreatedBy = EC2
                # Fast Launch). The page says only that EC2 adds the tag to the
                # resources it creates; it does not say whether you may delete
                # them, so they are not reported.
                if tags.get("CreatedBy") == "EC2 Fast Launch":
                    continue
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

                # aws:dlm: tag: see _dlm_decision for the cases.
                dlm_evidence: str | None = None
                if is_dlm:
                    report_dlm, dlm_evidence = _dlm_decision(tags, now)
                    if not report_dlm:
                        continue

                # Launch templates (every version) and launch configurations
                # can also reference a snapshot. Read once, only now that a
                # snapshot would be reported; errors propagate.
                if lt_lc_ids is None:
                    lt_lc_ids = self._launch_snapshot_ids(session, ec2, region)
                if snap_id in lt_lc_ids:
                    continue

                # A locked snapshot cannot be deleted by any user while it is
                # locked (EBS user guide, "Amazon EBS snapshot lock"). Read once
                # per region, only now that a snapshot would be reported;
                # errors propagate (a failed lookup is not "not locked").
                if locked_ids is None:
                    locked_ids = self._locked_snapshot_ids(ec2)
                if snap_id in locked_ids:
                    continue
                monthly = self.monthly_cost(size_gib, region)

                display_id = resolve_display_id(snap_id, "snap", redact)
                source_display = (
                    resolve_display_id(volume_id, "vol", redact)
                    if volume_id
                    else "unknown"
                )

                evidence = self.build_evidence(
                    region, age_days, size_gib, source_display,
                    dlm=dlm_evidence, archived=is_archived,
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
                                dlm=dlm_evidence, archived=is_archived,
                            ),
                            redact,
                        ),
                    )
                )

        return findings

    # -- snapshot lock -------------------------------------------------------

    @staticmethod
    def _locked_snapshot_ids(ec2: Any) -> set[str]:
        """IDs of snapshots whose lock state is compliance, governance or
        compliance-cooloff (DescribeLockedSnapshots).

        EBS user guide, "Amazon EBS snapshot lock concepts", "Lock state": the
        state ``expired`` means the snapshot is not locked and can be deleted.
        EC2 API reference, DescribeLockedSnapshots: MaxResults 5-1000, NextToken
        is null when there are no more items. The page does not say whether
        unlocked snapshots are returned, so only the lock state decides. No
        SnapshotIds are sent (the page gives no maximum for them) and the
        NextToken is followed by hand (the operation has no paginator).
        Errors propagate.
        """
        locked: set[str] = set()
        token: str | None = None
        while True:
            kwargs: dict[str, Any] = {"MaxResults": 1000}
            if token:
                kwargs["NextToken"] = token
            resp = aws_call(ec2.describe_locked_snapshots, **kwargs)
            for info in resp.get("Snapshots", []):
                if info.get("LockState") in _ACTIVE_LOCK_STATES and info.get("SnapshotId"):
                    locked.add(info["SnapshotId"])
            token = resp.get("NextToken")
            if not token:
                return locked

    # -- launch template / launch configuration references -------------------

    @staticmethod
    def _launch_snapshot_ids(session: boto3.Session, ec2: Any, region: str) -> set[str]:
        """Snapshot IDs in every launch template version and launch configuration.

        An Auto Scaling group can pin any launch template version number, so
        every version is read (no Versions parameter). Errors propagate.
        """
        found: set[str] = set()

        def add(mappings: list[dict[str, Any]]) -> None:
            for bdm in mappings:
                snap = (bdm.get("Ebs") or {}).get("SnapshotId")
                if snap:
                    found.add(snap)

        template_ids: list[str] = []
        # Managed launch templates are hidden from list operations by default
        # (EC2 user guide, "Amazon EC2 managed instances"). Ask for them only
        # when the client's model has the parameter (botocore 1.34 does not).
        lt_extra = _include_managed(ec2, "DescribeLaunchTemplates")
        ltv_extra = _include_managed(ec2, "DescribeLaunchTemplateVersions")
        for page in paginate_all(
            ec2.get_paginator("describe_launch_templates"), **lt_extra
        ):
            template_ids.extend(
                t["LaunchTemplateId"] for t in page.get("LaunchTemplates", [])
            )
        for template_id in template_ids:
            for page in paginate_all(
                ec2.get_paginator("describe_launch_template_versions"),
                LaunchTemplateId=template_id,
                **ltv_extra,
            ):
                for version in page.get("LaunchTemplateVersions", []):
                    data = version.get("LaunchTemplateData") or {}
                    add(data.get("BlockDeviceMappings", []))

        autoscaling = session.client("autoscaling", region_name=region)
        for page in paginate_all(
            autoscaling.get_paginator("describe_launch_configurations")
        ):
            for config in page.get("LaunchConfigurations", []):
                add(config.get("BlockDeviceMappings", []))
        return found

    # -- evidence ------------------------------------------------------------

    @staticmethod
    def build_evidence(
        region: str,
        age_days: int,
        size_gib: int,
        source_display: str,
        dlm: str | None = None,
        archived: bool = False,
    ) -> list[str]:
        """Evidence lines for an orphan snapshot (also used by the demo)."""
        _, used_fallback = _get_snapshot_rate(region)
        evidence = [
            f"Snapshot age: {age_days} days",
            f"Size: {size_gib} GiB",
            f"Source volume: {source_display} not found (this snapshot may be a "
            "copy; copies have an arbitrary volume ID)",
            "Not referenced by any AMI, launch template or launch configuration",
            SNAPSHOT_COST_NOTE,
        ]
        if dlm:
            evidence.append(dlm)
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
        dlm: str | None = None,
        archived: bool = False,
        **kwargs: Any,
    ) -> str:
        extra = ""
        if dlm:
            extra += f"# {dlm}.\n"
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
# The scan checked AMIs, launch templates and launch configurations; check
# for any other use before deleting.
{extra}
# Delete the orphaned snapshot
aws ec2 delete-snapshot \\
  --snapshot-id {display_id} \\
  --region {region} \\
  --no-cli-pager
"""
