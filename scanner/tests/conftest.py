"""Shared test fixtures."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from zombiescope.detectors import nat_gateway


@pytest.fixture(autouse=True)
def _nat_gateways_are_old_enough(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make NAT gateways that moto creates "now" look 30 days old.

    The detector skips NAT gateways younger than its 14-day traffic window.
    Tests that exercise that rule patch ``nat_gateway._now_utc`` themselves.
    """
    monkeypatch.setattr(
        nat_gateway,
        "_now_utc",
        lambda: datetime.now(timezone.utc) + timedelta(days=30),
    )
