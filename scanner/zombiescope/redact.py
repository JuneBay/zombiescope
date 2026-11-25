"""
Deterministic resource-ID sanitisation.

make_display_id(raw_id, prefix) -> str

Returns e.g. "vol-a1b2c3d4":
  SHA-256(raw_id.encode()).hexdigest()[:8] prefixed with `prefix` and a hyphen.

No salt is used so the same resource always maps to the same display_id across
runs and reports, letting users correlate findings without exposing raw IDs.
"""

import hashlib


def make_display_id(raw_id: str, prefix: str) -> str:
    """Return a stable, opaque display identifier for a raw AWS resource ID.

    Args:
        raw_id:  The original AWS resource ID (e.g. "vol-0abc1234def56789a").
        prefix:  Short resource-type code (e.g. "vol", "eip", "snap").

    Returns:
        A string of the form ``<prefix>-<8 hex chars>``,
        e.g. ``"vol-a1b2c3d4"``.
    """
    digest = hashlib.sha256(raw_id.encode()).hexdigest()[:8]
    return f"{prefix}-{digest}"


REDACTION_NOTICE = "# IDs are redacted; replace them with the real IDs before running."


def with_redaction_notice(plan: str, redact: bool) -> str:
    """Insert the redaction notice as the second line of *plan* when *redact* is true.

    The first line stays ``# REVIEW BEFORE RUNNING`` (detector contract).
    """
    if not redact:
        return plan
    first, sep, rest = plan.partition("\n")
    return f"{first}\n{REDACTION_NOTICE}{sep}{rest}" if sep else f"{first}\n{REDACTION_NOTICE}\n"


def resolve_display_id(raw_id: str, prefix: str, redact: bool = True) -> str:
    """Return the hashed display id when *redact* is true, else the raw id."""
    return make_display_id(raw_id, prefix) if redact else raw_id

