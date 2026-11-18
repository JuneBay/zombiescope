"""Smoke tests for detectors.base – T05."""

import inspect

import pytest

from zombiescope.detectors.base import BaseDetector, Finding


def test_finding_is_dataclass() -> None:
    import dataclasses
    assert dataclasses.is_dataclass(Finding)


def test_finding_required_fields() -> None:
    f = Finding(
        detector_id="ebs_unattached",
        resource_type="AWS::EC2::Volume",
        display_id="vol-a1b2c3d4",
        region="us-east-1",
        size_label="100 GiB",
        age_days=42,
        evidence=["Volume state: available"],
        monthly_cost_usd=8.00,
    )
    assert f.cost_is_estimate is True
    assert f.coroner is None
    assert f.exorcism_plan == ""


def test_finding_age_days_integer() -> None:
    f = Finding(
        detector_id="elastic_ip",
        resource_type="AWS::EC2::EIP",
        display_id="eip-deadbeef",
        region="eu-west-1",
        size_label="N/A",
        age_days=0,
        evidence=["No AssociationId"],
        monthly_cost_usd=3.65,
    )
    assert isinstance(f.age_days, int)


def test_base_detector_is_abstract() -> None:
    assert inspect.isabstract(BaseDetector)


def test_base_detector_abstract_methods() -> None:
    abstract_methods = BaseDetector.__abstractmethods__
    assert "detect" in abstract_methods
    assert "monthly_cost" in abstract_methods
    assert "exorcism" in abstract_methods


def test_base_detector_cannot_be_instantiated() -> None:
    with pytest.raises(TypeError):
        BaseDetector()  # type: ignore[abstract]


def test_concrete_detector_works() -> None:
    """A minimal concrete subclass must be instantiable and callable."""
    import boto3

    class DummyDetector(BaseDetector):
        DETECTOR_ID = "dummy"
        RESOURCE_TYPE = "AWS::Dummy::Resource"

        def detect(self, session: boto3.Session, region: str) -> list[Finding]:
            return []

        @staticmethod
        def monthly_cost(size_gib: float, region: str) -> float:  # type: ignore[override]
            return round(max(0.0, size_gib * 0.08), 2)

        @staticmethod
        def exorcism(display_id: str, region: str, **kwargs: object) -> str:  # type: ignore[override]
            return "# REVIEW BEFORE RUNNING\n# dummy"

    det = DummyDetector()
    assert det.DETECTOR_ID == "dummy"
    assert DummyDetector.monthly_cost(100.0, "us-east-1") == 8.0
    assert DummyDetector.exorcism("vol-abc", "us-east-1").startswith("# REVIEW BEFORE RUNNING")
