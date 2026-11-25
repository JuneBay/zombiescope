"""
Detector: Unassociated Elastic IP Addresses (elastic_ip)

Finds EIPs that are allocated but not associated with any resource.
EIPs tagged `zombiescope:ignore=true` are skipped.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import boto3

from zombiescope.detectors.base import BaseDetector, Finding
from zombiescope.redact import resolve_display_id, with_redaction_notice
from zombiescope.resources import load_price_table
from zombiescope.retry import aws_call

# ---------------------------------------------------------------------------
# Price table
# ---------------------------------------------------------------------------

_PRICE_DATA: dict[str, Any] = load_price_table("eip")
_REGIONS: dict[str, dict[str, float]] = _PRICE_DATA["regions"]
_FALLBACK_REGION: str = _PRICE_DATA["fallback_region"]

# 730 hours per month (approximate)
_HOURS_PER_MONTH = 730


def _get_hourly_rate(region: str) -> tuple[float, bool]:
    """Return (hourly_rate, used_fallback)."""
    region_data = _REGIONS.get(region)
    fallback = False
    if region_data is None:
        region_data = _REGIONS[_FALLBACK_REGION]
        fallback = True
    return region_data["idle_per_hour"], fallback


class ElasticIpDetector(BaseDetector):
    """Detects EIP addresses not associated with any resource."""

    DETECTOR_ID = "elastic_ip"
    RESOURCE_TYPE = "AWS::EC2::EIP"

    # -- detect --------------------------------------------------------------

    def detect(
        self, session: boto3.Session, region: str, redact: bool = True
    ) -> list[Finding]:
        ec2 = session.client("ec2", region_name=region)
        findings: list[Finding] = []

        resp = aws_call(ec2.describe_addresses)
        for addr in resp.get("Addresses", []):
            # Only unassociated EIPs
            if "AssociationId" in addr:
                continue

            # Skip ignored
            tags = {t["Key"]: t["Value"] for t in addr.get("Tags", [])}
            if tags.get("zombiescope:ignore", "").lower() == "true":
                continue

            alloc_id: str = addr.get("AllocationId", addr.get("PublicIp", "unknown"))
            public_ip: str = addr.get("PublicIp", "unknown")
            domain: str = addr.get("Domain", "vpc")

            monthly = self.monthly_cost(region)
            allocation_display = resolve_display_id(alloc_id, "eipalloc", redact)
            # With redaction on, the public IP is left out of the evidence
            # (even hashed, an IPv4 address can be brute-forced).
            evidence = self.build_evidence(
                region,
                allocation_display,
                None if redact else public_ip,
                domain,
            )

            display_id = allocation_display

            findings.append(
                Finding(
                    detector_id=self.DETECTOR_ID,
                    resource_type=self.RESOURCE_TYPE,
                    display_id=display_id,
                    region=region,
                    size_label="N/A",
                    age_days=0,  # DescribeAddresses gives no age; the coroner states none.
                    evidence=evidence,
                    monthly_cost_usd=monthly,
                    cost_is_estimate=True,
                    exorcism_plan=with_redaction_notice(
                        self.exorcism(display_id, region, cost=monthly), redact
                    ),
                )
            )

        return findings

    # -- evidence ------------------------------------------------------------

    @staticmethod
    def build_evidence(
        region: str,
        allocation_display: str,
        public_ip_display: str | None,
        domain: str,
    ) -> list[str]:
        """Evidence lines for an idle Elastic IP (also used by the demo).

        Pass ``public_ip_display=None`` to leave the public IP out (redacted reports).
        """
        rate, used_fallback = _get_hourly_rate(region)
        evidence = [
            "Elastic IP not associated with any resource",
            f"Allocation ID: {allocation_display}",
        ]
        if public_ip_display is not None:
            evidence.append(f"Public IP: {public_ip_display}")
        evidence += [
            f"Domain: {domain}",
            f"Idle charge: ${rate:.4f}/hour",
        ]
        if used_fallback:
            evidence.append(
                f"Note: price used us-east-1 fallback rate "
                f"(region '{region}' not in price table)"
            )
        return evidence

    # -- monthly_cost --------------------------------------------------------

    @staticmethod
    def monthly_cost(region: str) -> float:
        """Return estimated monthly cost for one idle EIP.

        Formula: idle_rate_per_hour * 730 hours/month
        """
        rate, _ = _get_hourly_rate(region)
        return round(rate * _HOURS_PER_MONTH, 2)

    # -- exorcism ------------------------------------------------------------

    @staticmethod
    def exorcism(
        display_id: str,
        region: str,
        *,
        cost: float = 0.0,
        **kwargs: Any,
    ) -> str:
        return f"""\
# REVIEW BEFORE RUNNING
set -euo pipefail
# Zombie: Unassociated Elastic IP (Tombstone)
# Estimated monthly savings: ${cost:.2f}
# No data-loss risk: Elastic IPs hold no data.
# WARNING: releasing the address is permanent.
# The same public IP may not be available again. Check that nothing allowlists
# or points DNS at it.

# Release the unassociated Elastic IP
aws ec2 release-address \\
  --allocation-id {display_id} \\
  --region {region} \\
  --no-cli-pager
"""
