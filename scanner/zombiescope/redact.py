"""
Resource-ID sanitisation.

make_display_id(raw_id, prefix) -> str

Returns e.g. "vol-a1b2c3d4e5f6":
  HMAC-SHA256(key, raw_id)[:12 hex chars] prefixed with `prefix` and a hyphen.
  (12 hex chars = 48 bits, so two resources in one large report are very
  unlikely to share a display id.)

The key is random, created once per scan (``new_redaction_key``) and kept only
in memory; it is never written to the report. IDs therefore stay consistent
inside one report, but cannot be recovered by hashing candidate values
(for example every IPv4 address), and differ between reports.
"""

import hashlib
import hmac
import secrets
import threading

_key_lock = threading.Lock()
_key: bytes | None = None


def new_redaction_key() -> bytes:
    """Create a fresh random key for the next scan and return it."""
    global _key
    with _key_lock:
        _key = secrets.token_bytes(32)
        return _key


def _get_key() -> bytes:
    global _key
    with _key_lock:
        if _key is None:
            _key = secrets.token_bytes(32)
        return _key


def make_display_id(raw_id: str, prefix: str) -> str:
    """Return an opaque display identifier for a raw AWS resource ID.

    Args:
        raw_id:  The original AWS resource ID (e.g. "vol-0abc1234def56789a").
        prefix:  Short resource-type code (e.g. "vol", "eip", "snap").

    Returns:
        A string of the form ``<prefix>-<12 hex chars>``,
        e.g. ``"vol-a1b2c3d4e5f6"``. Stable within one scan, different between scans.
    """
    digest = hmac.new(_get_key(), raw_id.encode(), hashlib.sha256).hexdigest()[:12]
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
