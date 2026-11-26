"""Shared test fixtures."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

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



@pytest.fixture(autouse=True)
def _load_balancers_are_old_enough(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make load balancers that moto creates "now" look 30 days old.

    The detector skips load balancers younger than 14 days. Tests that
    exercise that rule patch ``load_balancer._now_utc`` themselves.
    """
    from zombiescope.detectors import load_balancer

    monkeypatch.setattr(
        load_balancer,
        "_now_utc",
        lambda: datetime.now(timezone.utc) + timedelta(days=30),
    )


@pytest.fixture(autouse=True)
def locked_snapshots(monkeypatch: pytest.MonkeyPatch) -> "LockedSnapshotsAnswer":
    """Answer DescribeLockedSnapshots for moto tests (moto 5.2.5 has no such call).

    Registers a botocore ``before-call.ec2.DescribeLockedSnapshots`` handler on
    every session created during the test; it returns an empty answer, so the
    real code path of the detector runs. A test can set ``pages`` (NextToken ->
    answer; the first page has the key ``None``) or ``error`` and read
    ``requests`` (the request body of every call).
    """
    from botocore import handlers

    answer = LockedSnapshotsAnswer()

    def handler(params: dict[str, Any], **kwargs: Any) -> Any:
        body = dict(params.get("body") or {})
        answer.requests.append(body)
        if answer.error is not None:
            raise answer.error
        page = answer.pages.get(body.get("NextToken"), {"Snapshots": []})
        return SimpleNamespace(status_code=200, headers={}, content=b""), page

    monkeypatch.setattr(
        handlers,
        "BUILTIN_HANDLERS",
        [*handlers.BUILTIN_HANDLERS, ("before-call.ec2.DescribeLockedSnapshots", handler)],
    )
    return answer


class LockedSnapshotsAnswer:
    """What the DescribeLockedSnapshots handler returns, and what it was asked."""

    def __init__(self) -> None:
        self.pages: dict[str | None, dict[str, Any]] = {}
        self.error: Exception | None = None
        self.requests: list[dict[str, Any]] = []


@pytest.fixture(autouse=True)
def _no_age_floor_for_fresh_moto_resources(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let volumes and stopped instances that moto creates "now" be reported.

    The unattached-volume and stopped-instance detectors skip resources younger
    than 14 days (review 8, item 2). Tests of that rule set the constants back
    themselves (see test_review8.py).
    """
    from zombiescope.detectors import ebs_unattached, stopped_instance

    monkeypatch.setattr(ebs_unattached, "MIN_VOLUME_AGE_DAYS", 0)
    monkeypatch.setattr(stopped_instance, "MIN_STOPPED_DAYS", 0)
