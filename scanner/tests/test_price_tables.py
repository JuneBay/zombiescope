"""
T26 – Price table correctness tests (P11).

Checks:
1. Every price table file has all expected keys for every region (completeness).
2. Every numeric price value is strictly positive (no zeroes or negatives).
3. Known spot-check values match what the AWS Price List Bulk API reports.
   These anchor the tables against hand-entry errors.

Known values (all from the AWSELB / AmazonEC2 / AmazonVPC bulk APIs):
  ALB   us-east-1 → 0.0225  USD/hour
  CLB   us-east-1 → 0.025   USD/hour
  gp3   us-east-1 → 0.08    USD/GiB-month
  NAT   us-east-1 → 0.045   USD/hour
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

_PRICES_DIR = Path(__file__).parent.parent / "zombiescope" / "prices"

# ---------------------------------------------------------------------------
# Expected keys for each price file
# ---------------------------------------------------------------------------

_EXPECTED_KEYS: dict[str, list[str]] = {
    "ebs.json": ["gp2", "gp3", "io1", "io2", "st1", "sc1", "snapshot"],
    "ec2.json": ["gp2", "gp3", "io1", "io2", "st1", "sc1", "snapshot"],
    "eip.json": ["idle_per_hour"],
    "elb.json": ["alb", "nlb", "clb"],
    "nat.json": ["per_hour"],
}


# ---------------------------------------------------------------------------
# Helper: load a price file
# ---------------------------------------------------------------------------

def _load(fname: str) -> dict:
    path = _PRICES_DIR / fname
    assert path.exists(), f"Price file missing: {path}"
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# P11a – All expected keys are present for every region
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("fname,expected_keys", list(_EXPECTED_KEYS.items()))
def test_price_table_completeness(fname: str, expected_keys: list[str]) -> None:
    """Every region in a price table must contain all expected keys."""
    data = _load(fname)
    regions = data.get("regions", {})
    assert regions, f"{fname}: 'regions' is empty"

    missing: list[str] = []
    for region, prices in regions.items():
        for key in expected_keys:
            if key not in prices:
                missing.append(f"{region}/{key}")

    assert not missing, (
        f"{fname}: missing keys in regions: {missing}"
    )


# ---------------------------------------------------------------------------
# P11b – All price values are strictly positive
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("fname", list(_EXPECTED_KEYS.keys()))
def test_price_table_all_positive(fname: str) -> None:
    """Every numeric price value must be > 0."""
    data = _load(fname)
    regions = data.get("regions", {})
    non_positive: list[str] = []

    for region, prices in regions.items():
        for key, val in prices.items():
            if isinstance(val, (int, float)) and val <= 0:
                non_positive.append(f"{region}/{key}={val}")

    assert not non_positive, (
        f"{fname}: non-positive prices found: {non_positive}"
    )


# ---------------------------------------------------------------------------
# P11c – source_url and captured_date are present
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("fname", list(_EXPECTED_KEYS.keys()))
def test_price_table_has_metadata(fname: str) -> None:
    """Every price file must have source_url and captured_date."""
    data = _load(fname)
    assert "source_url" in data, f"{fname}: missing source_url"
    assert "captured_date" in data, f"{fname}: missing captured_date"
    assert data["source_url"].startswith("https://"), (
        f"{fname}: source_url must be an HTTPS URL, got: {data['source_url']}"
    )


# ---------------------------------------------------------------------------
# Known-value spot checks (from AWS Price List Bulk API)
# ---------------------------------------------------------------------------

def test_alb_us_east_1_known_value() -> None:
    """ALB hourly rate in us-east-1 must be 0.0225 USD (AWS Price List)."""
    data = _load("elb.json")
    actual = data["regions"]["us-east-1"]["alb"]
    assert actual == pytest.approx(0.0225, rel=1e-6), (
        f"ALB us-east-1: expected 0.0225, got {actual}"
    )


def test_clb_us_east_1_known_value() -> None:
    """CLB hourly rate in us-east-1 must be 0.025 USD (AWS Price List)."""
    data = _load("elb.json")
    actual = data["regions"]["us-east-1"]["clb"]
    assert actual == pytest.approx(0.025, rel=1e-6), (
        f"CLB us-east-1: expected 0.025, got {actual}"
    )


def test_gp3_us_east_1_known_value() -> None:
    """gp3 EBS storage in us-east-1 must be 0.08 USD/GiB-month (AWS Price List)."""
    data = _load("ebs.json")
    actual = data["regions"]["us-east-1"]["gp3"]
    assert actual == pytest.approx(0.08, rel=1e-6), (
        f"gp3 us-east-1: expected 0.08, got {actual}"
    )


def test_nat_us_east_1_known_value() -> None:
    """NAT Gateway hourly rate in us-east-1 must be 0.045 USD (AWS Price List)."""
    data = _load("nat.json")
    actual = data["regions"]["us-east-1"]["per_hour"]
    assert actual == pytest.approx(0.045, rel=1e-6), (
        f"NAT us-east-1: expected 0.045, got {actual}"
    )


# ---------------------------------------------------------------------------
# Bulk API source URL check
# ---------------------------------------------------------------------------

def test_elb_source_url_points_to_bulk_api() -> None:
    """elb.json source_url must reference the AWS Price List Bulk API."""
    data = _load("elb.json")
    url = data["source_url"]
    assert "pricing.us-east-1.amazonaws.com/offers/v1.0/aws" in url, (
        f"elb.json source_url does not point to the Bulk API: {url}"
    )
