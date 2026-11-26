"""
Scan orchestration module.

scan_region(session, region, detectors) -> (findings, regions_skipped)
scan_all(regions, detectors, max_workers=5) -> ScanResult

scan_all creates one boto3 Session per region and passes it to scan_region.
A region is recorded in regions_skipped only when it cannot be reached at all;
a detector that fails on its own is recorded in detectors_failed and the other
detectors in that region keep their findings.
"""

from __future__ import annotations

import logging
import inspect
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import boto3
import botocore.exceptions
from botocore.exceptions import (
    ClientError,
    ConnectionError as BotocoreConnectionError,
    EndpointResolutionError,
    ReadTimeoutError,
)

from zombiescope.detectors.base import (
    NO_COMMAND_EVIDENCE,
    BaseDetector,
    Finding,
    has_runnable_command,
)
from zombiescope.redact import new_redaction_key
from zombiescope.retry import THROTTLE_CODES

logger = logging.getLogger(__name__)

_ZERO_SAVINGS_RE = re.compile(r"# Estimated monthly savings: \$[0-9][0-9,]*(?:\.[0-9]+)?")

# botocore errors that mean the AWS credentials are missing, incomplete or
# expired (all BotoCoreError, not ClientError). They make the whole scan
# unreliable, so they stop it instead of turning into per-detector failures.
# Some classes only exist in newer botocore versions; absent ones are skipped.
_CREDENTIAL_ERROR_NAMES: tuple[str, ...] = (
    "NoCredentialsError",
    "PartialCredentialsError",
    "CredentialRetrievalError",
    "UnauthorizedSSOTokenError",
    "SSOTokenLoadError",
    "TokenRetrievalError",
    "LoginError",  # base of the 'aws login' provider errors (LoginRefreshRequired, ...)
    "SSOError",  # base of the SSO provider errors
)


class AuthenticationFailedError(Exception):
    """Every region failed with an authentication error code (expired or
    invalid credentials). Treated like missing credentials: the CLI stops."""


CREDENTIAL_ERRORS: tuple[type[BaseException], ...] = (
    *(
        cls
        for cls in (
            getattr(botocore.exceptions, n, None) for n in _CREDENTIAL_ERROR_NAMES
        )
        if isinstance(cls, type)
    ),
    AuthenticationFailedError,
)

CREDENTIALS_MESSAGE = (
    "AWS credentials are missing or expired. Configure them (environment "
    "variables, ~/.aws/credentials, or run 'aws login' or 'aws sso login') "
    "and run the scan again. No report was written."
)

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
        "RequestExpired",
    }
)
# Codes that mean the credentials themselves are expired or invalid. When every
# region fails with one of these, the whole scan stops (no report, exit 1).
# SignatureDoesNotMatch only skips the region.
_CREDENTIAL_FAILURE_CODES: frozenset[str] = frozenset(
    {
        "ExpiredToken",
        "ExpiredTokenException",
        "RequestExpired",
        "InvalidClientTokenId",
        "AuthFailure",
        "UnrecognizedClientException",
    }
)
_AUTH_REASON_CODE = re.compile(r"^authentication failed \((\w+)\)$")
_OPT_IN_CODES: frozenset[str] = frozenset({"OptInRequired"})


def region_skip_reason_for_code(code: str) -> str | None:
    """Return the reason for an error code that makes the whole region
    unscannable (authentication failure, region opt-in required), or None.

    Access denied and throttling are per-detector problems (see
    ``detector_failure_reason_for_code``); they skip the region only when every
    detector in it failed that way.
    """
    if code in _AUTH_FAILURE_CODES:
        return f"authentication failed ({code})"
    if code in _OPT_IN_CODES:
        return f"region not enabled for this account ({code})"
    return None


def detector_failure_reason_for_code(code: str) -> str | None:
    """Return the reason for a denied or throttled call, or None for other codes.

    These errors drop one detector. When every detector in a region fails this
    way, nothing in the region could be read and the region is skipped.
    """
    if code in _ACCESS_DENIED_CODES:
        return f"access denied ({code})"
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
    """List of {region, detector_id, reason} for detectors that failed in a
    scanned region; their findings for that region are missing."""

    scanned_at: str = ""
    """ISO 8601 UTC time at which scan_all started (empty if not recorded)."""

    def to_dict(self) -> dict[str, Any]:
        """Convert to a structure suitable for JSON serialization."""
        return {
            "findings": [f.__dict__ for f in self.findings],
            "regions_scanned": self.regions_scanned,
            "regions_skipped": self.regions_skipped,
            "detectors_failed": self.detectors_failed,
            "scanned_at": self.scanned_at,
        }


def _count_savings_only_with_command(findings: list[Finding]) -> None:
    """One rule for the savings: a finding whose plan has no runnable command
    (no line that starts with ``aws ``) saves nothing the plan can deliver, so
    its cost is set to 0 and the evidence says so (once)."""
    for finding in findings:
        if finding.monthly_cost_usd > 0 and not has_runnable_command(
            finding.exorcism_plan
        ):
            finding.monthly_cost_usd = 0.0
            if NO_COMMAND_EVIDENCE not in finding.evidence:
                finding.evidence.append(NO_COMMAND_EVIDENCE)
            finding.exorcism_plan = _ZERO_SAVINGS_RE.sub(
                "# Estimated monthly savings: $0.00", finding.exorcism_plan
            )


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
        - findings_list holds the findings of the detectors that worked.
          It is empty when the region is skipped.
        - skipped_entry is None if the region was scanned, or a dict
          {"region": ..., "reason": ...} if the region could not be scanned.

    Errors:
        The region is skipped (no findings) when:
        - authentication fails or the region needs opt-in,
        - the endpoint is unreachable (connection error or read timeout),
        - every detector failed (denied, throttled or any other error); in
          this case the failed checks are also added to *failed*.
        Any other error, including access denied or throttling on only some of
        the detectors, drops that one detector, is logged and is added to
        *failed*; the other detectors keep running and keep their findings.
        Missing, partial or expired credentials (CREDENTIAL_ERRORS) propagate.
    """
    findings: list[Finding] = []
    local_failed: list[dict[str, str]] = []
    # Reasons of detectors that failed with access denied / throttling.
    denied_reasons: list[str] = []

    for detector in detectors:
        try:
            detector_findings = _call_detect(detector, session, region, redact)
            _count_savings_only_with_command(detector_findings)
            findings.extend(detector_findings)
        except CREDENTIAL_ERRORS:
            # Fatal: credentials missing, incomplete or expired; propagate
            raise
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            skip_reason = region_skip_reason_for_code(code)
            if skip_reason is not None:
                logger.warning("Region %s skipped: %s", region, skip_reason)
                if failed is not None:
                    failed.extend(local_failed)  # keep checks that failed earlier
                return [], {"region": region, "reason": skip_reason}
            # Only this detector failed; record it and continue
            logger.warning(
                "Region %s, detector %s failed: ClientError %s",
                region,
                detector.DETECTOR_ID,
                code,
            )
            denied = detector_failure_reason_for_code(code)
            if denied is not None:
                denied_reasons.append(denied)
                _record_failure(local_failed, region, detector, denied)
            else:
                _record_failure(
                    local_failed, region, detector, f"ClientError {code or 'unknown'}"
                )
        except (
            EndpointResolutionError,
            BotocoreConnectionError,
            ReadTimeoutError,
        ) as exc:
            # Fatal: region endpoint unreachable (DNS, connect or read timeout, ...)
            reason = f"endpoint unreachable ({type(exc).__name__})"
            logger.warning("Region %s skipped: %s", region, reason)
            if failed is not None:
                failed.extend(local_failed)  # keep checks that failed earlier
            return [], {"region": region, "reason": reason}
        except Exception as exc:
            # Non-fatal: just this detector failed; record it and continue.
            # Only the class name is logged: a message may hold account data.
            logger.warning(
                "Region %s, detector %s failed: %s",
                region,
                detector.DETECTOR_ID,
                type(exc).__name__,
            )
            _record_failure(local_failed, region, detector, type(exc).__name__)

    if detectors and len(denied_reasons) == len(detectors):
        # Every detector was denied or throttled: nothing in the region was
        # read. The failed checks stay listed, and the reason names every
        # distinct cause (in order of first appearance).
        distinct = list(dict.fromkeys(denied_reasons))
        reason = f"every check denied or throttled ({', '.join(distinct)})"
        logger.warning("Region %s skipped: %s", region, reason)
        if failed is not None:
            failed.extend(local_failed)
        return [], {"region": region, "reason": reason}

    if detectors and len(local_failed) == len(detectors):
        # Every check failed (not all denied/throttled): nothing in the region
        # was read, so it does not count as scanned. The failures stay listed.
        codes = sorted({d["reason"] for d in local_failed})
        reason = f"every check failed ({', '.join(codes)})"
        logger.warning("Region %s skipped: %s", region, reason)
        if failed is not None:
            failed.extend(local_failed)
        return [], {"region": region, "reason": reason}

    if failed is not None:
        failed.extend(local_failed)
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
    scanned_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    new_redaction_key()  # fresh random redaction key for this scan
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
            except CREDENTIAL_ERRORS:
                # Fatal: credentials missing or expired. Stop the scan; the CLI
                # reports it and writes no report. Drop work not yet started.
                executor.shutdown(wait=False, cancel_futures=True)
                raise

    if regions_skipped and not regions_scanned:
        codes = []
        for s in regions_skipped:
            m = _AUTH_REASON_CODE.match(s.get("reason", ""))
            codes.append(m.group(1) if m else "")
        if all(c in _CREDENTIAL_FAILURE_CODES for c in codes):
            raise AuthenticationFailedError(
                f"authentication failed in every region ({', '.join(sorted(set(codes)))})"
            )

    return ScanResult(
        findings=findings,
        regions_scanned=regions_scanned,
        regions_skipped=regions_skipped,
        detectors_failed=sorted(
            detectors_failed, key=lambda d: (d["region"], d["detector_id"])
        ),
        scanned_at=scanned_at,
    )


__all__ = ["ScanResult", "scan_region", "scan_all"]