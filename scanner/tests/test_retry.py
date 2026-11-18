"""Tests for zombiescope.retry – exponential back-off decorator."""

from __future__ import annotations

import time
from typing import Any
from unittest.mock import MagicMock, call, patch

import botocore.exceptions
import pytest

from zombiescope.retry import (
    _BASE_DELAY,
    _DELAY_CAP,
    _MAX_RETRIES,
    aws_retry,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_throttle_error(code: str = "ThrottlingException") -> botocore.exceptions.ClientError:
    return botocore.exceptions.ClientError(
        {"Error": {"Code": code, "Message": "Rate exceeded"}},
        "DescribeSomething",
    )


def _make_access_denied() -> botocore.exceptions.ClientError:
    return botocore.exceptions.ClientError(
        {"Error": {"Code": "AccessDenied", "Message": "nope"}},
        "DescribeSomething",
    )


# ---------------------------------------------------------------------------
# Unit tests
# ---------------------------------------------------------------------------


def test_success_no_retry() -> None:
    """A function that succeeds immediately should not sleep."""
    calls: list[int] = []

    @aws_retry
    def succeeds() -> str:
        calls.append(1)
        return "ok"

    with patch("time.sleep") as mock_sleep:
        result = succeeds()

    assert result == "ok"
    assert len(calls) == 1
    mock_sleep.assert_not_called()


def test_retries_on_throttle_then_succeeds() -> None:
    """Should retry after throttle and return result on eventual success."""
    attempt = 0

    @aws_retry
    def flaky() -> str:
        nonlocal attempt
        attempt += 1
        if attempt < 3:
            raise _make_throttle_error()
        return "ok"

    with patch("time.sleep") as mock_sleep:
        result = flaky()

    assert result == "ok"
    assert attempt == 3
    # sleep called twice (before attempt 2 and attempt 3)
    assert mock_sleep.call_count == 2


def test_exponential_delay_sequence() -> None:
    """Sleep durations must follow 1, 2, 4, 8, 16 (capped at 32) pattern."""
    attempt = 0

    @aws_retry
    def always_throttles() -> None:
        nonlocal attempt
        attempt += 1
        raise _make_throttle_error()

    with patch("time.sleep") as mock_sleep:
        with pytest.raises(botocore.exceptions.ClientError):
            always_throttles()

    sleep_calls = [c.args[0] for c in mock_sleep.call_args_list]
    expected = [min(_BASE_DELAY * (2**i), _DELAY_CAP) for i in range(_MAX_RETRIES)]
    assert sleep_calls == expected


def test_gives_up_after_max_retries() -> None:
    """After MAX_RETRIES retries, the throttle exception must propagate."""
    counter = {"n": 0}

    @aws_retry
    def always_throttles() -> None:
        counter["n"] += 1
        raise _make_throttle_error()

    with patch("time.sleep"):
        with pytest.raises(botocore.exceptions.ClientError):
            always_throttles()

    # 1 initial + MAX_RETRIES retries
    assert counter["n"] == _MAX_RETRIES + 1


def test_non_throttle_error_not_retried() -> None:
    """AccessDenied and other non-throttle errors must not trigger a retry."""
    counter = {"n": 0}

    @aws_retry
    def access_denied() -> None:
        counter["n"] += 1
        raise _make_access_denied()

    with patch("time.sleep") as mock_sleep:
        with pytest.raises(botocore.exceptions.ClientError):
            access_denied()

    assert counter["n"] == 1
    mock_sleep.assert_not_called()


def test_request_limit_exceeded_is_retried() -> None:
    """RequestLimitExceeded must also trigger the retry path."""
    attempt = 0

    @aws_retry
    def request_limit() -> str:
        nonlocal attempt
        attempt += 1
        if attempt == 1:
            raise _make_throttle_error("RequestLimitExceeded")
        return "done"

    with patch("time.sleep") as mock_sleep:
        result = request_limit()

    assert result == "done"
    mock_sleep.assert_called_once_with(_BASE_DELAY)


def test_delay_cap_applied() -> None:
    """Sleep delay must never exceed _DELAY_CAP even if 2^n > cap."""
    attempt = 0

    @aws_retry
    def always_throttles() -> None:
        nonlocal attempt
        attempt += 1
        raise _make_throttle_error()

    with patch("time.sleep") as mock_sleep:
        with pytest.raises(botocore.exceptions.ClientError):
            always_throttles()

    for c in mock_sleep.call_args_list:
        assert c.args[0] <= _DELAY_CAP


def test_preserves_function_name() -> None:
    """The decorator should preserve the wrapped function's __name__."""

    @aws_retry
    def my_special_function() -> None:
        pass

    assert my_special_function.__name__ == "my_special_function"
