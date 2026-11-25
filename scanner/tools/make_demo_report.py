#!/usr/bin/env python3
"""
Generate a synthetic demo report (web/public/demo/report.json).

This script creates realistic demo findings using the real cost functions and
rule-based coroner, so all numbers are consistent with the code. All resource
IDs use the demo pattern (vol-demo0001, etc.). No real account data.

The output is written through ReportBuilder and validates against the schema.
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Add scanner to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from zombiescope.detectors.base import Finding
from zombiescope.report import ReportBuilder
from zombiescope.coroner.rule_based import RuleBasedCoroner


def create_demo_findings() -> list[Finding]:
    """Create a realistic set of demo findings across all six detector types and regions."""
    findings = []

    # ────────────────────────────────────────────────────────────────────
    # EBS unattached: ~3 findings across different sizes and regions
    # ────────────────────────────────────────────────────────────────────
    
    from zombiescope.detectors.ebs_unattached import EbsUnattachedDetector
    ebs_detector = EbsUnattachedDetector()
    
    # Large unused volume in us-east-1
    findings.append(Finding(
        detector_id="ebs_unattached",
        resource_type="AWS::EC2::Volume",
        display_id="vol-demo0001",
        region="us-east-1",
        size_label="500 GiB",
        age_days=143,
        evidence=[
            "Volume is in available state",
            "Type: gp3",
            "Created 143 days ago",
        ],
        monthly_cost_usd=40.00,
        exorcism_plan=ebs_detector.exorcism("vol-demo0001", "us-east-1", cost=40.00, volume_type="gp3"),
    ))

    # Medium volume in eu-west-1
    findings.append(Finding(
        detector_id="ebs_unattached",
        resource_type="AWS::EC2::Volume",
        display_id="vol-demo0002",
        region="eu-west-1",
        size_label="200 GiB",
        age_days=87,
        evidence=[
            "Volume is in available state",
            "Type: io1",
            "Created 87 days ago",
        ],
        monthly_cost_usd=27.60,
        exorcism_plan=ebs_detector.exorcism("vol-demo0002", "eu-west-1", cost=27.60, volume_type="io1"),
    ))

    # Small volume in ap-northeast-2
    findings.append(Finding(
        detector_id="ebs_unattached",
        resource_type="AWS::EC2::Volume",
        display_id="vol-demo0003",
        region="ap-northeast-2",
        size_label="50 GiB",
        age_days=45,
        evidence=[
            "Volume is in available state",
            "Type: gp2",
            "Created 45 days ago",
        ],
        monthly_cost_usd=5.50,
        exorcism_plan=ebs_detector.exorcism("vol-demo0003", "ap-northeast-2", cost=5.50, volume_type="gp2"),
    ))

    # ────────────────────────────────────────────────────────────────────
    # Elastic IPs: ~2 findings
    # ────────────────────────────────────────────────────────────────────

    from zombiescope.detectors.elastic_ip import ElasticIpDetector
    eip_detector = ElasticIpDetector()

    findings.append(Finding(
        detector_id="elastic_ip",
        resource_type="AWS::EC2::EIP",
        display_id="eip-demo0004",
        region="us-east-1",
        size_label="N/A",
        age_days=60,
        evidence=[
            "Not associated with any instance",
            "Domain: vpc",
            "Allocated 60 days ago",
        ],
        monthly_cost_usd=3.65,
        exorcism_plan=eip_detector.exorcism("eip-demo0004", "us-east-1", cost=3.65),
    ))

    findings.append(Finding(
        detector_id="elastic_ip",
        resource_type="AWS::EC2::EIP",
        display_id="eip-demo0005",
        region="eu-west-1",
        size_label="N/A",
        age_days=120,
        evidence=[
            "Not associated with any instance",
            "Domain: vpc",
            "Allocated 120 days ago",
        ],
        monthly_cost_usd=4.01,
        exorcism_plan=eip_detector.exorcism("eip-demo0005", "eu-west-1", cost=4.01),
    ))

    # ────────────────────────────────────────────────────────────────────
    # Stopped instances: ~2 findings (with EBS storage)
    # ────────────────────────────────────────────────────────────────────

    from zombiescope.detectors.stopped_instance import StoppedInstanceDetector
    si_detector = StoppedInstanceDetector()

    findings.append(Finding(
        detector_id="stopped_instance",
        resource_type="AWS::EC2::Instance",
        display_id="i-demo0006",
        region="us-west-2",
        size_label="300 GiB",
        age_days=75,
        evidence=[
            "Instance is in stopped state",
            "Contains 2 attached EBS volumes",
            "Total storage: 300 GiB (gp3)",
            "Last stopped 75 days ago",
        ],
        monthly_cost_usd=24.00,
        exorcism_plan=si_detector.exorcism("i-demo0006", "us-west-2", volumes=2, total_storage="300 GiB", cost=24.00),
    ))

    findings.append(Finding(
        detector_id="stopped_instance",
        resource_type="AWS::EC2::Instance",
        display_id="i-demo0007",
        region="ap-northeast-2",
        size_label="100 GiB",
        age_days=30,
        evidence=[
            "Instance is in stopped state",
            "Contains 1 attached EBS volume",
            "Total storage: 100 GiB (gp2)",
            "Last stopped 30 days ago",
        ],
        monthly_cost_usd=11.00,
        exorcism_plan=si_detector.exorcism("i-demo0007", "ap-northeast-2", volumes=1, total_storage="100 GiB", cost=11.00),
    ))

    # ────────────────────────────────────────────────────────────────────
    # Orphan snapshots: ~2 findings
    # ────────────────────────────────────────────────────────────────────

    from zombiescope.detectors.orphan_snapshot import OrphanSnapshotDetector
    snap_detector = OrphanSnapshotDetector()

    findings.append(Finding(
        detector_id="orphan_snapshot",
        resource_type="AWS::EC2::Snapshot",
        display_id="snap-demo0008",
        region="us-east-1",
        size_label="150 GiB",
        age_days=180,
        evidence=[
            "Snapshot is orphaned (source volume does not exist)",
            "Not referenced by any AMI",
            "Created 180 days ago",
        ],
        monthly_cost_usd=1.50,
        exorcism_plan=snap_detector.exorcism("snap-demo0008", "us-east-1", cost=1.50),
    ))

    findings.append(Finding(
        detector_id="orphan_snapshot",
        resource_type="AWS::EC2::Snapshot",
        display_id="snap-demo0009",
        region="eu-west-1",
        size_label="80 GiB",
        age_days=95,
        evidence=[
            "Snapshot is orphaned (source volume does not exist)",
            "Not referenced by any AMI",
            "Created 95 days ago",
        ],
        monthly_cost_usd=0.88,
        exorcism_plan=snap_detector.exorcism("snap-demo0009", "eu-west-1", cost=0.88),
    ))

    # ────────────────────────────────────────────────────────────────────
    # Load balancers: ~3 findings (ALB, NLB, CLB)
    # ────────────────────────────────────────────────────────────────────

    from zombiescope.detectors.load_balancer import LoadBalancerDetector
    lb_detector = LoadBalancerDetector()

    findings.append(Finding(
        detector_id="load_balancer",
        resource_type="AWS::ElasticLoadBalancingV2::LoadBalancer",
        display_id="alb-demo0010",
        region="us-east-1",
        size_label="N/A",
        age_days=120,
        evidence=[
            "Application Load Balancer",
            "Type: ALB",
            "No healthy targets (0 registered instances)",
            "0 target groups with healthy targets",
        ],
        monthly_cost_usd=16.50,
        exorcism_plan=lb_detector.exorcism("alb-demo0010", "us-east-1", lb_type="application", cost=16.50),
    ))

    findings.append(Finding(
        detector_id="load_balancer",
        resource_type="AWS::ElasticLoadBalancingV2::LoadBalancer",
        display_id="nlb-demo0011",
        region="eu-west-1",
        size_label="N/A",
        age_days=60,
        evidence=[
            "Network Load Balancer",
            "Type: NLB",
            "No healthy targets (0 registered instances)",
            "2 target groups with 0 healthy targets",
        ],
        monthly_cost_usd=16.50,
        exorcism_plan=lb_detector.exorcism("nlb-demo0011", "eu-west-1", lb_type="network", cost=16.50),
    ))

    findings.append(Finding(
        detector_id="load_balancer",
        resource_type="AWS::ElasticLoadBalancing::LoadBalancer",
        display_id="clb-demo0012",
        region="us-west-2",
        size_label="N/A",
        age_days=45,
        evidence=[
            "Classic Load Balancer",
            "Type: CLB",
            "No instances in service (0/0 healthy)",
        ],
        monthly_cost_usd=18.00,
        exorcism_plan=lb_detector.exorcism("clb-demo0012", "us-west-2", lb_type="classic", cost=18.00),
    ))

    # ────────────────────────────────────────────────────────────────────
    # NAT gateways: ~2 findings
    # ────────────────────────────────────────────────────────────────────

    from zombiescope.detectors.nat_gateway import NatGatewayDetector
    nat_detector = NatGatewayDetector()

    findings.append(Finding(
        detector_id="nat_gateway",
        resource_type="AWS::EC2::NatGateway",
        display_id="nat-demo0013",
        region="us-east-1",
        size_label="N/A",
        age_days=35,
        evidence=[
            "State: available",
            "Total bytes out (14 days): 512 KiB",
            "Observation window: 14 days",
        ],
        monthly_cost_usd=32.85,
        exorcism_plan=nat_detector.exorcism("nat-demo0013", "us-east-1", cost=32.85),
    ))

    findings.append(Finding(
        detector_id="nat_gateway",
        resource_type="AWS::EC2::NatGateway",
        display_id="nat-demo0014",
        region="ap-northeast-2",
        size_label="N/A",
        age_days=88,
        evidence=[
            "State: available",
            "Total bytes out (14 days): 204800 bytes (< 1 MB)",
            "Observation window: 14 days",
        ],
        monthly_cost_usd=36.14,
        exorcism_plan=nat_detector.exorcism("nat-demo0014", "ap-northeast-2", cost=36.14),
    ))

    # ────────────────────────────────────────────────────────────────────
    # Additional findings to round out the demo and add 5th region
    # ────────────────────────────────────────────────────────────────────

    # Extra EBS in us-west-2
    findings.append(Finding(
        detector_id="ebs_unattached",
        resource_type="AWS::EC2::Volume",
        display_id="vol-demo0015",
        region="us-west-2",
        size_label="1000 GiB",
        age_days=200,
        evidence=[
            "Volume is in available state",
            "Type: st1 (throughput-optimized)",
            "Created 200 days ago",
        ],
        monthly_cost_usd=45.00,
        exorcism_plan=ebs_detector.exorcism("vol-demo0015", "us-west-2", cost=45.00, volume_type="st1"),
    ))

    # Extra EIP in us-west-2
    findings.append(Finding(
        detector_id="elastic_ip",
        resource_type="AWS::EC2::EIP",
        display_id="eip-demo0016",
        region="us-west-2",
        size_label="N/A",
        age_days=180,
        evidence=[
            "Not associated with any instance",
            "Domain: vpc",
            "Allocated 180 days ago",
        ],
        monthly_cost_usd=4.01,
        exorcism_plan=eip_detector.exorcism("eip-demo0016", "us-west-2", cost=4.01),
    ))

    # Extra snapshot in us-west-2
    findings.append(Finding(
        detector_id="orphan_snapshot",
        resource_type="AWS::EC2::Snapshot",
        display_id="snap-demo0017",
        region="us-west-2",
        size_label="250 GiB",
        age_days=110,
        evidence=[
            "Snapshot is orphaned (source volume does not exist)",
            "Not referenced by any AMI",
            "Created 110 days ago",
        ],
        monthly_cost_usd=2.88,
        exorcism_plan=snap_detector.exorcism("snap-demo0017", "us-west-2", cost=2.88),
    ))

    # Extra LB in ap-northeast-2
    findings.append(Finding(
        detector_id="load_balancer",
        resource_type="AWS::ElasticLoadBalancingV2::LoadBalancer",
        display_id="alb-demo0018",
        region="ap-northeast-2",
        size_label="N/A",
        age_days=50,
        evidence=[
            "Application Load Balancer",
            "Type: ALB",
            "No healthy targets (0 registered instances)",
            "1 target group with 0 healthy targets",
        ],
        monthly_cost_usd=18.15,
        exorcism_plan=lb_detector.exorcism("alb-demo0018", "ap-northeast-2", lb_type="application", cost=18.15),
    ))

    # Add 5th region: sa-east-1 with one EBS volume
    findings.append(Finding(
        detector_id="ebs_unattached",
        resource_type="AWS::EC2::Volume",
        display_id="vol-demo0019",
        region="sa-east-1",
        size_label="75 GiB",
        age_days=60,
        evidence=[
            "Volume is in available state",
            "Type: gp3",
            "Created 60 days ago",
        ],
        monthly_cost_usd=6.00,
        exorcism_plan=ebs_detector.exorcism("vol-demo0019", "sa-east-1", cost=6.00, volume_type="gp3"),
    ))

    return findings


def main():
    """Generate and write the demo report."""
    
    # Create findings (with exorcism plans already populated)
    findings = create_demo_findings()
    print(f"[✓] Generated {len(findings)} demo findings", file=sys.stderr)

    # Apply coroner (rule-based) to all findings
    coroner = RuleBasedCoroner()
    for finding in findings:
        try:
            finding.coroner = coroner.explain(finding)
        except Exception as e:
            print(f"[!] Failed to apply coroner to {finding.detector_id}: {e}", file=sys.stderr)
            sys.exit(1)

    print(f"[✓] Applied rule-based coroner to all findings", file=sys.stderr)

    # Get unique regions
    regions_scanned = sorted(set(f.region for f in findings))
    print(f"[✓] Regions: {', '.join(regions_scanned)}", file=sys.stderr)

    # Build and validate report
    builder = ReportBuilder(
        findings=findings,
        regions_scanned=regions_scanned,
        regions_skipped=[],
        coroner=coroner,  # Already applied, but flag as enabled
        redacted=False,  # demo IDs are fake, not hashes
    )

    try:
        builder.validate()
    except Exception as e:
        print(f"[!] Validation failed: {e}", file=sys.stderr)
        sys.exit(1)

    print(f"[✓] Report validated against schema", file=sys.stderr)

    # Calculate total monthly cost
    total_cost = sum(f.monthly_cost_usd for f in findings)
    print(f"[✓] Total estimated monthly cost: ${total_cost:.2f}", file=sys.stderr)

    # Write report
    report_path = Path(__file__).parent.parent.parent / "web" / "public" / "demo" / "report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        builder.write(report_path)
        print(f"[✓] Written to {report_path}", file=sys.stderr)
    except Exception as e:
        print(f"[!] Write failed: {e}", file=sys.stderr)
        sys.exit(1)

    print(f"\n[SUCCESS] Demo report created: {report_path}", file=sys.stderr)
    print(f"  Findings: {len(findings)}", file=sys.stderr)
    print(f"  Regions: {len(regions_scanned)}", file=sys.stderr)
    print(f"  Total monthly cost: ${total_cost:.2f}", file=sys.stderr)


if __name__ == "__main__":
    main()
