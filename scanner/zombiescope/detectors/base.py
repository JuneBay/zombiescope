"""
Base classes for ZombieScope detectors.

Every detector inherits from BaseDetector and must implement:
  - detect(session, region) -> list[Finding]
  - monthly_cost(...) -> float          (pure function, property-tested)
  - exorcism(display_id, region, **kw) -> str  (never executed by scanner)

The Finding dataclass mirrors the JSON schema Finding object 1-to-1.
"""

from __future__ import annotations

import boto3
import sys
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

_operator_warning_shown = False


def is_managed(item: dict[str, Any]) -> bool:
    """True for an instance or volume managed by an AWS service (Operator.Managed).

    EC2 user guide, "Amazon EC2 managed instances": you cannot directly modify
    or terminate a managed instance.
    """
    return bool((item.get("Operator") or {}).get("Managed"))


def warn_if_operator_unknown(ec2: Any) -> None:
    """Warn once on stderr if the botocore model has no Volume.Operator member.

    An older botocore drops the field when it parses the response, so managed
    resources cannot be recognised.
    """
    global _operator_warning_shown
    if _operator_warning_shown:
        return
    if "Operator" in ec2.meta.service_model.shape_for("Volume").members:
        return
    _operator_warning_shown = True
    import botocore

    print(
        f"botocore {botocore.__version__} has no Operator field; resources "
        "managed by AWS services cannot be recognised. Upgrade boto3/botocore.",
        file=sys.stderr,
    )


_model_warnings_shown: set[str] = set()

NO_COMMAND_EVIDENCE = "Cost not counted: no command is given for this finding."


def has_runnable_command(plan: str) -> bool:
    """True if *plan* has a line that starts with ``aws `` (after stripping spaces)."""
    return any(line.strip().startswith("aws ") for line in plan.splitlines())


def model_lacks_member(ec2: Any, shape: str, member: str) -> bool:
    """True if the client's botocore model has no *member* on structure *shape*.

    An older botocore drops fields it does not know when it parses a response.
    """
    return member not in ec2.meta.service_model.shape_for(shape).members


def warn_once_if_member_missing(
    ec2: Any, shape: str, member: str, key: str, text: str
) -> bool:
    """Print ``botocore <version> <text>`` once on stderr if the model lacks the member.

    Returns True when the member is missing (warned now or before).
    """
    if not model_lacks_member(ec2, shape, member):
        return False
    if key not in _model_warnings_shown:
        _model_warnings_shown.add(key)
        import botocore

        print(f"botocore {botocore.__version__} {text}", file=sys.stderr)
    return True


def warn_if_service_managed_unknown(ec2: Any) -> bool:
    """Warn once if the model has no Address.ServiceManaged member; True if missing."""
    return warn_once_if_member_missing(
        ec2,
        "Address",
        "ServiceManaged",
        "address_service_managed",
        "has no Address ServiceManaged field; Elastic IP addresses managed by "
        "AWS services cannot be recognised, so Elastic IP findings get no "
        "release command. Upgrade boto3/botocore.",
    )


def warn_if_availability_mode_unknown(ec2: Any) -> bool:
    """Warn once if the model has no NatGateway.AvailabilityMode member; True if missing."""
    return warn_once_if_member_missing(
        ec2,
        "NatGateway",
        "AvailabilityMode",
        "nat_availability_mode",
        "has no NatGateway AvailabilityMode field; regional NAT gateways cannot "
        "be told apart from zonal ones, so NAT gateway findings get no delete "
        "command. Upgrade boto3/botocore.",
    )


@dataclass
class Finding:
    """A single zombie resource found during a region scan.

    All fields map directly to the JSON schema Finding object.
    ``cost_is_estimate`` is always ``True`` – the field exists so the report
    is self-documenting without relying on out-of-band knowledge.
    """

    detector_id: str
    """Unique detector identifier, e.g. 'ebs_unattached'."""

    resource_type: str
    """AWS CloudFormation resource type, e.g. 'AWS::EC2::Volume'."""

    display_id: str
    """Sanitised (hashed or raw) resource identifier shown to users."""

    region: str
    """AWS region code, e.g. 'us-east-1'."""

    size_label: str
    """Human-readable size, e.g. '100 GiB' or 'N/A'."""

    age_days: int
    """Days since resource became idle (must be ≥ 0)."""

    evidence: list[str]
    """Plain-English evidence items; at least one item required."""

    monthly_cost_usd: float
    """Estimated monthly cost in USD, rounded to 2 decimal places."""

    cost_is_estimate: bool = True
    """Always True – costs are estimates from static price tables."""

    exorcism_plan: str = ""
    """AWS CLI cleanup script. The scanner never executes this."""

    coroner: dict[str, Any] | None = None
    """Rule-based explanation; None unless --coroner was passed."""


class BaseDetector(ABC):
    """Abstract base class for all ZombieScope resource detectors.

    Subclasses declare two class-level constants:

    ``DETECTOR_ID``
        A short snake_case identifier used as ``Finding.detector_id``,
        e.g. ``"ebs_unattached"``.

    ``RESOURCE_TYPE``
        The AWS CloudFormation resource type string,
        e.g. ``"AWS::EC2::Volume"``.
    """

    DETECTOR_ID: str
    RESOURCE_TYPE: str

    @abstractmethod
    def detect(self, session: boto3.Session, region: str) -> list[Finding]:
        """Scan *region* for zombie resources and return a list of findings.

        Contract:
        - Use only Describe/List/Get API operations.
        - Skip resources tagged ``zombiescope:ignore=true``.
        - On an API error, let the exception propagate. ``scan_region`` in
          ``scan.py`` catches it. A denied or throttled check only drops this
          detector: it is listed in the report's ``meta.detectors_failed`` and
          the other detectors' findings are kept. The region is recorded as
          skipped only when it cannot be read at all (authentication failure,
          opt-in required, unreachable endpoint) or when every check in it is
          denied or throttled. Any other error also drops this detector only.

        Args:
            session: A boto3 Session scoped to this region.
            region:  AWS region code, e.g. ``"us-east-1"``.

        Returns:
            A (possibly empty) list of :class:`Finding` objects.
        """

    @staticmethod
    @abstractmethod
    def monthly_cost(*args: Any, **kwargs: Any) -> float:
        """Return the estimated monthly USD cost for a resource of this type.

        Contract:
        - Pure function: no side effects, no I/O.
        - Non-negative: must return ≥ 0.
        - Monotonic in size (where applicable).
        - Region multiplier applied exactly once.
        - Result rounded to 2 decimal places.

        The signature varies per detector; see each subclass for details.
        """

    @staticmethod
    @abstractmethod
    def exorcism(display_id: str, region: str, **kwargs: Any) -> str:
        """Return an AWS CLI cleanup script for this resource type.

        The script is embedded in the report for the user to review and
        run manually. The scanner itself never executes it.

        Contract:
        - First line must be ``# REVIEW BEFORE RUNNING``.
        - Use only describe/list/get/create-snapshot/wait commands plus the
          minimum single delete/release/terminate command for the resource.
        - Start with ``set -euo pipefail`` (right after the first line) so a
          failed step stops the script. Where data could be lost, capture each
          snapshot id and run ``aws ec2 wait snapshot-completed`` on it before
          the destructive command.
        - Substitute ``display_id``, not the raw ARN or resource ID.

        Args:
            display_id: The sanitised resource identifier from the Finding.
            region:     AWS region code.
            **kwargs:   Detector-specific extras (e.g. ``cost``, ``volumes``).

        Returns:
            A multi-line bash/CLI script string.
        """
