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

from zombiescope.detectors.base import (
    NO_COMMAND_EVIDENCE,
    BaseDetector,
    Finding,
    warn_if_availability_mode_unknown,
)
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
        mode_unknown = warn_if_availability_mode_unknown(ec2)

        paginator = ec2.get_paginator("describe_nat_gateways")
        pages = paginate_all(
            paginator, Filters=[{"Name": "state", "Values": ["available"]}]
        )

        end_time = _now_utc()
        start_time = end_time - timedelta(days=_OBSERVATION_DAYS)

        for page in pages:
            for ngw in page.get("NatGateways", []):
                # Skip ignored
                tags = {t["Key"]: t["Value"] for t in ngw.get("Tags", [])}
                if tags.get("zombiescope:ignore", "").lower() == "true":
                    continue

                # Regional NAT gateways use the NatGatewayId dimension together
                # with AvailabilityZone (Amazon VPC user guide, "CloudWatch
                # metrics for your NAT gateway", dimensions table:
                # https://docs.aws.amazon.com/vpc/latest/userguide/metrics-dimensions-nat-gateway.html).
                # CloudWatch returns statistics only for the dimension
                # combinations that were published (CloudWatch user guide,
                # "Amazon CloudWatch concepts", section "Dimension
                # combinations":
                # https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/cloudwatch_concepts.html),
                # so the NatGatewayId-only query has no data for a regional
                # gateway. Not checked. botocore 1.34.0 has no
                # NatGateway.AvailabilityMode member, so the parser drops the
                # field; then (mode_unknown) the finding is kept but gets no
                # delete command.
                if not mode_unknown and ngw.get("AvailabilityMode") == "regional":
                    continue

                # A NAT gateway younger than the traffic window has not been
                # measured for the whole 14 days: do not call it idle.
                created = ngw.get("CreateTime")
                if created is not None:
                    if created.tzinfo is None:
                        created = created.replace(tzinfo=timezone.utc)
                    if end_time - created < timedelta(days=_OBSERVATION_DAYS):
                        continue

                raw_id: str = ngw["NatGatewayId"]
                state: str = ngw.get("State", "available")
                alloc_ids: list[str] = [
                    a["AllocationId"]
                    for a in ngw.get("NatGatewayAddresses", [])
                    if a.get("AllocationId")
                ]

                # Query CloudWatch for total outbound bytes
                total_bytes = self._get_total_bytes(cw, raw_id, start_time, end_time)

                if total_bytes is not None and total_bytes >= _BYTES_THRESHOLD:
                    continue  # Active traffic; not a zombie.

                monthly = self.monthly_cost(region)
                display_id = resolve_display_id(raw_id, "nat", redact)

                evidence = self.build_evidence(region, state, total_bytes)
                # No datapoints: the page does not say whether an idle gateway
                # publishes zeros or nothing (Amazon VPC user guide,
                # "CloudWatch metrics for your NAT gateway"), so the traffic
                # is not known and no delete command is given.
                no_data = total_bytes is None
                if no_data:
                    monthly = 0.0
                    if NO_COMMAND_EVIDENCE not in evidence:
                        evidence.append(NO_COMMAND_EVIDENCE)
                if mode_unknown:
                    # No delete command, so the cost is not counted.
                    import botocore

                    monthly = 0.0
                    evidence.append(
                        f"Regional or zonal is not known (botocore "
                        f"{botocore.__version__} has no AvailabilityMode). A "
                        "regional NAT gateway has no data under the "
                        "NatGatewayId-only query."
                    )
                    if NO_COMMAND_EVIDENCE not in evidence:
                        evidence.append(NO_COMMAND_EVIDENCE)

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
                            self.exorcism(
                                display_id,
                                region,
                                cost=monthly,
                                allocation_ids=[
                                    resolve_display_id(a, "eipalloc", redact)
                                    for a in alloc_ids
                                ],
                                private=ngw.get("ConnectivityType") == "private",
                                no_delete=mode_unknown,
                                no_data=no_data,
                            ),
                            redact,
                        ),
                    )
                )

        return findings

    @staticmethod
    def _get_total_bytes(
        cw: Any, nat_id: str, start_time: datetime, end_time: datetime
    ) -> int | None:
        """Return total BytesOutToDestination bytes via CloudWatch (AWS/NATGateway).

        Returns None when CloudWatch returned no datapoints at all (no values).

        Errors propagate: a failed lookup must not be read as "0 bytes",
        which would flag a busy NAT gateway as idle.
        """
        queries = [
            {
                "Id": "nat_bytes",
                "MetricStat": {
                    "Metric": {
                        "Namespace": "AWS/NATGateway",
                        "MetricName": "BytesOutToDestination",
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
        ]
        total = 0.0
        points = 0
        token: str | None = None
        while True:
            kwargs: dict[str, Any] = {
                "MetricDataQueries": queries,
                "StartTime": start_time,
                "EndTime": end_time,
            }
            if token:
                kwargs["NextToken"] = token
            resp = aws_call(cw.get_metric_data, **kwargs)
            results = resp.get("MetricDataResults", [])
            if not results:
                raise RuntimeError("CloudWatch returned no MetricDataResults")
            token = resp.get("NextToken")
            for result in results:
                status = result.get("StatusCode")
                # PartialData means more points follow on the next page
                # (CloudWatch API reference, MetricDataResult.StatusCode), so it
                # is only accepted while a NextToken is returned. Anything else
                # that is not Complete is an error, never a byte count.
                if status == "PartialData" and token:
                    pass
                elif status != "Complete":
                    raise RuntimeError(
                        f"CloudWatch result is not complete (StatusCode={status!r})"
                    )
                total += sum(result.get("Values", []))
                points += len(result.get("Values", []))
            if not token:
                break
        if points == 0:
            return None
        return int(total)

    # -- evidence ------------------------------------------------------------

    @staticmethod
    def build_evidence(
        region: str, state: str, total_bytes: int | None
    ) -> list[str]:
        """Evidence lines for a low-traffic NAT gateway (also used by the demo).

        ``total_bytes=None`` means CloudWatch returned no datapoints.
        """
        _, used_fallback = _get_hourly_rate(region)
        if total_bytes is None:
            traffic_line = (
                f"No BytesOutToDestination datapoints were returned for the past "
                f"{_OBSERVATION_DAYS} days."
            )
        else:
            traffic_line = (
                f"Bytes out to destination (past {_OBSERVATION_DAYS} days): "
                f"{total_bytes:,}"
            )
        evidence = [
            f"NAT gateway state: {state}",
            traffic_line,
            f"Threshold for zombie classification: {_BYTES_THRESHOLD:,} bytes (1 MiB)",
            f"Observation window: {_OBSERVATION_DAYS} days",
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
        allocation_ids: list[str] | None = None,
        private: bool = False,
        no_delete: bool = False,
        no_data: bool = False,
        **kwargs: Any,
    ) -> str:
        alloc_ids = allocation_ids or []
        release = ""
        listing = ""
        if private:
            pass
        elif alloc_ids:
            release = "".join(
                f"# aws ec2 release-address \\\n"
                f"#   --allocation-id {a} \\\n"
                f"#   --region {region} \\\n"
                f"#   --no-cli-pager\n"
                for a in alloc_ids
            )
            listing = ", ".join(alloc_ids)
        else:
            release = (
                f"# aws ec2 release-address \\\n"
                f"#   --allocation-id <allocation-id> \\\n"
                f"#   --region {region} \\\n"
                f"#   --no-cli-pager\n"
            )
            listing = "(none listed; look it up with describe-nat-gateways)"
        if private:
            step3 = (
                f"# This is a private NAT gateway: it has no Elastic IP, so there is\n"
                f"# no address to release.\n"
            )
        else:
            step3 = (
                f"# Step 3 (optional) - release the Elastic IP of this NAT gateway.\n"
                f"# Deleting the NAT gateway does NOT release its address; it stays\n"
                f"# allocated and keeps billing as an idle Elastic IP.\n"
                f"# Allocation ID(s): {listing}\n"
                f"# WARNING: a released address goes back to the pool. AWS says you might\n"
                f"# be able to recover it, but not if it was allocated to another account\n"
                f"# or recovery would exceed your Elastic IP quota.\n"
                f"# Do not uncomment it if anything allowlists it.\n"
                f"{release}"
            )
        if no_data and not no_delete:
            step3 = step3.replace(
                "# Step 3 (optional) - release",
                "# Optional, after the NAT gateway is deleted - release",
            )
            return (
                f"# REVIEW BEFORE RUNNING\n"
                f"set -euo pipefail\n"
                f"# Zombie: NAT Gateway, traffic not known (Tombstone)\n"
                f"# Estimated monthly savings: ${cost:.2f}\n"
                f"# No data-loss risk: NAT gateways hold no persistent data.\n"
                f"# No BytesOutToDestination datapoints were returned for the past 14 days, so the traffic is not known. No delete command is given.\n"
                f"# WARNING: route table entries that point at this NAT gateway are left\n"
                f"# without a target (blackhole) once it is deleted; update those routes.\n"
                f"# Check whether anything still routes through it. The delete commands below are commented out; uncomment them only after that check.\n"
                f"# aws ec2 delete-nat-gateway \\\n"
                f"#   --nat-gateway-id {display_id} \\\n"
                f"#   --region {region} \\\n"
                f"#   --no-cli-pager\n"
                f"# aws ec2 wait nat-gateway-deleted \\\n"
                f"#   --nat-gateway-ids {display_id} \\\n"
                f"#   --region {region} \\\n"
                f"#   --no-cli-pager\n"
                f"\n"
                f"{step3}"
            )
        if no_delete:
            traffic_note = (
                "# No BytesOutToDestination datapoints were returned for the past 14 days, so the traffic is not known. No delete command is given.\n"
                if no_data
                else "# The low-traffic test looks only at BytesOutToDestination\n"
                "# (bytes sent out through the NAT gateway to the destination), under 1 MiB in the last 14 days.\n"
            )
            step3 = step3.replace(
                "# Step 3 (optional) - release",
                "# Optional, after the NAT gateway is deleted - release",
            )
            header = (
                "# Zombie: NAT Gateway, traffic not known (Tombstone)"
                if no_data
                else "# Zombie: NAT Gateway with Low Traffic (Tombstone)"
            )
            return (
                f"# REVIEW BEFORE RUNNING\n"
                f"set -euo pipefail\n"
                f"{header}\n"
                f"# Estimated monthly savings: ${cost:.2f}\n"
                f"# No data-loss risk: NAT gateways hold no persistent data.\n"
                f"# No delete command is given: this botocore has no NatGateway\n"
                f"# AvailabilityMode field, so regional and zonal NAT gateways cannot be\n"
                f"# told apart. A regional NAT gateway has no data under the\n"
                f"# NatGatewayId-only query. Upgrade boto3/botocore and scan again, or\n"
                f"# check the gateway in the console.\n"
                f"# WARNING: route table entries that point at this NAT gateway are left\n"
                f"# without a target (blackhole) once it is deleted; update those routes.\n"
                f"{traffic_note}"
                f"# Deleting the NAT gateway {display_id} is not scripted here.\n"
                f"\n"
                f"{step3}"
            )
        return (
            f"# REVIEW BEFORE RUNNING\n"
            f"set -euo pipefail\n"
            f"# Zombie: NAT Gateway with Low Traffic (Tombstone)\n"
            f"# Estimated monthly savings: ${cost:.2f}\n"
            f"# No data-loss risk: NAT gateways hold no persistent data.\n"
            f"# WARNING: route table entries that point at this NAT gateway are left\n"
            f"# without a target (blackhole) once it is deleted; update those routes.\n"
            f"# The low-traffic test looks only at BytesOutToDestination\n"
            f"# (bytes sent out through the NAT gateway to the destination), under 1 MiB in the last 14 days.\n"
            f"\n"
            f"# Step 1 - delete the low-traffic NAT gateway\n"
            f"aws ec2 delete-nat-gateway \\\n"
            f"  --nat-gateway-id {display_id} \\\n"
            f"  --region {region} \\\n"
            f"  --no-cli-pager\n"
            f"\n"
            f"# Step 2 - wait until the NAT gateway is deleted\n"
            f"aws ec2 wait nat-gateway-deleted \\\n"
            f"  --nat-gateway-ids {display_id} \\\n"
            f"  --region {region} \\\n"
            f"  --no-cli-pager\n"
            f"\n"
            f"{step3}"
        )


def _now_utc() -> datetime:
    """Return current UTC time. Extracted so tests can monkeypatch it."""
    return datetime.now(timezone.utc)

