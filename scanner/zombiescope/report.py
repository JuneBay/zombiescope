"""
Report builder and schema validation.

ReportBuilder assembles the complete report, validates against the JSON schema,
and writes it to disk. It optionally applies the coroner to each finding.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import jsonschema

from zombiescope.detectors.base import Finding

# Get the package version
from . import __version__

from zombiescope.resources import load_report_schema

# 1.1.0 added the optional meta.detectors_failed field. The viewer still
# accepts 1.0.0 reports.
SCHEMA_VERSION = "1.1.0"


def _load_schema() -> dict[str, Any]:
    """Load and return the JSON schema bundled with the package."""
    return load_report_schema()


def _validate_against_schema(report: dict[str, Any]) -> None:
    """Validate *report* against the schema; raise if invalid."""
    schema = _load_schema()
    jsonschema.validate(report, schema)


def _run_coroner_on_finding(finding: Finding, coroner: Any) -> dict[str, Any]:
    """Apply the coroner to a single finding and return the coroner object."""
    if coroner is None:
        return None
    return coroner.explain(finding)


class ReportBuilder:
    """Builds and validates the final report JSON."""

    def __init__(
        self,
        findings: list[Finding],
        regions_scanned: list[str],
        regions_skipped: list[dict[str, str]],
        coroner: Any | None = None,
        redacted: bool = True,
        detectors_failed: list[dict[str, str]] | None = None,
        scanned_at: str | None = None,
    ):
        """Initialize with scan results.

        Args:
            findings:        All findings from scan_all().
            regions_scanned: List of successfully scanned region codes.
            regions_skipped: List of {region, reason} for failed regions.
            coroner:         Optional coroner instance with explain(finding) -> dict.
            redacted:        Whether resource IDs were hashed (--redact flag).
            scanned_at:      Scan start time (ScanResult.scanned_at). When
                             omitted, the time of the first build() is used.
        """
        self.findings = findings
        self.regions_scanned = regions_scanned
        self.regions_skipped = regions_skipped
        self.coroner = coroner
        self.redacted = redacted
        self.detectors_failed = detectors_failed or []
        self.scanned_at = scanned_at or datetime.now(timezone.utc).isoformat(
            timespec="seconds"
        )

    def build(self) -> dict[str, Any]:
        """Build the complete report object ready for JSON serialization.

        This method does NOT validate or write the file; call validate() and
        write() separately.

        Returns:
            A dict with schema_version, meta, and findings.
        """
        # Build findings list (with optional coroner)
        findings_data = []
        for f in self.findings:
            finding_dict = f.__dict__.copy()
            if self.coroner and finding_dict.get("coroner") is None:
                # Apply coroner if enabled and not already applied
                finding_dict["coroner"] = _run_coroner_on_finding(f, self.coroner)
            findings_data.append(finding_dict)

        # Build meta object
        meta = {
            "scanned_at": self.scanned_at,
            "scanner_version": __version__,
            "regions_scanned": sorted(self.regions_scanned),
            "regions_skipped": sorted(self.regions_skipped, key=lambda x: x["region"]),
            "coroner_enabled": self.coroner is not None,
            "redacted": self.redacted,
        }
        # Optional field: present only when a detector failed.
        if self.detectors_failed:
            meta["detectors_failed"] = sorted(
                self.detectors_failed,
                key=lambda x: (x["region"], x["detector_id"]),
            )

        return {
            "schema_version": SCHEMA_VERSION,
            "meta": meta,
            "findings": findings_data,
        }

    def validate(self) -> None:
        """Validate the built report against the JSON schema.

        Raises:
            jsonschema.ValidationError: if the report doesn't match the schema.
            SystemExit: with exit code 1 if validation fails.
        """
        try:
            report = self.build()
            _validate_against_schema(report)
        except jsonschema.ValidationError as exc:
            print(
                f"Validation error: {exc.message}",
                file=sys.stderr,
            )
            print(
                f"Path: {' -> '.join(str(p) for p in exc.path)}",
                file=sys.stderr,
            )
            sys.exit(1)
        except Exception as exc:
            print(
                f"Unexpected validation error: {exc}",
                file=sys.stderr,
            )
            sys.exit(1)

    def write(self, out_path: Path) -> None:
        """Validate and write the report to *out_path*.

        If validation fails, the file is NOT written and the program exits
        with code 1.

        Args:
            out_path: Destination file path.
        """
        # Validate first (aborts on failure)
        self.validate()

        # Write JSON
        report = self.build()
        out_path.write_text(json.dumps(report, indent=2, default=str))
        print(str(out_path.resolve()))


__all__ = ["ReportBuilder"]