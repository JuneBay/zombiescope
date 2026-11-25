"""
Scan orchestration module.

scan_region(session, region, detectors) -> (findings, regions_skipped)
scan_all(regions, detectors, max_workers=5) -> ScanResult

Each worker gets its own boto3 Session. Errors per region are caught
and recorded in regions_skipped instead of crashing the scan.
"""

from __future__ import annotations

import logging
import inspect
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Any

import boto3
from botocore.exceptions import (
    ClientError,
    NoCredentialsError,
    EndpointResolutionError,
)

from zombiescope.detectors.base import BaseDetector, Finding

logger = logging.getLogger(__name__)


@dataclass
class ScanResult:
    """Result of a full multi-region scan."""

    findings: list[Finding]
    """All findings collected across all scanned regions."""

    regions_scanned: list[str]
    """List of region codes that completed successfully."""

    regions_skipped: list[dict[str, str]]
    """List of {region, reason} for regions that failed."""

    def to_dict(self) -> dict[str, Any]:
        """Convert to a structure suitable for JSON serialization."""
        return {
            "findings": [f.__dict__ for f in self.findings],
            "regions_scanned": self.regions_scanned,
            "regions_skipped": self.regions_skipped,
        }


def _call_detect(
    detector: BaseDetector, session: boto3.Session, region: str, redact: bool
) -> list[Finding]:
    """Call detector.detect, passing ``redact`` when the detector accepts it."""
    params = inspect.signature(detector.detect).parameters
    if "redact" in params:
        return detector.detect(session, region, redact=redact)
    return detector.detect(session, region)


def scan_region(
    session: boto3.Session,
    region: str,
    detectors: list[BaseDetector],
    redact: bool = True,
) -> tuple[list[Finding], dict | None]:
    """Scan *region* with all *detectors* and return findings.

    Args:
        session: A boto3 Session scoped to this region.
        region:  AWS region code, e.g. "us-east-1".
        detectors: List of detector instances to run.

    Returns:
        A tuple (findings_list, skipped_entry or None).
        - findings_list is a list of Finding objects (may be partial if some
          detectors failed).
        - skipped_entry is None if scan succeeded, or a dict {"region": ..., "reason": ...}
          if the entire region should be skipped due to a fatal error.

    Errors:
        Fatal errors (no credentials, endpoint unreachable) cause the entire
        region to be skipped. Per-detector errors are logged and that detector
        is skipped, but other detectors' findings are retained.
    """
    findings: list[Finding] = []
    skipped: dict[str, str] | None = None

    for detector in detectors:
        try:
            detector_findings = _call_detect(detector, session, region, redact)
            findings.extend(detector_findings)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code in ("AccessDenied", "AuthFailure"):
                # Fatal: no access to this region at all
                reason = "access denied"
                skipped = {"region": region, "reason": reason}
                logger.warning("Region %s skipped: %s", region, reason)
                return findings, skipped
            else:
                # Non-fatal: just this detector failed; log and continue
                logger.warning(
                    "Region %s, detector %s skipped: ClientError %s",
                    region,
                    detector.DETECTOR_ID,
                    code,
                )
        except EndpointResolutionError as exc:
            # Fatal: region endpoint unreachable
            reason = "endpoint unreachable"
            skipped = {"region": region, "reason": reason}
            logger.warning("Region %s skipped: %s", region, reason)
            return findings, skipped
        except NoCredentialsError as exc:
            # Fatal: credentials completely missing; propagate as fatal
            raise
        except Exception as exc:
            # Non-fatal: just this detector failed; log and continue
            logger.warning(
                "Region %s, detector %s skipped: %s: %s",
                region,
                detector.DETECTOR_ID,
                type(exc).__name__,
                exc,
            )

    return findings, skipped


def scan_all(
    regions: list[str],
    detectors: list[BaseDetector],
    max_workers: int = 5,
    redact: bool = True,
) -> ScanResult:
    """Scan multiple regions concurrently and aggregate results.

    Args:
        regions:     List of region codes to scan.
        detectors:   List of detector instances to run in each region.
        max_workers: Maximum concurrent workers (default 5, per design spec).

    Returns:
        A ScanResult with aggregated findings, scanned regions, and skipped regions.
        Each worker creates its own boto3 Session to avoid shared state.
    """
    findings: list[Finding] = []
    regions_scanned: list[str] = []
    regions_skipped: list[dict[str, str]] = []

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_to_region: dict[Any, str] = {}

        # Submit one job per region
        for region in regions:
            # Each worker gets its own Session to avoid thread-safety issues
            session = boto3.Session(region_name=region)
            future = executor.submit(scan_region, session, region, detectors, redact)
            future_to_region[future] = region

        # Collect results as they complete
        for future in as_completed(future_to_region):
            region = future_to_region[future]
            try:
                region_findings, skipped = future.result()
                findings.extend(region_findings)
                if skipped:
                    regions_skipped.append(skipped)
                else:
                    regions_scanned.append(region)
            except NoCredentialsError:
                # Fatal error – credentials completely missing
                # This should be handled at a higher level, but we can record it
                regions_skipped.append({
                    "region": "unknown",
                    "reason": "No AWS credentials found. Configure via environment variables or ~/.aws/credentials.",
                })
                # Re-raise to signal the fatal error
                raise

    return ScanResult(
        findings=findings,
        regions_scanned=regions_scanned,
        regions_skipped=regions_skipped,
    )


__all__ = ["ScanResult", "scan_region", "scan_all"]