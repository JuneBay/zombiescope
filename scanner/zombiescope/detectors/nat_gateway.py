"""
Detector: NAT Gateways with Low Traffic (nat_gateway)

Finds NAT gateways in `available` state whose total outbound bytes over the
past 14 days is below 1 MiB (1 048 576 bytes) according to CloudWatch.

NAT gateways tagged `zombiescope:ignore=true` are skipped.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

import boto3

from zombiescope.detectors.base import BaseDetector, Finding
from zombiescope.redact import resolve_display_id, with_redaction_notice
from zombiescope.resources import load_price_table
from zombiescope.retry import aws_call, paginate_all

# ---------------------------------------------------------------------------
# Price table
# ---------------------------------------------------------------------------

_PRICE_DATA: dict[str, Any] = load_price_table("nat")
_REGIONS: dict[str, dict[str, float]] = _PRICE_DATA["regions"]
_FALLBACK_REGION: str = _PRICE_DATA["fallback_region"]

_HOURS_PER_MONTH = 730
_BYTES_THRESHOLD = 1_048_576  # 1 MiB
_OBSERVATION_DAYS = 14


def _get_hourly_rate(region: str) -> tuple[float, bool]:
    region_data = _REGIONS.get(region)
    fallback = False
    if region_data is None:
        region_data = _REGIONS[_FALLBACK_REGION]
        fallback = True
    return region_data["per_hour"], fallback


class NatGatewayDetector(BaseDetector):
    """Detects NAT gateways with near-zero traffic over the past 14 days."""

    DETECTOR_ID = "nat_gateway"
    RESOURCE_TYPE = "AWS::EC2::NatGateway"

    # -- detect --------------------------------------------------------------

    def detect(
        self, session: boto3.Session, region: str, redact: bool = True
    ) -> list[Finding]:
        ec2 = session.client("ec2", region_name=region)
        cw = session.client("cloudwatch", region_name=region)
        findings: list[Finding] = []

        paginator = ec2.get_paginator("describe_nat_gateways")
        pages = paginate_all(
            paginator, Filters=[{"Name": "state", "Values": ["available"]}]
        )

        end_time = datetime.now(timezone.utc)
        start_time = end_time - timedelta(days=_OBSERVATION_DAYS)

        for page in pages:
            for ngw in page.get("NatGateways", []):
                # Skip ignored
                tags = {t["Key"]: t["Value"] for t in ngw.get("Tags", [])}
                if tags.get("zombiescope:ignore", "").lower() == "true":
                    continue

                raw_id: str = ngw["NatGatewayId"]
                state: str = ngw.get("State", "available")

                # Query CloudWatch for total outbound bytes
                total_bytes = self._get_total_bytes(cw, raw_id, start_time, end_time)

                if total_bytes >= _BYTES_THRESHOLD:
                    continue  # Active traffic; not a zombie.

                monthly = self.monthly_cost(region)
                _, used_fallback = _get_hourly_rate(region)
                display_id = resolve_display_id(raw_id, "nat", redact)

                evidence = [
                    f"NAT gateway state: {state}",
                    f"Bytes out to destination (past {_OBSERVATION_DAYS} days): "
                    f"{total_bytes:,}",
                    f"Threshold for zombie classification: {_BYTES_THRESHOLD:,} bytes (1 MiB)",
                    f"Observation window: {_OBSERVATION_DAYS} days",
                ]
                if used_fallback:
                    evidence.append(
                        f"Note: price used us-east-1 fallback rate "
                        f"(region '{region}' not in price table)"
                    )

                findings.append(
                    Finding(
                        detector_id=self.DETECTOR_ID,
                        resource_type=self.RESOURCE_TYPE,
                        display_id=display_id,
                        region=region,
                        size_label="N/A",
                        age_days=0,  # The API gives no reliable idle age.
                        evidence=evidence,
                        monthly_cost_usd=monthly,
                        cost_is_estimate=True,
                        exorcism_plan=with_redaction_notice(
                            self.exorcism(display_id, region, cost=monthly), redact
                        ),
                    )
                )

        return findings

    @staticmethod
    def _get_total_bytes(
        cw: Any, nat_id: str, start_time: datetime, end_time: datetime
    ) -> int:
        """Return total NatGatewayBytesOutToDestination bytes via CloudWatch.

        Errors propagate: a failed lookup must not be read as "0 bytes",
        which would flag a busy NAT gateway as idle.
        """
        resp = aws_call(
            cw.get_metric_data,
            MetricDataQueries=[
                {
                    "Id": "nat_bytes",
                    "MetricStat": {
                        "Metric": {
                            "Namespace": "AWS/NATGateway",
                            "MetricName": "NatGatewayBytesOutToDestination",
                            "Dimensions": [
                                {
                                    "Name": "NatGatewayId",
                                    "Value": nat_id,
                                }
                            ],
                        },
                        "Period": 86400,  # 1 day in seconds
                        "Stat": "Sum",
                    },
                    "ReturnData": True,
                }
            ],
            StartTime=start_time,
            EndTime=end_time,
        )
        results = resp.get("MetricDataResults", [])
        values = results[0].get("Values", []) if results else []
        return int(sum(values))

    # -- monthly_cost --------------------------------------------------------

    @staticmethod
    def monthly_cost(region: str) -> float:
        """Return estimated monthly NAT gateway cost (hourly rate × 730 h/month).

        Does not include data-processing charges.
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
        return (
            f"# REVIEW BEFORE RUNNING\n"
            f"set -euo pipefail\n"
            f"# Zombie: NAT Gateway with Low Traffic (Tombstone)\n"
            f"# Estimated monthly savings: ${cost:.2f}\n"
            f"# No data-loss risk: NAT gateways hold no persistent data.\n"
            f"\n"
            f"# Delete the low-traffic NAT gateway\n"
            f"aws ec2 delete-nat-gateway \\\n"
            f"  --nat-gateway-id {display_id} \\\n"
            f"  --region {region}\n"
        )
