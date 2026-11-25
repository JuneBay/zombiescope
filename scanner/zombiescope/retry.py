"""
Exponential back-off decorator for boto3 calls.

Retries on ThrottlingException and RequestLimitExceeded with:
  base delay  = 1 s
  max retries = 5
  cap         = 32 s

Usage::

    from zombiescope.retry import aws_retry

    @aws_retry
    def my_boto3_call():
        return client.DescribeSomething(...)
"""

import functools
import logging
import time
from collections.abc import Callable
from typing import Any, TypeVar

import botocore.exceptions

logger = logging.getLogger(__name__)

F = TypeVar("F", bound=Callable[..., Any])

# Error codes that trigger a retry.
_THROTTLE_CODES: frozenset[str] = frozenset(
    {
        "ThrottlingException",
        "Throttling",
        "RequestLimitExceeded",
        "RequestThrottled",
        "TooManyRequestsException",
        "ProvisionedThroughputExceededException",
    }
)

# Public alias used by scan.py to classify errors that outlast the retries.
THROTTLE_CODES: frozenset[str] = _THROTTLE_CODES

_BASE_DELAY: float = 1.0
_MAX_RETRIES: int = 5
_DELAY_CAP: float = 32.0


def _is_throttle_error(exc: botocore.exceptions.ClientError) -> bool:
    code = exc.response.get("Error", {}).get("Code", "")
    return code in _THROTTLE_CODES


def aws_retry(func: F) -> F:
    """Decorator: retry *func* on AWS throttling with exponential back-off.

    Parameters mirror the design spec:
    - base delay: 1 s
    - max retries: 5
    - cap: 32 s

    After ``_MAX_RETRIES`` attempts the exception is re-raised.
    Non-throttling exceptions are not caught.
    """

    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        delay = _BASE_DELAY
        for attempt in range(_MAX_RETRIES + 1):  # 0..5 inclusive → up to 6 calls
            try:
                return func(*args, **kwargs)
            except botocore.exceptions.ClientError as exc:
                if not _is_throttle_error(exc):
                    raise
                if attempt == _MAX_RETRIES:
                    logger.warning(
                        "Throttling persisted after %d retries in %s; giving up.",
                        _MAX_RETRIES,
                        func.__name__,
                    )
                    raise
                sleep_secs = min(delay, _DELAY_CAP)
                logger.debug(
                    "Throttled (attempt %d/%d); sleeping %.1f s before retry.",
                    attempt + 1,
                    _MAX_RETRIES,
                    sleep_secs,
                )
                time.sleep(sleep_secs)
                delay *= 2.0

    return wrapper  # type: ignore[return-value]


def is_throttle_error(exc: BaseException) -> bool:
    """Return True if *exc* is an AWS throttling ClientError."""
    return isinstance(exc, botocore.exceptions.ClientError) and _is_throttle_error(exc)


@aws_retry
def aws_call(method: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
    """Call one boto3 client method with throttling retry.

    Example: ``aws_call(ec2.describe_addresses)``.
    """
    return method(*args, **kwargs)


@aws_retry
def paginate_all(paginator: Any, /, **kwargs: Any) -> list[dict[str, Any]]:
    """Collect every page of a boto3 paginator, with throttling retry.

    A throttle error part-way through restarts the listing from the first page.
    """
    return list(paginator.paginate(**kwargs))
