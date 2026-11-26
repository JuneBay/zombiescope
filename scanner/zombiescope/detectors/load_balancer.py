"""
Detector: Load Balancers with No Registered Targets (load_balancer)

Finds ALBs and NLBs (via elbv2) with no registered target, or only draining or
unused targets, and CLBs (via elb) with no registered instance. A load balancer
whose targets are all unhealthy is NOT idle: AWS fails open and routes to them.
An ALB whose listeners redirect or return fixed responses is not reported.
A load balancer whose target group belongs to an Auto Scaling group or ECS
service (possibly scaled to zero), or a CLB named by an Auto Scaling group or
ECS service, is
not reported either. These lookups run once per region and only when a load
balancer would otherwise be reported; any failure fails the whole detector.

Load balancers tagged `zombiescope:ignore=true` are skipped, and so are load
balancers created less than 14 days ago (CreatedTime unknown: not skipped).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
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


_STATIC_ACTION_TYPES = ("redirect", "fixed-response")

# A load balancer younger than this has not had time to get its targets
# (same floor as volumes, stopped instances and NAT gateways).
_MIN_AGE_DAYS = 14


def _now_utc() -> datetime:
    """Return current UTC time. Extracted so tests can monkeypatch it."""
    return datetime.now(timezone.utc)


def _is_old_enough(created: datetime | None) -> bool | None:
    """True if created at least 14 days ago, False if younger, None if unknown."""
    if created is None:
        return None
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return _now_utc() - created >= timedelta(days=_MIN_AGE_DAYS)


# Load balancers fail open: when every registered target is unhealthy, AWS
# routes requests to all of them anyway. So unhealthy/initial targets mean the
# load balancer is still in use. Only "unused" and "draining" targets (and no
# targets at all) count as idle.
#   ALB: https://docs.aws.amazon.com/elasticloadbalancing/latest/application/target-group-health-checks.html
#        "If a target group contains only unhealthy registered targets, the
#        load balancer routes requests to all those targets, regardless of
#        their health status."
#   NLB: https://docs.aws.amazon.com/elasticloadbalancing/latest/network/target-group-health-checks.html
#        "If all targets fail health checks at the same time in all enabled
#        Availability Zones, the load balancer fails open."
_IDLE_TARGET_STATES = ("unused", "draining")


def _target_in_use(health: dict[str, Any]) -> bool:
    """True if a registered target counts as in use.

    Every state except "unused" and "draining" counts: "healthy", "unhealthy",
    "initial" (fail-open, see above) and "unavailable" (which includes the
    Lambda default Reason "Target.HealthCheckDisabled").
    """
    return health.get("State") not in _IDLE_TARGET_STATES


def _format_target_states(states: list[str]) -> str:
    """'Registered targets: N' plus a per-state breakdown, e.g. '2 (draining 2)'."""
    if not states:
        return "0"
    counts: dict[str, int] = {}
    for s in states:
        counts[s] = counts.get(s, 0) + 1
    breakdown = ", ".join(f"{k} {counts[k]}" for k in sorted(counts))
    return f"{len(states)} ({breakdown})"


_ECS_DESCRIBE_BATCH = 10  # DescribeServices accepts at most 10 services.


class _ScaledToZeroLookup:
    """Lazy, once-per-region lookup of load balancer users that may be scaled to 0.

    An Auto Scaling group (TargetGroupARNs, LoadBalancerNames, TrafficSources) or
    an ECS service (loadBalancers and every task set's loadBalancers) scaled to
    zero leaves its load balancer with no registered targets, but the load
    balancer is not abandoned. Nothing is read until a load balancer would
    otherwise be reported. Any error (including AccessDenied) propagates so no
    false finding is created.
    """

    def __init__(self, session: boto3.Session, region: str) -> None:
        self._session = session
        self._region = region
        self._asg: tuple[set[str], set[str]] | None = None
        self._ecs: tuple[set[str], set[str]] | None = None

    def _asg_sets(self) -> tuple[set[str], set[str]]:
        if self._asg is None:
            client = self._session.client("autoscaling", region_name=self._region)
            tg_arns: set[str] = set()
            lb_names: set[str] = set()
            for page in paginate_all(client.get_paginator("describe_auto_scaling_groups")):
                for group in page.get("AutoScalingGroups", []):
                    tg_arns.update(group.get("TargetGroupARNs", []))
                    lb_names.update(group.get("LoadBalancerNames", []))
                    # TrafficSources (AttachTrafficSources) are not covered by
                    # DescribeLoadBalancerTargetGroups. An identifier is a
                    # target group ARN or a Classic load balancer name.
                    for source in group.get("TrafficSources") or []:
                        ident = source.get("Identifier")
                        if ident:
                            tg_arns.add(ident)
                            lb_names.add(ident)
            self._asg = (tg_arns, lb_names)
        return self._asg

    def _ecs_sets(self) -> tuple[set[str], set[str]]:
        """(target group ARNs, Classic load balancer names) used by ECS services."""
        if self._ecs is None:
            client = self._session.client("ecs", region_name=self._region)
            tg_arns: set[str] = set()
            clb_names: set[str] = set()

            def collect(refs: list[dict[str, Any]]) -> None:
                for lb_ref in refs or []:
                    arn = lb_ref.get("targetGroupArn")
                    if arn:
                        tg_arns.add(arn)
                    name = lb_ref.get("loadBalancerName")
                    if name:
                        clb_names.add(name)
                    alt = (lb_ref.get("advancedConfiguration") or {}).get(
                        "alternateTargetGroupArn"
                    )
                    if alt:
                        tg_arns.add(alt)

            clusters: list[str] = []
            for page in paginate_all(client.get_paginator("list_clusters")):
                clusters.extend(page.get("clusterArns", []))
            for cluster in clusters:
                services: list[str] = []
                for page in paginate_all(
                    client.get_paginator("list_services"), cluster=cluster
                ):
                    services.extend(page.get("serviceArns", []))
                for i in range(0, len(services), _ECS_DESCRIBE_BATCH):
                    resp = aws_call(
                        client.describe_services,
                        cluster=cluster,
                        services=services[i : i + _ECS_DESCRIBE_BATCH],
                    )
                    for svc in resp.get("services", []):
                        collect(svc.get("loadBalancers", []))
                        for task_set in svc.get("taskSets") or []:
                            collect(task_set.get("loadBalancers", []))
            self._ecs = (tg_arns, clb_names)
        return self._ecs

    def target_group_in_use(self, target_group_arns: list[str]) -> bool:
        """True if any of the target groups belongs to an ASG or ECS service."""
        if not target_group_arns:
            return False
        wanted = set(target_group_arns)
        return bool(wanted & self._asg_sets()[0]) or bool(
            wanted & self._ecs_sets()[0]
        )

    def clb_in_use(self, name: str) -> bool:
        """True if an Auto Scaling group or an ECS service names this CLB."""
        return name in self._asg_sets()[1] or name in self._ecs_sets()[1]


class LoadBalancerDetector(BaseDetector):
    """Detects load balancers (ALB/NLB/CLB) with no healthy targets."""

    DETECTOR_ID = "load_balancer"
    RESOURCE_TYPE = "AWS::ElasticLoadBalancingV2::LoadBalancer"

    # -- detect --------------------------------------------------------------

    def detect(
        self, session: boto3.Session, region: str, redact: bool = True
    ) -> list[Finding]:
        findings: list[Finding] = []
        lookup = _ScaledToZeroLookup(session, region)
        findings.extend(self._detect_elbv2(session, region, redact, lookup))
        findings.extend(self._detect_clb(session, region, redact, lookup))
        return findings

    # ---- ALB / NLB via elbv2 -----------------------------------------------

    def _detect_elbv2(
        self,
        session: boto3.Session,
        region: str,
        redact: bool = True,
        lookup: _ScaledToZeroLookup | None = None,
    ) -> list[Finding]:
        elbv2 = session.client("elbv2", region_name=region)
        lookup = lookup or _ScaledToZeroLookup(session, region)
        findings: list[Finding] = []

        paginator = elbv2.get_paginator("describe_load_balancers")
        for page in paginate_all(paginator):
            for lb in page.get("LoadBalancers", []):
                lb_arn: str = lb["LoadBalancerArn"]
                lb_name: str = lb["LoadBalancerName"]
                lb_type_raw: str = lb.get("Type", "application").lower()
                if lb_type_raw == "gateway":
                    # No Gateway Load Balancer rate in the price table, so
                    # these are not reported (pricing them as NLB would be wrong).
                    continue
                if lb.get("State", {}).get("Code") == "provisioning":
                    continue  # Not ready yet; too new to judge.
                # Younger than the observation window: its targets may not be
                # registered yet (for example a deployment in progress).
                created_known = _is_old_enough(lb.get("CreatedTime"))
                if created_known is False:
                    continue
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
                    tg_pages = paginate_all(
                        elbv2.get_paginator("describe_target_groups"),
                        LoadBalancerArn=lb_arn,
                    )
                    target_groups = [
                        tg for page_ in tg_pages for tg in page_.get("TargetGroups", [])
                    ]
                except ClientError as exc:
                    if exc.response.get("Error", {}).get("Code") != "TargetGroupNotFound":
                        raise
                    target_groups = []
                num_tgs = len(target_groups)

                # Count healthy targets across all target groups. A failed
                # health lookup raises instead of counting as "0 healthy".
                total_in_use = 0
                target_states: list[str] = []
                for tg in target_groups:
                    tg_arn = tg["TargetGroupArn"]
                    health_resp = aws_call(elbv2.describe_target_health, TargetGroupArn=tg_arn)
                    for desc in health_resp.get("TargetHealthDescriptions", []):
                        th = desc.get("TargetHealth", {})
                        target_states.append(str(th.get("State", "unknown")))
                        if _target_in_use(th):
                            total_in_use += 1

                if total_in_use > 0:
                    continue  # Has registered targets in use; not a zombie.

                # An ALB with no target in use may still answer requests with
                # redirect or fixed-response actions, whatever its number of
                # target groups. Failures here propagate.
                if lb_type == "alb" and self._serves_redirect_or_fixed_response(
                    elbv2, lb_arn
                ):
                    continue

                # A target group owned by an Auto Scaling group or ECS service
                # means the load balancer is scaled to zero, not abandoned.
                if lookup.target_group_in_use(
                    [tg["TargetGroupArn"] for tg in target_groups]
                ):
                    continue

                monthly = self.monthly_cost(lb_type, region)
                display_id = resolve_display_id(lb_arn, lb_type, redact)

                evidence = self.build_elbv2_evidence(
                    region,
                    lb_type,
                    num_tgs,
                    lb.get("State", {}).get("Code", "unknown"),
                    target_states,
                    created_unknown=created_known is None,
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

    @staticmethod
    def _serves_redirect_or_fixed_response(elbv2: Any, lb_arn: str) -> bool:
        """True if any listener default action or rule action is a redirect
        or fixed-response. Errors propagate (no false zombie)."""
        listeners: list[dict[str, Any]] = []
        for page in paginate_all(
            elbv2.get_paginator("describe_listeners"), LoadBalancerArn=lb_arn
        ):
            listeners.extend(page.get("Listeners", []))
        for listener in listeners:
            for action in listener.get("DefaultActions", []):
                if action.get("Type") in _STATIC_ACTION_TYPES:
                    return True
            for page in paginate_all(
                elbv2.get_paginator("describe_rules"),
                ListenerArn=listener["ListenerArn"],
            ):
                for rule in page.get("Rules", []):
                    for action in rule.get("Actions", []):
                        if action.get("Type") in _STATIC_ACTION_TYPES:
                            return True
        return False

    # ---- CLB (classic) -------------------------------------------------------

    def _detect_clb(
        self,
        session: boto3.Session,
        region: str,
        redact: bool = True,
        lookup: _ScaledToZeroLookup | None = None,
    ) -> list[Finding]:
        elb = session.client("elb", region_name=region)
        lookup = lookup or _ScaledToZeroLookup(session, region)
        findings: list[Finding] = []

        paginator = elb.get_paginator("describe_load_balancers")
        for page in paginate_all(paginator):
            for lb in page.get("LoadBalancerDescriptions", []):
                lb_name: str = lb["LoadBalancerName"]
                created_known = _is_old_enough(lb.get("CreatedTime"))
                if created_known is False:
                    continue  # Too new: instances may not be registered yet.

                # Check tags for ignore flag. A failed lookup must not create a
                # finding: let the error reach scan_region.
                tag_resp = aws_call(elb.describe_tags, LoadBalancerNames=[lb_name])
                tags = {}
                for td in tag_resp.get("TagDescriptions", []):
                    tags = {t["Key"]: t["Value"] for t in td.get("Tags", [])}
                if tags.get("zombiescope:ignore", "").lower() == "true":
                    continue

                # Registered instances. A CLB with any registered instance is
                # not reported, even when all are OutOfService (same rule as
                # ALB/NLB). A failed health lookup raises instead of counting
                # as "0 healthy".
                registered = lb.get("Instances", [])
                num_registered = len(registered)
                if num_registered > 0:
                    continue  # Has registered instances; not a zombie.

                healthy_count = 0
                health_resp = aws_call(elb.describe_instance_health, LoadBalancerName=lb_name)
                for inst_state in health_resp.get("InstanceStates", []):
                    if inst_state.get("State") == "InService":
                        healthy_count += 1

                if healthy_count > 0:
                    continue  # Safety net: health lists an InService instance.

                # Named by an Auto Scaling group or an ECS service (maybe
                # scaled to 0): not abandoned.
                if lookup.clb_in_use(lb_name):
                    continue

                monthly = self.monthly_cost("clb", region)
                # Classic LB names are only unique per region, so the region is
                # part of the display id (hashed when redacting).
                if redact:
                    display_id = resolve_display_id(f"{region}/{lb_name}", "clb", True)
                    cmd_name = display_id
                else:
                    display_id = f"{lb_name}@{region}"
                    cmd_name = lb_name

                evidence = self.build_clb_evidence(
                    region, num_registered, created_unknown=created_known is None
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

    # -- evidence ------------------------------------------------------------

    @staticmethod
    def _fallback_note(lb_type: str, region: str) -> list[str]:
        _, used_fallback = _get_lb_rate(lb_type, region)
        if not used_fallback:
            return []
        return [
            f"Note: price used us-east-1 fallback rate "
            f"(region '{region}' not in price table)"
        ]

    @staticmethod
    def build_elbv2_evidence(
        region: str,
        lb_type: str,
        num_tgs: int,
        state: str,
        target_states: list[str] | None = None,
        created_unknown: bool = False,
    ) -> list[str]:
        """Evidence lines for an idle ALB/NLB (also used by the demo)."""
        return [
            f"Load balancer type: {lb_type.upper()}",
            f"Target groups: {num_tgs}",
            f"Registered targets: {_format_target_states(target_states or [])}",
            f"Load balancer state: {state}",
            *(["Created: unknown"] if created_unknown else []),
            *LoadBalancerDetector._fallback_note(lb_type, region),
        ]

    @staticmethod
    def build_clb_evidence(
        region: str, num_registered: int, created_unknown: bool = False
    ) -> list[str]:
        """Evidence lines for an idle Classic load balancer (also used by the demo)."""
        return [
            "Load balancer type: CLB (Classic)",
            f"Registered instances: {num_registered}",
            "Healthy instances (InService): 0",
            *(["Created: unknown"] if created_unknown else []),
            *LoadBalancerDetector._fallback_note("clb", region),
        ]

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
                f"  --region {region} \\\n"
                f"  --no-cli-pager"
            )
        else:
            cmd = (
                f"aws elb delete-load-balancer \\\n"
                f"  --load-balancer-name {resource_name or display_id} \\\n"
                f"  --region {region} \\\n"
                f"  --no-cli-pager"
            )

        if use_elbv2:
            not_checked = (
                "# Not checked: Spot Fleet LoadBalancersConfig, target groups managed from\n"
                "# Kubernetes, or any other owner that can scale to zero.\n"
                "# AWS refuses to delete a load balancer with deletion protection on, or a\n"
                "# Network Load Balancer in use by another service (for example a VPC\n"
                "# endpoint service).\n"
            )
        else:
            not_checked = (
                "# Not checked: Spot Fleet LoadBalancersConfig, or any other owner that\n"
                "# can scale to zero.\n"
            )

        if use_elbv2:
            state_note = (
                "# It has no registered targets (or only draining/unused ones),\n"
                "# no redirect or fixed-response listener actions, and none of\n"
                "# its target groups belongs to an Auto Scaling group or ECS\n"
                "# service found by the scan. DNS names, listeners and rules\n"
                "# are lost when it is deleted.\n"
            )
        else:
            state_note = (
                "# It has no registered instances and is not attached to an\n"
                "# Auto Scaling group or ECS service found by the scan. DNS\n"
                "# names and listeners are lost when it is deleted.\n"
            )
        return (
            f"# REVIEW BEFORE RUNNING\n"
            f"set -euo pipefail\n"
            f"# Zombie: Load Balancer with No Registered Targets (Tombstone)\n"
            f"# Estimated monthly savings: ${cost:.2f}\n"
            f"# No data-loss risk: load balancers hold no data.\n"
            f"{not_checked}"
            f"{state_note}"
            f"\n"
            f"# Delete the idle load balancer\n"
            f"{cmd}\n"
        )
