"""ZombieScope CLI entry point."""

import argparse
import logging
import sys
from pathlib import Path
from typing import Any

import boto3
from botocore.exceptions import ClientError
from zombiescope.detectors.ebs_unattached import EbsUnattachedDetector
from zombiescope.detectors.elastic_ip import ElasticIpDetector
from zombiescope.detectors.stopped_instance import StoppedInstanceDetector
from zombiescope.detectors.orphan_snapshot import OrphanSnapshotDetector
from zombiescope.detectors.load_balancer import LoadBalancerDetector
from zombiescope.detectors.nat_gateway import NatGatewayDetector
from zombiescope.scan import (
    CREDENTIAL_ERRORS,
    CREDENTIALS_MESSAGE,
    _CREDENTIAL_FAILURE_CODES,
    scan_all,
)
from zombiescope.retry import aws_call
from zombiescope.report import ReportBuilder
from zombiescope.coroner.rule_based import RuleBasedCoroner

# Set up logging
logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s: %(message)s",
)
logger = logging.getLogger(__name__)

# All six detectors in order
DETECTORS = [
    EbsUnattachedDetector(),
    ElasticIpDetector(),
    StoppedInstanceDetector(),
    OrphanSnapshotDetector(),
    LoadBalancerDetector(),
    NatGatewayDetector(),
]

NO_REDACT_WARNING = (
    "Warning: --no-redact: the report contains real resource IDs and ARNs with "
    "the account number; do not share it."
)


def _discover_regions() -> list[str]:
    """Discover all enabled regions using EC2 DescribeRegions.

    Returns:
        List of region codes that are enabled (opt-in-not-required or opted-in).
    """
    try:
        ec2 = boto3.client("ec2", region_name="us-east-1")
        response = aws_call(
            ec2.describe_regions,
            Filters=[
                {
                    "Name": "opt-in-status",
                    "Values": ["opt-in-not-required", "opted-in"],
                }
            ]
        )
        return sorted([r["RegionName"] for r in response["Regions"]])
    except Exception as exc:
        # Log only the error code and operation: the message can contain the
        # caller's identity (for example an ARN).
        response = getattr(exc, "response", None)
        if isinstance(response, dict):
            code = response.get("Error", {}).get("Code", "Unknown")
            operation = getattr(exc, "operation_name", None) or "DescribeRegions"
        else:
            code = type(exc).__name__
            operation = "DescribeRegions"
        logger.error(
            "Failed to discover regions: error code %s (operation %s)", code, operation
        )
        raise


def _parse_regions(value: str) -> list[str]:
    """Split a comma-separated region list; strip spaces, drop empty names and
    duplicates (the first occurrence keeps its place)."""
    names = (part.strip() for part in value.split(","))
    return list(dict.fromkeys(r for r in names if r))


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="zombiescope",
        description="Find undead AWS resources (zombies) and estimate their monthly cost.",
    )
    sub = parser.add_subparsers(dest="command")

    scan_parser = sub.add_parser("scan", help="Scan AWS account for zombie resources.")
    scan_parser.add_argument(
        "--regions",
        default="all",
        help="Comma-separated region names or 'all' (default: all).",
    )
    scan_parser.add_argument(
        "--out",
        default="report.json",
        help="Output file path (default: report.json).",
    )
    scan_parser.add_argument(
        "--coroner",
        action="store_true",
        default=False,
        help="Attach rule-based coroner notes to each finding.",
    )
    redact_group = scan_parser.add_mutually_exclusive_group()
    redact_group.add_argument(
        "--redact",
        dest="redact",
        action="store_true",
        default=True,
        help="Hash resource IDs in the report (default: on).",
    )
    redact_group.add_argument(
        "--no-redact",
        dest="redact",
        action="store_false",
        help="Use raw resource IDs in the report.",
    )

    args = parser.parse_args()

    if args.command is None:
        parser.print_help()
        sys.exit(0)

    if args.command == "scan":
        _run_scan(args)


def _run_scan(args: argparse.Namespace) -> None:
    """Orchestrate a scan run per the design spec (R01, R02, R14, R16, R19)."""
    try:
        if not args.redact:
            print(NO_REDACT_WARNING, file=sys.stderr)
        # Determine regions to scan
        if args.regions.lower() == "all":
            logger.info("Discovering enabled regions...")
            try:
                regions = _discover_regions()
            except ClientError as exc:
                code = exc.response.get("Error", {}).get("Code", "")
                if code in _CREDENTIAL_FAILURE_CODES:
                    print(CREDENTIALS_MESSAGE, file=sys.stderr)
                    sys.exit(1)
                raise
        else:
            regions = _parse_regions(args.regions)
            if not regions:
                print("No region names given in --regions.", file=sys.stderr)
                sys.exit(1)
        
        logger.info(f"Scanning {len(regions)} region(s): {', '.join(regions)}")

        # Run the scan
        scan_result = scan_all(regions, DETECTORS, redact=args.redact)

        # Optionally apply coroner
        coroner = None
        if args.coroner:
            coroner = RuleBasedCoroner()
            logger.info("Rule-based coroner enabled.")

        # Build and validate report
        builder = ReportBuilder(
            findings=scan_result.findings,
            regions_scanned=scan_result.regions_scanned,
            regions_skipped=scan_result.regions_skipped,
            coroner=coroner,
            redacted=args.redact,
            detectors_failed=scan_result.detectors_failed,
            scanned_at=scan_result.scanned_at or None,
        )
        builder.validate()

        # Write report
        out_path = Path(args.out)
        builder.write(out_path)

        # Print summary to stdout (output file path is printed by builder.write)
        print(f"Scan complete.", file=sys.stderr)
        print(
            f"  Zombies found: {len(scan_result.findings)}",
            file=sys.stderr,
        )
        total_cost = sum(f.monthly_cost_usd for f in scan_result.findings)
        print(
            f"  Estimated monthly total: ${total_cost:.2f}",
            file=sys.stderr,
        )
        print(
            f"  Regions scanned: {len(scan_result.regions_scanned)}",
            file=sys.stderr,
        )
        if scan_result.regions_skipped:
            print(
                f"  Regions skipped (not scanned): {len(scan_result.regions_skipped)}",
                file=sys.stderr,
            )
            for s in scan_result.regions_skipped:
                print(f"    {s['region']}: {s['reason']}", file=sys.stderr)
        if scan_result.detectors_failed:
            print(
                f"  Checks failed (zombies of that type may be missing): "
                f"{len(scan_result.detectors_failed)}",
                file=sys.stderr,
            )
            for d in scan_result.detectors_failed:
                print(
                    f"    {d['region']}, {d['detector_id']}: {d['reason']}",
                    file=sys.stderr,
                )
        if not scan_result.regions_scanned:
            print(
                "  Nothing was scanned: every region was skipped. "
                "The report has no findings because no region could be read. "
                "Exit code 1.",
                file=sys.stderr,
            )
            sys.exit(1)

        sys.exit(0)

    except CREDENTIAL_ERRORS:
        print(CREDENTIALS_MESSAGE, file=sys.stderr)
        sys.exit(1)
    except Exception as exc:
        # Log only the exception class (plus error code and operation for a
        # botocore ClientError): the message can hold an ARN or account ID.
        response = getattr(exc, "response", None)
        if isinstance(response, dict):
            code = response.get("Error", {}).get("Code", "Unknown")
            operation = getattr(exc, "operation_name", None) or "unknown"
            logger.error(
                "Fatal error: %s (error code %s, operation %s)",
                type(exc).__name__,
                code,
                operation,
            )
        else:
            logger.error("Fatal error: %s", type(exc).__name__)
        sys.exit(1)


if __name__ == "__main__":
    main()
