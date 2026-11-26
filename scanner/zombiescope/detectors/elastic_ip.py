"""
Detector: Unassociated Elastic IP Addresses (elastic_ip)

Finds EIPs that are allocated but not associated with any resource.
EIPs tagged `zombiescope:ignore=true` are skipped.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import boto3

from zombiescope.detectors.base import (
    NO_COMMAND_EVIDENCE,
    BaseDetector,
    Finding,
    warn_if_service_managed_unknown,
)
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
        service_unknown = warn_if_service_managed_unknown(ec2)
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
            # Addresses brought with BYOIP are not charged
            # (https://aws.amazon.com/vpc/pricing/). Still reported: idle.
            pool = self._safe(addr.get("PublicIpv4Pool"))
            kind = self.pool_kind(pool)
            if kind != "amazon":
                monthly = 0.0
            pool_display = (
                resolve_display_id(pool, "pool", redact) if pool else None
            )
            service = self._safe(addr.get("ServiceManaged"))
            allocation_display = resolve_display_id(alloc_id, "eipalloc", redact)
            if service or service_unknown:
                # The plan has no release command, so the cost is not counted.
                monthly = 0.0
            # With redaction on, the public IP is left out of the evidence
            # (even hashed, an IPv4 address can be brute-forced).
            evidence = self.build_evidence(
                region,
                allocation_display,
                None if redact else public_ip,
                domain,
                pool=pool_display,
                pool_kind=kind,
                service_managed=service or None,
                cost_counted=monthly > 0,
            )
            if service_unknown:
                import botocore

                evidence.append(
                    f"Service-managed or not is not known (botocore "
                    f"{botocore.__version__} has no ServiceManaged field)."
                )
            if service or service_unknown:
                evidence.append(NO_COMMAND_EVIDENCE)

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
                        self.exorcism(
                            display_id,
                            region,
                            cost=monthly,
                            service_managed=service or None,
                            service_unknown=service_unknown,
                        ),
                        redact,
                    ),
                )
            )

        return findings

    @staticmethod
    def _safe(value: Any) -> str:
        """An API string reduced to safe characters (it goes into plan comments)."""
        return re.sub(r"[^A-Za-z0-9_.:-]", "", str(value or ""))

    @staticmethod
    def pool_kind(pool: str) -> str:
        """Classify PublicIpv4Pool: amazon (or missing), byoip, ipam or other."""
        if not pool or pool == "amazon":
            return "amazon"
        if pool.startswith("ipv4pool-ec2-"):
            return "byoip"
        if pool.startswith("ipam-pool-"):
            return "ipam"
        return "other"

    # -- evidence ------------------------------------------------------------

    @staticmethod
    def build_evidence(
        region: str,
        allocation_display: str,
        public_ip_display: str | None,
        domain: str,
        pool: str | None = None,
        service_managed: str | None = None,
        pool_kind: str | None = None,
        cost_counted: bool = True,
    ) -> list[str]:
        """Evidence lines for an idle Elastic IP (also used by the demo).

        Pass ``public_ip_display=None`` to leave the public IP out (redacted reports).
        ``cost_counted=False`` leaves out the idle charge line (the cost is 0).
        ``pool`` is the address pool ID as shown (hashed when redacted). It is
        None for the Amazon pool. The kind (byoip, ipam, other) is worked out
        from ``pool`` unless ``pool_kind`` is given (needed when ``pool`` is a
        hash).
        """
        rate, used_fallback = _get_hourly_rate(region)
        evidence = [
            "Elastic IP not associated with any resource",
            f"Allocation ID: {allocation_display}",
        ]
        if public_ip_display is not None:
            evidence.append(f"Public IP: {public_ip_display}")
        evidence.append(f"Domain: {domain}")
        kind = pool_kind or (ElasticIpDetector.pool_kind(pool) if pool else "amazon")
        if pool and kind == "byoip":
            evidence.append(
                f"Address pool: {pool} (a public IPv4 pool you own, not the Amazon "
                "pool; AWS does not charge for BYOIP addresses)"
            )
        elif pool and kind == "ipam":
            evidence.append(
                f"Address pool: {pool} (IPAM pool; it may be an Amazon-provided "
                "contiguous IPv4 block at $0.008 per hour or BYOIP at no charge; "
                "the scan cannot tell which, so the cost is not counted)"
            )
        elif pool and kind == "other":
            evidence.append(
                f"Address pool: {pool} (not the Amazon pool; the scan does not "
                "know its price, so the cost is not counted)"
            )
        else:
            if cost_counted and not service_managed:
                evidence.append(f"Idle charge: ${rate:.4f}/hour")
        if service_managed:
            evidence.append(
                f"Managed by service: {service_managed} "
                "(DescribeAddresses ServiceManaged)"
            )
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
        service_managed: str | None = None,
        service_unknown: bool = False,
        **kwargs: Any,
    ) -> str:
        managed = (
            f"# Managed by service: {service_managed} (DescribeAddresses ServiceManaged).\n"
            "# No release command is given for a service-managed address; manage it in that service.\n"
        )
        if service_unknown and not service_managed:
            return f"""\
# REVIEW BEFORE RUNNING
set -euo pipefail
# Zombie: Unassociated Elastic IP (Tombstone)
# Estimated monthly savings: ${cost:.2f}
# No data-loss risk: Elastic IPs hold no data.
# No release command is given: this botocore has no Address ServiceManaged field,
# so an address managed by an AWS service cannot be told apart. Upgrade
# boto3/botocore and scan again, or check the address in the console.
# WARNING: a released address goes back to the pool. AWS says you might be able
# to recover it, but not if it was allocated to another account or recovery
# would exceed your Elastic IP quota. Check that nothing allowlists or points
# DNS at it.

# aws ec2 release-address \\
#   --allocation-id {display_id} \\
#   --region {region} \\
#   --no-cli-pager
"""
        if service_managed:
            return f"""\
# REVIEW BEFORE RUNNING
set -euo pipefail
# Zombie: Unassociated Elastic IP (Tombstone)
# Estimated monthly savings: ${cost:.2f}
# No data-loss risk: Elastic IPs hold no data.
{managed}"""
        return f"""\
# REVIEW BEFORE RUNNING
set -euo pipefail
# Zombie: Unassociated Elastic IP (Tombstone)
# Estimated monthly savings: ${cost:.2f}
# No data-loss risk: Elastic IPs hold no data.
# WARNING: a released address goes back to the pool. AWS says you might be able
# to recover it, but not if it was allocated to another account or recovery
# would exceed your Elastic IP quota. Check that nothing allowlists or points
# DNS at it.

# Release the unassociated Elastic IP
aws ec2 release-address \\
  --allocation-id {display_id} \\
  --region {region} \\
  --no-cli-pager
"""
