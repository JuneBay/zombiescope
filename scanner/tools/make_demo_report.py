#!/usr/bin/env python3
"""
Generate a synthetic demo report (web/public/demo/report.json).

This script creates realistic demo findings using the real cost functions,
price tables, exorcism templates and rule-based coroner, so all numbers are
consistent with the code. Every monthly_cost_usd comes from the detector's own
monthly_cost function; nothing is hard-coded. All resource IDs use the demo
pattern (vol-demo0001, etc.). No real account data.

The output is written through ReportBuilder and validates against the schema.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Add scanner to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from zombiescope.coroner.rule_based import RuleBasedCoroner
from zombiescope.detectors.base import Finding
from zombiescope.detectors.ebs_unattached import EbsUnattachedDetector
from zombiescope.detectors.elastic_ip import ElasticIpDetector
from zombiescope.detectors.load_balancer import CLB_RESOURCE_TYPE, LoadBalancerDetector
from zombiescope.detectors.nat_gateway import NatGatewayDetector
from zombiescope.detectors.orphan_snapshot import OrphanSnapshotDetector
from zombiescope.detectors.stopped_instance import StoppedInstanceDetector
from zombiescope.report import ReportBuilder

# Demo data is never redacted: the IDs are fake, not hashes.
_REDACT = False

# ---------------------------------------------------------------------------
# Synthetic inventory. Sizes, types and regions here are the single source for
# both the evidence text and the cost calculation.
# ---------------------------------------------------------------------------

# (display_id, region, size_gib, volume_type, age_days)
EBS_VOLUMES = [
    ("vol-demo0001", "us-east-1", 500, "gp3", 143),
    ("vol-demo0002", "eu-west-1", 200, "io1", 87),
    ("vol-demo0003", "ap-northeast-2", 50, "gp2", 45),
    ("vol-demo0015", "us-west-2", 1000, "st1", 200),
    ("vol-demo0019", "sa-east-1", 75, "gp3", 60),
]

# (display_id, region). The real detector reports age_days 0 for these.
ELASTIC_IPS = [
    ("eip-demo0004", "us-east-1"),
    ("eip-demo0005", "eu-west-1"),
    ("eip-demo0016", "us-west-2"),
]

# (display_id, region, age_days, [(volume_id, size_gib, volume_type, delete_on_termination), ...])
STOPPED_INSTANCES = [
    (
        "i-demo0006",
        "us-west-2",
        75,
        [("vol-demo0020", 200, "gp3", True), ("vol-demo0021", 100, "gp3", False)],
    ),
    ("i-demo0007", "ap-northeast-2", 30, [("vol-demo0022", 100, "gp2", True)]),
]

# (display_id, region, size_gib, age_days, source_volume_id)
SNAPSHOTS = [
    ("snap-demo0008", "us-east-1", 150, 180, "vol-demo0031"),
    ("snap-demo0009", "eu-west-1", 8, 95, "vol-demo0032"),
    ("snap-demo0017", "us-west-2", 250, 110, "vol-demo0033"),
]

# (display_id, region, lb_type, target_groups, registered target states).
# age_days is 0 as in the real detector. Only no targets, or only draining or
# unused targets, count as idle (unhealthy targets would not: AWS fails open).
LOAD_BALANCERS: list[tuple[str, str, str, int, list[str]]] = [
    ("alb-demo0010", "us-east-1", "alb", 0, []),
    ("nlb-demo0011", "eu-west-1", "nlb", 2, ["draining", "draining"]),
    ("clb-demo0012", "us-west-2", "clb", 0, []),
    ("alb-demo0018", "ap-northeast-2", "alb", 1, []),
]

# (display_id, region, bytes_out_14d). age_days is 0 as in the real detector.
NAT_GATEWAYS = [
    ("nat-demo0013", "us-east-1", 524_288),
    ("nat-demo0014", "ap-northeast-2", 204_800),
]


def _ebs_findings() -> list[Finding]:
    out = []
    for vid, region, size, vtype, age in EBS_VOLUMES:
        cost = EbsUnattachedDetector.monthly_cost(size, vtype, region)
        out.append(Finding(
            detector_id=EbsUnattachedDetector.DETECTOR_ID,
            resource_type=EbsUnattachedDetector.RESOURCE_TYPE,
            display_id=vid,
            region=region,
            size_label=f"{size} GiB",
            age_days=age,
            evidence=EbsUnattachedDetector.build_evidence(region, vtype, size, age),
            monthly_cost_usd=cost,
            exorcism_plan=EbsUnattachedDetector.exorcism(
                vid, region, cost=cost, volume_type=vtype
            ),
        ))
    return out


def _eip_findings() -> list[Finding]:
    out = []
    for eid, region in ELASTIC_IPS:
        cost = ElasticIpDetector.monthly_cost(region)
        out.append(Finding(
            detector_id=ElasticIpDetector.DETECTOR_ID,
            resource_type=ElasticIpDetector.RESOURCE_TYPE,
            display_id=eid,
            region=region,
            size_label="N/A",
            age_days=0,  # DescribeAddresses gives no age, as in the real detector.
            evidence=ElasticIpDetector.build_evidence(
                region, eid, f"203.0.113.{int(eid[-2:])}", "vpc"
            ),
            monthly_cost_usd=cost,
            exorcism_plan=ElasticIpDetector.exorcism(eid, region, cost=cost),
        ))
    return out


def _stopped_instance_findings() -> list[Finding]:
    out = []
    for iid, region, age, volumes in STOPPED_INSTANCES:
        sizes = [float(sz) for _, sz, _, _ in volumes]
        types = [vt for _, _, vt, _ in volumes]
        volume_ids = [vid for vid, _, _, _ in volumes]
        kept_ids = [vid for vid, _, _, dot in volumes if not dot]
        cost = StoppedInstanceDetector.monthly_cost(sizes, types, region)
        total = int(sum(sizes))
        out.append(Finding(
            detector_id=StoppedInstanceDetector.DETECTOR_ID,
            resource_type=StoppedInstanceDetector.RESOURCE_TYPE,
            display_id=iid,
            region=region,
            size_label=f"{total} GiB",
            age_days=age,
            evidence=StoppedInstanceDetector.build_evidence(
                region, sizes, types, age, True, len(kept_ids)
            ),
            monthly_cost_usd=cost,
            exorcism_plan=StoppedInstanceDetector.exorcism(
                iid,
                region,
                cost=cost,
                volume_ids=volume_ids,
                keep_volume_ids=kept_ids,
                redact=_REDACT,
            ),
        ))
    return out


def _snapshot_findings() -> list[Finding]:
    out = []
    for sid, region, size, age, source in SNAPSHOTS:
        cost = OrphanSnapshotDetector.monthly_cost(size, region)
        out.append(Finding(
            detector_id=OrphanSnapshotDetector.DETECTOR_ID,
            resource_type=OrphanSnapshotDetector.RESOURCE_TYPE,
            display_id=sid,
            region=region,
            size_label=f"{size} GiB",
            age_days=age,
            evidence=OrphanSnapshotDetector.build_evidence(region, age, size, source),
            monthly_cost_usd=cost,
            exorcism_plan=OrphanSnapshotDetector.exorcism(sid, region, cost=cost),
        ))
    return out


def _load_balancer_findings() -> list[Finding]:
    out = []
    for lid, region, lb_type, tgs, states in LOAD_BALANCERS:
        cost = LoadBalancerDetector.monthly_cost(lb_type, region)
        is_classic = lb_type == "clb"
        if is_classic:
            evidence = LoadBalancerDetector.build_clb_evidence(region, 0)
        else:
            evidence = LoadBalancerDetector.build_elbv2_evidence(
                region, lb_type, tgs, "active", states
            )
        out.append(Finding(
            detector_id=LoadBalancerDetector.DETECTOR_ID,
            resource_type=CLB_RESOURCE_TYPE if is_classic else LoadBalancerDetector.RESOURCE_TYPE,
            display_id=lid,
            region=region,
            size_label="N/A",
            age_days=0,  # The API gives no reliable idle age, as in the real detector.
            evidence=evidence,
            monthly_cost_usd=cost,
            exorcism_plan=LoadBalancerDetector.exorcism(
                lid, region, cost=cost, lb_type=lb_type, use_elbv2=not is_classic
            ),
        ))
    return out


def _nat_findings() -> list[Finding]:
    out = []
    for nid, region, bytes_out in NAT_GATEWAYS:
        cost = NatGatewayDetector.monthly_cost(region)
        out.append(Finding(
            detector_id=NatGatewayDetector.DETECTOR_ID,
            resource_type=NatGatewayDetector.RESOURCE_TYPE,
            display_id=nid,
            region=region,
            size_label="N/A",
            age_days=0,  # The API gives no reliable idle age, as in the real detector.
            evidence=NatGatewayDetector.build_evidence(region, "available", bytes_out),
            monthly_cost_usd=cost,
            exorcism_plan=NatGatewayDetector.exorcism(
                nid, region, cost=cost, allocation_ids=[nid.replace("nat-", "eipalloc-")]
            ),
        ))
    return out


def create_demo_findings() -> list[Finding]:
    """Create the 19 demo findings across all six detector types, sorted by display_id number."""
    findings = (
        _ebs_findings()
        + _eip_findings()
        + _stopped_instance_findings()
        + _snapshot_findings()
        + _load_balancer_findings()
        + _nat_findings()
    )
    return sorted(findings, key=lambda f: f.display_id[-4:])


def main() -> None:
    """Generate and write the demo report."""

    findings = create_demo_findings()
    print(f"[ok] Generated {len(findings)} demo findings", file=sys.stderr)

    # Apply coroner (rule-based) to all findings
    coroner = RuleBasedCoroner()
    for finding in findings:
        finding.coroner = coroner.explain(finding)

    regions_scanned = sorted(set(f.region for f in findings))

    builder = ReportBuilder(
        findings=findings,
        regions_scanned=regions_scanned,
        regions_skipped=[],
        coroner=coroner,  # Already applied, but flag as enabled
        redacted=_REDACT,
    )
    builder.validate()

    total_cost = sum(f.monthly_cost_usd for f in findings)

    report_path = Path(__file__).parent.parent.parent / "web" / "public" / "demo" / "report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    builder.write(report_path)

    print(f"  Findings: {len(findings)}", file=sys.stderr)
    print(f"  Regions: {len(regions_scanned)}", file=sys.stderr)
    print(f"  Total monthly cost: ${total_cost:.2f}", file=sys.stderr)


if __name__ == "__main__":
    main()
