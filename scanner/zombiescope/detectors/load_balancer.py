"""
Detector: Load Balancers with No Healthy Targets (load_balancer)

Finds ALBs, NLBs (via elbv2) and CLBs (via elb) that have no healthy targets
or no registered instances.

Load balancers tagged `zombiescope:ignore=true` are skipped.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import boto3
from botocore.exceptions import ClientError
from zombiescope.detectors.base import BaseDetector, Finding
from zombiescope.redact import resolve_display_id, with_redaction_notice
from zombiescope.resources import load_price_table
from zombiescope.retry import aws_call, paginate_all

# ---------------------------------------------------------------------------
# Price table
# ---------------------------------------------------------------------------

_PRICE_DATA: dict[str, Any] = load_price_table("elb")
_REGIONS: dict[str, dict[str, float]] = _PRICE_DATA["regions"]
_FALLBACK_REGION: str = _PRICE_DATA["fallback_region"]

_HOURS_PER_MONTH = 730

# Classic load balancers use a different CloudFormation resource type.
CLB_RESOURCE_TYPE = "AWS::ElasticLoadBalancing::LoadBalancer"


def _get_lb_rate(lb_type: str, region: str) -> tuple[float, bool]:
    """Return (hourly_rate, used_fallback) for the given LB type and region."""
    region_data = _REGIONS.get(region)
    fallback = False
    if region_data is None:
        region_data = _REGIONS[_FALLBACK_REGION]
        fallback = True
    rate = region_data.get(lb_type.lower(), region_data.get("alb", 0.008))
    return rate, fallback


class LoadBalancerDetector(BaseDetector):
    """Detects load balancers (ALB/NLB/CLB) with no healthy targets."""

    DETECTOR_ID = "load_balancer"
    RESOURCE_TYPE = "AWS::ElasticLoadBalancingV2::LoadBalancer"

    # -- detect --------------------------------------------------------------

    def detect(
        self, session: boto3.Session, region: str, redact: bool = True
    ) -> list[Finding]:
        findings: list[Finding] = []
        findings.extend(self._detect_elbv2(session, region, redact))
        findings.extend(self._detect_clb(session, region, redact))
        return findings

    # ---- ALB / NLB via elbv2 -----------------------------------------------

    def _detect_elbv2(
        self, session: boto3.Session, region: str, redact: bool = True
    ) -> list[Finding]:
        elbv2 = session.client("elbv2", region_name=region)
        findings: list[Finding] = []

        paginator = elbv2.get_paginator("describe_load_balancers")
        for page in paginate_all(paginator):
            for lb in page.get("LoadBalancers", []):
                lb_arn: str = lb["LoadBalancerArn"]
                lb_name: str = lb["LoadBalancerName"]
                lb_type_raw: str = lb.get("Type", "application").lower()
                lb_type = "alb" if lb_type_raw == "application" else "nlb"

                # Check tags for ignore flag. A failed lookup must not turn an
                # ignored (or unknown) load balancer into a finding: let it raise.
                tag_resp = aws_call(elbv2.describe_tags, ResourceArns=[lb_arn])
                tags = {}
                for td in tag_resp.get("TagDescriptions", []):
                    tags = {t["Key"]: t["Value"] for t in td.get("Tags", [])}
                if tags.get("zombiescope:ignore", "").lower() == "true":
                    continue

                # Get target groups. "No target groups" is a real answer;
                # any other failure must reach scan_region (no false zombie).
                try:
                    tg_resp = aws_call(elbv2.describe_target_groups, LoadBalancerArn=lb_arn)
                    target_groups = tg_resp.get("TargetGroups", [])
                except ClientError as exc:
                    if exc.response.get("Error", {}).get("Code") != "TargetGroupNotFound":
                        raise
                    target_groups = []
                num_tgs = len(target_groups)

                # Count healthy targets across all target groups. A failed
                # health lookup raises instead of counting as "0 healthy".
                total_healthy = 0
                for tg in target_groups:
                    tg_arn = tg["TargetGroupArn"]
                    health_resp = aws_call(elbv2.describe_target_health, TargetGroupArn=tg_arn)
                    for desc in health_resp.get("TargetHealthDescriptions", []):
                        if desc.get("TargetHealth", {}).get("State") == "healthy":
                            total_healthy += 1

                if total_healthy > 0:
                    continue  # Has healthy targets; not a zombie.

                monthly = self.monthly_cost(lb_type, region)
                _, used_fallback = _get_lb_rate(lb_type, region)
                display_id = resolve_display_id(lb_arn, lb_type, redact)

                evidence = [
                    f"Load balancer type: {lb_type.upper()}",
                    f"Target groups: {num_tgs}",
                    f"Healthy targets: 0",
                    f"Load balancer state: {lb.get('State', {}).get('Code', 'unknown')}",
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
                            self.exorcism(
                                display_id,
                                region,
                                cost=monthly,
                                lb_type=lb_type,
                                use_elbv2=True,
                            ),
                            redact,
                        ),
                    )
                )

        return findings

    # ---- CLB (classic) -------------------------------------------------------

    def _detect_clb(
        self, session: boto3.Session, region: str, redact: bool = True
    ) -> list[Finding]:
        elb = session.client("elb", region_name=region)
        findings: list[Finding] = []

        paginator = elb.get_paginator("describe_load_balancers")
        for page in paginate_all(paginator):
            for lb in page.get("LoadBalancerDescriptions", []):
                lb_name: str = lb["LoadBalancerName"]

                # Check tags for ignore flag. A failed lookup must not create a
                # finding: let the error reach scan_region.
                tag_resp = aws_call(elb.describe_tags, LoadBalancerNames=[lb_name])
                tags = {}
                for td in tag_resp.get("TagDescriptions", []):
                    tags = {t["Key"]: t["Value"] for t in td.get("Tags", [])}
                if tags.get("zombiescope:ignore", "").lower() == "true":
                    continue

                # Count registered instances and healthy ones. A failed health
                # lookup raises instead of counting as "0 healthy".
                registered = lb.get("Instances", [])
                num_registered = len(registered)

                healthy_count = 0
                health_resp = aws_call(elb.describe_instance_health, LoadBalancerName=lb_name)
                for inst_state in health_resp.get("InstanceStates", []):
                    if inst_state.get("State") == "InService":
                        healthy_count += 1

                if healthy_count > 0:
                    continue  # Has healthy instances; not a zombie.

                monthly = self.monthly_cost("clb", region)
                _, used_fallback = _get_lb_rate("clb", region)
                # Classic LB names are only unique per region, so the region is
                # part of the display id (hashed when redacting).
                if redact:
                    display_id = resolve_display_id(f"{region}/{lb_name}", "clb", True)
                    cmd_name = display_id
                else:
                    display_id = f"{lb_name}@{region}"
                    cmd_name = lb_name

                evidence = [
                    f"Load balancer type: CLB (Classic)",
                    f"Registered instances: {num_registered}",
                    f"Healthy instances (InService): 0",
                ]
                if used_fallback:
                    evidence.append(
                        f"Note: price used us-east-1 fallback rate "
                        f"(region '{region}' not in price table)"
                    )

                findings.append(
                    Finding(
                        detector_id=self.DETECTOR_ID,
                        resource_type=CLB_RESOURCE_TYPE,
                        display_id=display_id,
                        region=region,
                        size_label="N/A",
                        age_days=0,  # The API gives no reliable age.
                        evidence=evidence,
                        monthly_cost_usd=monthly,
                        cost_is_estimate=True,
                        exorcism_plan=with_redaction_notice(
                            self.exorcism(
                                display_id,
                                region,
                                cost=monthly,
                                lb_type="clb",
                                use_elbv2=False,
                                resource_name=cmd_name,
                            ),
                            redact,
                        ),
                    )
                )

        return findings

    # -- monthly_cost --------------------------------------------------------

    @staticmethod
    def monthly_cost(lb_type: str, region: str) -> float:
        """Return estimated monthly LB cost.

        Formula: hourly_rate[lb_type][region] * 730 hours/month
        """
        rate, _ = _get_lb_rate(lb_type, region)
        return round(rate * _HOURS_PER_MONTH, 2)

    # -- exorcism ------------------------------------------------------------

    @staticmethod
    def exorcism(
        display_id: str,
        region: str,
        *,
        cost: float = 0.0,
        lb_type: str = "alb",
        use_elbv2: bool = True,
        resource_name: str | None = None,
        **kwargs: Any,
    ) -> str:
        if use_elbv2:
            cmd = (
                f"aws elbv2 delete-load-balancer \\\n"
                f"  --load-balancer-arn {display_id} \\\n"
                f"  --region {region}"
            )
        else:
            cmd = (
                f"aws elb delete-load-balancer \\\n"
                f"  --load-balancer-name {resource_name or display_id} \\\n"
                f"  --region {region}"
            )

        return (
            f"# REVIEW BEFORE RUNNING\n"
            f"set -euo pipefail\n"
            f"# Zombie: Load Balancer with No Healthy Targets (Tombstone)\n"
            f"# Estimated monthly savings: ${cost:.2f}\n"
            f"# No data-loss risk: load balancers hold no data.\n"
            f"\n"
            f"# Delete the empty load balancer\n"
            f"{cmd}\n"
        )
