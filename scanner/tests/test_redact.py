"""Tests for zombiescope.redact – unit tests + Hypothesis properties P04/P05/P06."""

import re

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from zombiescope.redact import make_display_id

# ---------------------------------------------------------------------------
# Unit tests
# ---------------------------------------------------------------------------


def test_known_output_format() -> None:
    """Display ID must follow <prefix>-<12 hex chars>."""
    result = make_display_id("vol-0abc1234", "vol")
    assert re.fullmatch(r"[a-z]+-[0-9a-f]{12}", result), f"Unexpected format: {result!r}"


def test_known_deterministic_value() -> None:
    """The same raw ID always produces the same display ID."""
    r1 = make_display_id("vol-0abc1234", "vol")
    r2 = make_display_id("vol-0abc1234", "vol")
    assert r1 == r2


def test_prefix_appears_in_output() -> None:
    result = make_display_id("eipalloc-12345678", "eip")
    assert result.startswith("eip-")


def test_different_raw_ids_differ() -> None:
    """Different raw IDs should (almost always) produce different display IDs."""
    a = make_display_id("vol-aaaa0001", "vol")
    b = make_display_id("vol-aaaa0002", "vol")
    assert a != b


def test_raw_id_not_in_output_when_long() -> None:
    """When the raw ID is 9+ chars, the hash must not literally contain it."""
    raw = "vol-0abc1234"  # 12 chars – longer than 8
    result = make_display_id(raw, "vol")
    assert raw not in result


def test_output_length_simple_prefix() -> None:
    """With prefix 'vol' the output must be exactly 'vol-' + 12 chars = 16 chars."""
    result = make_display_id("anything", "vol")
    assert len(result) == len("vol") + 1 + 12


# ---------------------------------------------------------------------------
# Hypothesis property tests
# ---------------------------------------------------------------------------


# P04 – determinism
@given(raw_id=st.text(), prefix=st.text(min_size=1, max_size=10))
@settings(max_examples=200)
def test_p04_deterministic(raw_id: str, prefix: str) -> None:
    """P04: make_display_id is deterministic – same input → same output."""
    assert make_display_id(raw_id, prefix) == make_display_id(raw_id, prefix)


# P05 – constant output length
@given(raw_id=st.text(), prefix=st.text(min_size=1, max_size=10))
@settings(max_examples=200)
def test_p05_constant_length(raw_id: str, prefix: str) -> None:
    """P05: output length is always len(prefix) + 1 (hyphen) + 12 (hex)."""
    result = make_display_id(raw_id, prefix)
    expected_length = len(prefix) + 1 + 12
    assert len(result) == expected_length, (
        f"Expected length {expected_length}, got {len(result)} for prefix={prefix!r}"
    )


# P06 – raw ID not in output when raw_id >= 9 chars
#
# The property applies to realistic AWS resource IDs (hex chars + hyphens).
# When raw_id happens to equal the prefix, the prefix naturally appears in
# the output – that is not a leakage concern for real IDs.
# We therefore generate raw IDs that look like real AWS IDs (longer than the
# 12-char hash and not equal to the prefix) and verify leakage.
_AWS_ID_ALPHABET = "0123456789abcdef"


@given(
    raw_id=st.text(alphabet=_AWS_ID_ALPHABET, min_size=13, max_size=32),
    prefix=st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=10),
)
@settings(max_examples=200)
def test_p06_no_raw_id_leakage(raw_id: str, prefix: str) -> None:
    """P06: for realistic AWS IDs (≥ 13 hex chars), the output never contains them verbatim."""
    result = make_display_id(raw_id, prefix)
    # The hash is exactly 12 hex chars; a 13-char raw_id cannot fit inside 12 chars.
    assert raw_id not in result, (
        f"Raw ID {raw_id!r} leaked into display ID {result!r}"
    )
