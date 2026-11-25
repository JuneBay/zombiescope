"""
Detector: Stopped EC2 Instances with EBS Storage (stopped_instance)

Finds EC2 instances in `stopped` state that still have EBS volumes attached.
The cost reflects the EBS storage charges (instances in stopped state do not
incur compute charges, but the attached EBS volumes do).

Instances tagged `zombiescope:ignore=true` are skipped.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import boto3

from zombiescope.detectors.ebs_unattached import type_rate_missing_note
from zombiescope.detectors.base import BaseDetector, Finding
from zombiescope.redact import resolve_display_id, with_redaction_notice
from zombiescope.resources import load_price_table
from zombiescope.retry import aws_call, paginate_all

# ---------------------------------------------------------------------------
# Price table (reuse ebs.json)
# ---------------------------------------------------------------------------

_PRICE_DATA: dict[str, Any] = load_price_table("ebs")
_REGIONS: dict[str, dict[str, float]] = _PRICE_DATA["regions"]
_FALLBACK_REGION: str = _PRICE_DATA["fallback_region"]
_DEFAULT_VOLUME_TYPE = "gp3"


def _get_rate(region: str, volume_type: str) -> tuple[float, bool]:
    region_rates = _REGIONS.get(region)
    fallback = False
    if region_rates is None:
        region_rates = _REGIONS[_FALLBACK_REGION]
        fallback = True
    rate = region_rates.get(volume_type, region_rates.get(_DEFAULT_VOLUME_TYPE, 0.08))
    return rate, fallback


# Regex to extract date from StateTransitionReason like
# "User initiated (2024-05-01 10:00:00 GMT)"
_STATE_TRANSITION_RE = re.compile(
    r"\((\d{4}-\d{2}-\d{2})\s+\d{2}:\d{2}:\d{2}"
)


class StoppedInstanceDetector(BaseDetector):
    """Detects stopped EC2 instances still holding EBS volumes."""

    DETECTOR_ID = "stopped_instance"
    RESOURCE_TYPE = "AWS::EC2::Instance"

    # -- detect --------------------------------------------------------------

    def detect(
        self, session: boto3.Session, region: str, redact: bool = True
    ) -> list[Finding]:
        ec2 = session.client("ec2", region_name=region)
        findings: list[Finding] = []

        paginator = ec2.get_paginator("describe_instances")
        pages = paginate_all(
            paginator,
            Filters=[{"Name": "instance-state-name", "Values": ["stopped"]}],
        )

        now = datetime.now(timezone.utc)

        for page in pages:
            for reservation in page["Reservations"]:
                for inst in reservation["Instances"]:
                    # Skip ignored instances
                    tags = {t["Key"]: t["Value"] for t in inst.get("Tags", [])}
                    if tags.get("zombiescope:ignore", "").lower() == "true":
                        continue

                    raw_id: str = inst["InstanceId"]
                    bdms = inst.get("BlockDeviceMappings", [])
                    if not bdms:
                        continue  # No EBS volumes attached; no storage cost.

                    # Collect volume sizes and types
                    volume_ids = [
                        b["Ebs"]["VolumeId"]
                        for b in bdms
                        if b.get("Ebs")
                    ]
                    # Volumes with DeleteOnTermination=false survive
                    # terminate-instances; the plan must delete them itself.
                    # A missing flag is treated as true (AWS default for root).
                    kept_volume_ids = [
                        b["Ebs"]["VolumeId"]
                        for b in bdms
                        if b.get("Ebs")
                        and b["Ebs"].get("DeleteOnTermination", True) is False
                    ]
                    # We need sizes, so look up volumes
                    vol_sizes: list[float] = []
                    vol_types: list[str] = []
                    used_fallback = False
                    type_notes: list[str] = []

                    if volume_ids:
                        vols_resp = aws_call(ec2.describe_volumes, VolumeIds=volume_ids)
                        for v in vols_resp.get("Volumes", []):
                            vt = v.get("VolumeType", "gp3")
                            sz = float(v.get("Size", 0))
                            vol_sizes.append(sz)
                            vol_types.append(vt)
                            _, fb = _get_rate(region, vt)
                            if fb:
                                used_fallback = True
                            note = type_rate_missing_note(region, vt)
                            if note and note not in type_notes:
                                type_notes.append(note)

                    total_gib = sum(vol_sizes)
                    monthly = self.monthly_cost(vol_sizes, vol_types, region)

                    # Determine age from stop time; fall back to launch time
                    # only when the stop date is unknown.
                    age_days = 0
                    stop_known = False
                    state_reason = inst.get("StateTransitionReason", "")
                    if state_reason:
                        m = _STATE_TRANSITION_RE.search(state_reason)
                        if m:
                            try:
                                stop_date = datetime.strptime(
                                    m.group(1), "%Y-%m-%d"
                                ).replace(tzinfo=timezone.utc)
                                age_days = max(0, (now - stop_date).days)
                                stop_known = True
                            except ValueError:
                                pass
                    if not stop_known and inst.get("LaunchTime"):
                        launch = inst["LaunchTime"]
                        if launch.tzinfo is None:
                            launch = launch.replace(tzinfo=timezone.utc)
                        age_days = max(0, (now - launch).days)

                    display_id = resolve_display_id(raw_id, "i", redact)

                    age_basis = "since stopped" if stop_known else "since launch"
                    evidence = [
                        f"Instance state: stopped",
                        f"Attached EBS volumes: {len(vol_sizes)}",
                        f"Total attached storage: {total_gib:.0f} GiB",
                        f"Age: {age_days} days {age_basis}",
                    ]
                    if kept_volume_ids:
                        evidence.append(
                            f"Volumes kept by AWS after termination "
                            f"(DeleteOnTermination=false): {len(kept_volume_ids)}"
                        )
                    evidence.extend(type_notes)
                    if used_fallback:
                        evidence.append(
                            f"Note: price used us-east-1 fallback rate "
                            f"(region '{region}' not in price table)"
                        )

                    # Build per-volume snapshot commands
                    snap_cmds = "\n".join(
                        f"aws ec2 create-snapshot \\\n"
                        f"  --volume-id {resolve_display_id(vid, 'vol', redact)} \\\n"
                        f"  --description \"ZombieScope pre-delete backup\" \\\n"
                        f"  --region {region}"
                        for vid in volume_ids
                    )

                    findings.append(
                        Finding(
                            detector_id=self.DETECTOR_ID,
                            resource_type=self.RESOURCE_TYPE,
                            display_id=display_id,
                            region=region,
                            size_label=f"{total_gib:.0f} GiB",
                            age_days=age_days,
                            evidence=evidence,
                            monthly_cost_usd=monthly,
                            cost_is_estimate=True,
                            exorcism_plan=with_redaction_notice(
                                self.exorcism(
                                    display_id,
                                    region,
                                    cost=monthly,
                                    volume_ids=volume_ids,
                                    keep_volume_ids=kept_volume_ids,
                                    redact=redact,
                                ),
                                redact,
                            ),
                        )
                    )

        return findings

    # -- monthly_cost --------------------------------------------------------

    @staticmethod
    def monthly_cost(
        sizes_gib: list[float],
        volume_types: list[str],
        region: str,
    ) -> float:
        """Return total monthly EBS storage cost for all attached volumes.

        Formula: sum of (price_per_gib[region][type] * size_gib) per volume.
        Falls back to us-east-1 if region not in price table.
        """
        if not sizes_gib:
            return 0.0
        total = 0.0
        for sz, vt in zip(sizes_gib, volume_types):
            if sz <= 0:
                continue
            rate, _ = _get_rate(region, vt)
            total += rate * sz
        return round(total, 2)

    # -- exorcism ------------------------------------------------------------

    @staticmethod
    def exorcism(
        display_id: str,
        region: str,
        *,
        cost: float = 0.0,
        volume_ids: list[str] | None = None,
        keep_volume_ids: list[str] | None = None,
        redact: bool = True,
        **kwargs: Any,
    ) -> str:
        """Build the cleanup script.

        *keep_volume_ids* are the volumes with DeleteOnTermination=false: AWS
        keeps them when the instance is terminated, so the script waits for
        termination and deletes each of them (every volume in *volume_ids*
        has been snapshotted and the snapshot waited on before that).
        """
        volume_ids = volume_ids or []
        keep_volume_ids = keep_volume_ids or []
        snap_steps = ""
        step = 0
        for i, vid in enumerate(volume_ids, 1):
            var = f"SNAPSHOT_ID_{i}"
            step += 1
            snap_steps += (
                f"\n# Step {step} – snapshot volume before terminating\n"
                f"{var}=$(aws ec2 create-snapshot \\\n"
                f"  --volume-id {resolve_display_id(vid, 'vol', redact)} \\\n"
                f"  --description \"ZombieScope pre-delete backup\" \\\n"
                f"  --region {region} \\\n"
                f"  --query SnapshotId --output text)\n"
            )
            step += 1
            snap_steps += (
                f"\n# Step {step} – wait until the snapshot is complete\n"
                f"aws ec2 wait snapshot-completed \\\n"
                f"  --snapshot-ids \"${var}\" \\\n"
                f"  --region {region}\n"
            )

        terminate_step = step + 1
        after_steps = ""
        if keep_volume_ids:
            step = terminate_step + 1
            after_steps += (
                f"\n# Step {step} – wait until the instance is terminated\n"
                f"aws ec2 wait instance-terminated \\\n"
                f"  --instance-ids {display_id} \\\n"
                f"  --region {region}\n"
            )
            for vid in keep_volume_ids:
                step += 1
                after_steps += (
                    f"\n# Step {step} – delete a volume with DeleteOnTermination=false "
                    f"(AWS keeps it; its snapshot is complete above)\n"
                    f"aws ec2 delete-volume \\\n"
                    f"  --volume-id {resolve_display_id(vid, 'vol', redact)} \\\n"
                    f"  --region {region}\n"
                )
        return (
            f"# REVIEW BEFORE RUNNING\n"
            f"set -euo pipefail\n"
            f"# Zombie: Stopped EC2 Instance with EBS Storage (Tombstone)\n"
            f"# Estimated monthly savings: ${cost:.2f}\n"
            f"{snap_steps}\n"
            f"# Step {terminate_step} – terminate the instance (all snapshots are complete)\n"
            f"aws ec2 terminate-instances \\\n"
            f"  --instance-ids {display_id} \\\n"
            f"  --region {region}\n"
            f"{after_steps}"
        )
