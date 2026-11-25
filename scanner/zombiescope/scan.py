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
from dataclasses import dataclass, field
from typing import Any

import boto3
from botocore.exceptions import (
    ClientError,
    ConnectionError as BotocoreConnectionError,
    NoCredentialsError,
    EndpointResolutionError,
    ReadTimeoutError,
)

from zombiescope.detectors.base import BaseDetector, Finding
from zombiescope.retry import THROTTLE_CODES

logger = logging.getLogger(__name__)

# Error codes that mean "this region cannot be scanned with these credentials".
_ACCESS_DENIED_CODES: frozenset[str] = frozenset(
    {"AccessDenied", "AccessDeniedException", "UnauthorizedOperation"}
)
_AUTH_FAILURE_CODES: frozenset[str] = frozenset(
    {
        "AuthFailure",
        "InvalidClientTokenId",
        "UnrecognizedClientException",
        "SignatureDoesNotMatch",
        "ExpiredToken",
        "ExpiredTokenException",
    }
)
_OPT_IN_CODES: frozenset[str] = frozenset({"OptInRequired"})


def region_skip_reason_for_code(code: str) -> str | None:
    """Return the "region skipped" reason for an AWS error code, or None.

    None means the error affects only one detector, not the whole region.
    Throttling codes reach here only after the retry helper gave up.
    """
    if code in _ACCESS_DENIED_CODES:
        return f"access denied ({code})"
    if code in _AUTH_FAILURE_CODES:
        return f"authentication failed ({code})"
    if code in _OPT_IN_CODES:
        return f"region not enabled for this account ({code})"
    if code in THROTTLE_CODES:
        return f"throttled by AWS after retries ({code})"
    return None


@dataclass
class ScanResult:
    """Result of a full multi-region scan."""

    findings: list[Finding]
    """All findings collected across all scanned regions."""

    regions_scanned: list[str]
    """List of region codes that completed successfully."""

    regions_skipped: list[dict[str, str]]
    """List of {region, reason} for regions that failed."""

    detectors_failed: list[dict[str, str]] = field(default_factory=list)
    """List of {region, detector_id, reason} for detectors that raised an
    error that did not skip the region."""

    def to_dict(self) -> dict[str, Any]:
        """Convert to a structure suitable for JSON serialization."""
        return {
            "findings": [f.__dict__ for f in self.findings],
            "regions_scanned": self.regions_scanned,
            "regions_skipped": self.regions_skipped,
            "detectors_failed": self.detectors_failed,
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
    failed: list[dict[str, str]] | None = None,
) -> tuple[list[Finding], dict | None]:
    """Scan *region* with all *detectors* and return findings.

    Args:
        session: A boto3 Session scoped to this region.
        region:  AWS region code, e.g. "us-east-1".
        detectors: List of detector instances to run.
        redact:  Whether detectors hash resource IDs.
        failed:  Optional list; one {region, detector_id, reason} entry is
                 appended for each detector that raised an error that does not
                 skip the region.

    Returns:
        A tuple (findings_list, skipped_entry or None).
        - findings_list is a list of Finding objects (may be partial if some
          detectors failed).
        - skipped_entry is None if scan succeeded, or a dict {"region": ..., "reason": ...}
          if the entire region should be skipped due to a fatal error.

    Errors:
        Only the listed codes (access denied, authentication failure, opt-in
        required, throttling after retries) and unreachable endpoints
        (connection or read timeout) skip the whole region. Any other error
        drops that one detector, is logged, and is added to *failed*; other
        detectors' findings are retained. Missing credentials propagate.
    """
    findings: list[Finding] = []

    for detector in detectors:
        try:
            detector_findings = _call_detect(detector, session, region, redact)
            findings.extend(detector_findings)
        except NoCredentialsError:
            # Fatal: credentials completely missing; propagate as fatal
            raise
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            reason = region_skip_reason_for_code(code)
            if reason is not None:
                logger.warning("Region %s skipped: %s", region, reason)
                return findings, {"region": region, "reason": reason}
            # Non-fatal: just this detector failed; record it and continue
            logger.warning(
                "Region %s, detector %s failed: ClientError %s",
                region,
                detector.DETECTOR_ID,
                code,
            )
            _record_failure(failed, region, detector, f"ClientError {code or 'unknown'}")
        except (
            EndpointResolutionError,
            BotocoreConnectionError,
            ReadTimeoutError,
        ) as exc:
            # Fatal: region endpoint unreachable (DNS, connect or read timeout, ...)
            reason = f"endpoint unreachable ({type(exc).__name__})"
            logger.warning("Region %s skipped: %s", region, reason)
            return findings, {"region": region, "reason": reason}
        except Exception as exc:
            # Non-fatal: just this detector failed; record it and continue
            logger.warning(
                "Region %s, detector %s failed: %s: %s",
                region,
                detector.DETECTOR_ID,
                type(exc).__name__,
                exc,
            )
            _record_failure(failed, region, detector, type(exc).__name__)

    return findings, None


def _record_failure(
    failed: list[dict[str, str]] | None,
    region: str,
    detector: BaseDetector,
    reason: str,
) -> None:
    """Append a {region, detector_id, reason} entry. The reason holds only the
    error code or class name, never the message (it may contain account data)."""
    if failed is not None:
        failed.append(
            {"region": region, "detector_id": detector.DETECTOR_ID, "reason": reason}
        )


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
    detectors_failed: list[dict[str, str]] = []
    region_failures: dict[str, list[dict[str, str]]] = {}

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_to_region: dict[Any, str] = {}

        # Submit one job per region
        for region in regions:
            # Each worker gets its own Session to avoid thread-safety issues
            session = boto3.Session(region_name=region)
            region_failures[region] = []
            future = executor.submit(
                scan_region, session, region, detectors, redact, region_failures[region]
            )
            future_to_region[future] = region

        # Collect results as they complete
        for future in as_completed(future_to_region):
            region = future_to_region[future]
            try:
                region_findings, skipped = future.result()
                findings.extend(region_findings)
                detectors_failed.extend(region_failures[region])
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
        detectors_failed=sorted(
            detectors_failed, key=lambda d: (d["region"], d["detector_id"])
        ),
    )


__all__ = ["ScanResult", "scan_region", "scan_all"]