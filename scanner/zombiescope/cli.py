"""ZombieScope CLI entry point (stub – implemented in T18)."""

import argparse
import sys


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
    """Orchestrate a scan run (full implementation in T18)."""
    # Stub: will be wired up in T18 once scan.py and report.py exist.
    print("scan command not yet fully implemented – see T18", file=sys.stderr)
    sys.exit(1)


if __name__ == "__main__":
    main()
