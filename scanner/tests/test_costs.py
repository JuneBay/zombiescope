"""
T08 / T21 – Hypothesis property tests for all six cost functions.

Properties tested:
  P01  monthly_cost(size, region) >= 0
  P02  monotonic in size: size_a >= size_b => cost(size_a) >= cost(size_b)
  P03  region multiplier applied exactly once
  P08  monthly_cost(0, type, region) == 0.0  (EBS only)

These tests import the cost functions directly; no boto3 / AWS calls are made.
Tests marked as expected-to-fail (xfail) are removed once detectors exist.
"""

from __future__ import annotations

import pytest
from hypothesis import given, settings, assume
from hypothesis import strategies as st

# ---------------------------------------------------------------------------
# Lazily import cost functions so the file is importable before detectors exist.
# Each import is guarded; missing modules produce clear xfail messages.
# ---------------------------------------------------------------------------

REGIONS = [
    "us-east-1",
    "us-east-2",
    "us-west-1",
    "us-west-2",
    "eu-west-1",
    "eu-west-2",
    "eu-central-1",
    "ap-southeast-1",
    "ap-southeast-2",
    "ap-northeast-1",
    "ap-northeast-2",
    "ap-south-1",
    "sa-east-1",
    "ca-central-1",
    "xx-unknown-1",  # fallback region
]

EBS_VOLUME_TYPES = ["gp2", "gp3", "io1", "io2", "st1", "sc1"]


# ── EBS unattached ──────────────────────────────────────────────────────────

from zombiescope.detectors.ebs_unattached import EbsUnattachedDetector

@given(
    size=st.floats(min_value=0, max_value=65536, allow_nan=False, allow_infinity=False),
    vol_type=st.sampled_from(EBS_VOLUME_TYPES),
    region=st.sampled_from(REGIONS),
)
def test_ebs_cost_non_negative_p01(size: float, vol_type: str, region: str) -> None:
    """P01: EBS cost is always >= 0."""
    assert EbsUnattachedDetector.monthly_cost(size, vol_type, region) >= 0


@given(
    size_a=st.floats(min_value=0, max_value=65536, allow_nan=False, allow_infinity=False),
    size_b=st.floats(min_value=0, max_value=65536, allow_nan=False, allow_infinity=False),
    vol_type=st.sampled_from(EBS_VOLUME_TYPES),
    region=st.sampled_from(REGIONS),
)
def test_ebs_cost_monotonic_p02(
    size_a: float, size_b: float, vol_type: str, region: str
) -> None:
    """P02: EBS cost is monotonically non-decreasing in size."""
    if size_a >= size_b:
        assert EbsUnattachedDetector.monthly_cost(size_a, vol_type, region) >= (
            EbsUnattachedDetector.monthly_cost(size_b, vol_type, region) - 1e-9
        )


@given(
    vol_type=st.sampled_from(EBS_VOLUME_TYPES),
    region=st.sampled_from(REGIONS),
)
def test_ebs_cost_zero_size_p08(vol_type: str, region: str) -> None:
    """P08: EBS cost with size=0 is exactly 0.0."""
    assert EbsUnattachedDetector.monthly_cost(0.0, vol_type, region) == 0.0


# ── Elastic IP ──────────────────────────────────────────────────────────────

from zombiescope.detectors.elastic_ip import ElasticIpDetector

@given(region=st.sampled_from(REGIONS))
def test_eip_cost_non_negative_p01(region: str) -> None:
    """P01: EIP cost is always >= 0."""
    assert ElasticIpDetector.monthly_cost(region) >= 0


# ── Stopped instance ────────────────────────────────────────────────────────

from zombiescope.detectors.stopped_instance import StoppedInstanceDetector

@given(
    sizes=st.lists(
        st.floats(min_value=0, max_value=16384, allow_nan=False, allow_infinity=False),
        min_size=0,
        max_size=10,
    ),
    region=st.sampled_from(REGIONS),
)
def test_stopped_instance_cost_non_negative_p01(
    sizes: list[float], region: str
) -> None:
    """P01: stopped-instance storage cost is always >= 0."""
    vol_types = ["gp3"] * len(sizes)
    assert StoppedInstanceDetector.monthly_cost(sizes, vol_types, region) >= 0


@given(
    size_a=st.floats(min_value=0, max_value=16384, allow_nan=False, allow_infinity=False),
    size_b=st.floats(min_value=0, max_value=16384, allow_nan=False, allow_infinity=False),
    region=st.sampled_from(REGIONS),
)
def test_stopped_instance_cost_monotonic_p02(
    size_a: float, size_b: float, region: str
) -> None:
    """P02: stopped-instance cost is monotonically non-decreasing in total size."""
    if size_a >= size_b:
        cost_a = StoppedInstanceDetector.monthly_cost([size_a], ["gp3"], region)
        cost_b = StoppedInstanceDetector.monthly_cost([size_b], ["gp3"], region)
        assert cost_a >= cost_b - 1e-9


# ── Orphan snapshot ─────────────────────────────────────────────────────────

from zombiescope.detectors.orphan_snapshot import OrphanSnapshotDetector

@given(
    size=st.floats(min_value=0, max_value=65536, allow_nan=False, allow_infinity=False),
    region=st.sampled_from(REGIONS),
)
def test_snapshot_cost_non_negative_p01(size: float, region: str) -> None:
    """P01: snapshot cost is always >= 0."""
    assert OrphanSnapshotDetector.monthly_cost(size, region) >= 0


@given(
    size_a=st.floats(min_value=0, max_value=65536, allow_nan=False, allow_infinity=False),
    size_b=st.floats(min_value=0, max_value=65536, allow_nan=False, allow_infinity=False),
    region=st.sampled_from(REGIONS),
)
def test_snapshot_cost_monotonic_p02(
    size_a: float, size_b: float, region: str
) -> None:
    """P02: snapshot cost is monotonically non-decreasing in size."""
    if size_a >= size_b:
        assert OrphanSnapshotDetector.monthly_cost(size_a, region) >= (
            OrphanSnapshotDetector.monthly_cost(size_b, region) - 1e-9
        )


# ── Load balancer ────────────────────────────────────────────────────────────

from zombiescope.detectors.load_balancer import LoadBalancerDetector

@given(
    lb_type=st.sampled_from(["alb", "nlb", "clb"]),
    region=st.sampled_from(REGIONS),
)
def test_lb_cost_non_negative_p01(lb_type: str, region: str) -> None:
    """P01: load-balancer cost is always >= 0."""
    assert LoadBalancerDetector.monthly_cost(lb_type, region) >= 0


# ── NAT gateway ──────────────────────────────────────────────────────────────

from zombiescope.detectors.nat_gateway import NatGatewayDetector

@given(region=st.sampled_from(REGIONS))
def test_nat_cost_non_negative_p01(region: str) -> None:
    """P01: NAT gateway cost is always >= 0."""
    assert NatGatewayDetector.monthly_cost(region) >= 0


# ── P03: region multiplier applied exactly once (EBS as representative) ──────

def test_ebs_region_multiplier_applied_once_p03() -> None:
    """P03: doubling the per-region rate doubles cost exactly once."""
    import json
    import importlib
    from pathlib import Path

    # Read the real price table so we know the us-east-1 gp3 rate.
    price_path = (
        Path(__file__).parent.parent / "zombiescope" / "prices" / "ebs.json"
    )
    prices = json.loads(price_path.read_text())
    base_rate = prices["regions"]["us-east-1"]["gp3"]  # e.g. 0.08

    size = 100.0
    base_cost = EbsUnattachedDetector.monthly_cost(size, "gp3", "us-east-1")

    # The cost must equal base_rate * size, not (base_rate * size)^2 or similar.
    expected = round(base_rate * size, 2)
    assert abs(base_cost - expected) < 0.01, (
        f"Expected {expected}, got {base_cost}. "
        "Region multiplier may have been applied more than once."
    )
