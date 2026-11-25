"""
Detector: Unattached EBS Volumes (ebs_unattached)

Finds EBS volumes in `available` state (not attached to any instance).
Volumes tagged `zombiescope:ignore=true` are skipped.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import boto3

from zombiescope.detectors.base import BaseDetector, Finding
from zombiescope.redact import resolve_display_id, with_redaction_notice
from zombiescope.resources import load_price_table
from zombiescope.retry import paginate_all

# ---------------------------------------------------------------------------
# Price table
# ---------------------------------------------------------------------------

_PRICE_DATA: dict[str, Any] = load_price_table("ebs")
_REGIONS: dict[str, dict[str, float]] = _PRICE_DATA["regions"]
_FALLBACK_REGION: str = _PRICE_DATA["fallback_region"]

# Default volume type rate when volume_type is not in the price table.
_DEFAULT_VOLUME_TYPE = "gp3"


def _get_rate(region: str, volume_type: str) -> tuple[float, bool]:
    """Return (rate, used_fallback) for the given region and volume type."""
    region_rates = _REGIONS.get(region)
    fallback = False
    if region_rates is None:
        region_rates = _REGIONS[_FALLBACK_REGION]
        fallback = True
    rate = region_rates.get(volume_type, region_rates.get(_DEFAULT_VOLUME_TYPE, 0.08))
    return rate, fallback


def type_rate_missing_note(region: str, volume_type: str) -> str | None:
    """Return an evidence line when *volume_type* has no rate in the price table
    for *region* (the gp3 rate is then used), else None."""
    region_rates = _REGIONS.get(region) or _REGIONS[_FALLBACK_REGION]
    if volume_type in region_rates:
        return None
    return f"Note: rate for {volume_type} not in table; gp3 rate used"


PROVISIONED_PERF_NOTE = "Note: provisioned IOPS/throughput charges are not included"


def provisioned_perf_note(
    volume_type: str, iops: int | None, throughput: int | None
) -> str | None:
    """Return an evidence line when the estimate leaves out performance charges.

    The estimate prices storage only. io1/io2 always carry provisioned IOPS,
    and gp3 is billed extra above 3000 IOPS or 125 MiB/s.
    """
    if volume_type in ("io1", "io2"):
        return PROVISIONED_PERF_NOTE
    if volume_type == "gp3" and (
        (iops is not None and iops > 3000)
        or (throughput is not None and throughput > 125)
    ):
        return PROVISIONED_PERF_NOTE
    return None


class EbsUnattachedDetector(BaseDetector):
    """Detects EBS volumes in `available` (unattached) state."""

    DETECTOR_ID = "ebs_unattached"
    RESOURCE_TYPE = "AWS::EC2::Volume"

    # -- detect --------------------------------------------------------------

    def detect(
        self, session: boto3.Session, region: str, redact: bool = True
    ) -> list[Finding]:
        ec2 = session.client("ec2", region_name=region)
        findings: list[Finding] = []

        paginator = ec2.get_paginator("describe_volumes")
        pages = paginate_all(
            paginator, Filters=[{"Name": "status", "Values": ["available"]}]
        )

        now = datetime.now(timezone.utc)
        for page in pages:
            for vol in page["Volumes"]:
                # Skip ignored volumes
                tags = {t["Key"]: t["Value"] for t in vol.get("Tags", [])}
                if tags.get("zombiescope:ignore", "").lower() == "true":
                    continue

                raw_id: str = vol["VolumeId"]
                vol_type: str = vol.get("VolumeType", "gp2")
                size_gib: int = vol.get("Size", 0)
                create_time: datetime = vol["CreateTime"]
                if create_time.tzinfo is None:
                    create_time = create_time.replace(tzinfo=timezone.utc)

                age_days = max(0, (now - create_time).days)
                monthly = self.monthly_cost(size_gib, vol_type, region)

                evidence = self.build_evidence(
                    region,
                    vol_type,
                    size_gib,
                    age_days,
                    iops=vol.get("Iops"),
                    throughput=vol.get("Throughput"),
                )

                display_id = resolve_display_id(raw_id, "vol", redact)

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
                                display_id, region, cost=monthly, volume_type=vol_type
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
        vol_type: str,
        size_gib: int,
        age_days: int,
        *,
        iops: int | None = None,
        throughput: int | None = None,
    ) -> list[str]:
        """Evidence lines for an unattached volume (also used by the demo)."""
        evidence = [
            "Volume state: available (not attached to any instance)",
            f"Volume type: {vol_type}",
            f"Size: {size_gib} GiB",
            f"Age: {age_days} days since creation",
        ]
        if region not in _REGIONS:
            evidence.append(
                f"Note: price used us-east-1 fallback rate "
                f"(region '{region}' not in price table)"
            )
        type_note = type_rate_missing_note(region, vol_type)
        if type_note:
            evidence.append(type_note)
        perf_note = provisioned_perf_note(vol_type, iops, throughput)
        if perf_note:
            evidence.append(perf_note)
        return evidence

    # -- monthly_cost --------------------------------------------------------

    @staticmethod
    def monthly_cost(size_gib: float, volume_type: str, region: str) -> float:
        """Return estimated monthly cost in USD.

        Formula: price_per_gib_month[region][volume_type] * size_gib
        Falls back to us-east-1 if region is not in the price table.
        """
        if size_gib <= 0:
            return 0.0
        rate, _ = _get_rate(region, volume_type)
        return round(rate * size_gib, 2)

    # -- exorcism ------------------------------------------------------------

    @staticmethod
    def exorcism(
        display_id: str,
        region: str,
        *,
        cost: float = 0.0,
        volume_type: str = "gp3",
        **kwargs: Any,
    ) -> str:
        return f"""\
# REVIEW BEFORE RUNNING
set -euo pipefail
# Zombie: Unattached EBS Volume (Tombstone)
# Estimated monthly savings: ${cost:.2f}

# Step 1 - create a final snapshot before deleting (data safety)
SNAPSHOT_ID=$(aws ec2 create-snapshot \\
  --volume-id {display_id} \\
  --description "ZombieScope pre-delete backup" \\
  --region {region} \\
  --no-cli-pager \\
  --query SnapshotId --output text)

# Step 2 - wait until the snapshot is complete
aws ec2 wait snapshot-completed \\
  --snapshot-ids "$SNAPSHOT_ID" \\
  --region {region} \\
  --no-cli-pager

# Step 3 - delete the volume
aws ec2 delete-volume \\
  --volume-id {display_id} \\
  --region {region} \\
  --no-cli-pager
"""
