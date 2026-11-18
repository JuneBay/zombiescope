"""
Tests for report.py: ReportBuilder, schema validation, redaction.
"""

import json
import re
import tempfile
from pathlib import Path

import pytest
import jsonschema

from zombiescope.report import ReportBuilder, _validate_against_schema
from zombiescope.detectors.base import Finding


def create_sample_finding(
    detector_id="test_detector",
    display_id="vol-abc123",
    region="us-east-1",
) -> Finding:
    """Create a sample Finding for testing."""
    return Finding(
        detector_id=detector_id,
        resource_type="AWS::EC2::Volume",
        display_id=display_id,
        region=region,
        size_label="100 GiB",
        age_days=30,
        evidence=["Test evidence"],
        monthly_cost_usd=10.00,
        cost_is_estimate=True,
        exorcism_plan="# REVIEW BEFORE RUNNING\naws ec2 delete-volume",
        coroner=None,
    )


def test_report_builder_valid_report():
    """ReportBuilder.write() creates a valid report file."""
    findings = [
        create_sample_finding(),
        create_sample_finding(detector_id="test_detector_2", display_id="vol-def456"),
    ]
    
    builder = ReportBuilder(
        findings=findings,
        regions_scanned=["us-east-1"],
        regions_skipped=[],
        coroner=None,
        redacted=True,
    )
    
    with tempfile.TemporaryDirectory() as tmpdir:
        out_path = Path(tmpdir) / "report.json"
        builder.write(out_path)
        
        assert out_path.exists()
        
        # Load and validate
        report = json.loads(out_path.read_text())
        assert report["schema_version"] == "1.0.0"
        assert len(report["findings"]) == 2
        assert report["meta"]["redacted"] is True
        assert report["meta"]["coroner_enabled"] is False
        
        # Validate against schema
        _validate_against_schema(report)


def test_report_builder_refuses_invalid():
    """ReportBuilder.validate() aborts if the report is invalid."""
    # Create an invalid finding (missing required 'evidence')
    invalid_finding = Finding(
        detector_id="test",
        resource_type="AWS::EC2::Volume",
        display_id="vol-123",
        region="us-east-1",
        size_label="100 GiB",
        age_days=30,
        evidence=[],  # INVALID: must have at least 1 item per schema
        monthly_cost_usd=10.0,
        cost_is_estimate=True,
        exorcism_plan="# plan",
        coroner=None,
    )
    
    builder = ReportBuilder(
        findings=[invalid_finding],
        regions_scanned=["us-east-1"],
        regions_skipped=[],
        coroner=None,
        redacted=True,
    )
    
    # validate() should exit with code 1 due to schema violation
    with pytest.raises(SystemExit) as exc_info:
        builder.validate()
    assert exc_info.value.code == 1


def test_report_meta_no_arn_or_account():
    """Report meta never contains ARN, account, or 12-digit account ID."""
    findings = [create_sample_finding()]
    
    builder = ReportBuilder(
        findings=findings,
        regions_scanned=["us-east-1"],
        regions_skipped=[{"region": "eu-west-1", "reason": "access denied"}],
        coroner=None,
        redacted=True,
    )
    
    report = builder.build()
    meta_str = json.dumps(report["meta"])
    
    # Check for ARNs (format: arn:aws:...)
    assert "arn:" not in meta_str.lower(), "Meta should not contain ARN prefixes"
    
    # Check for word 'account'
    assert "account" not in meta_str.lower(), "Meta should not contain 'account' keyword"
    
    # Check for 12-digit numbers (AWS account ID pattern)
    # This is a simple regex check; a real implementation might be more strict
    account_id_pattern = r"\b\d{12}\b"
    assert not re.search(account_id_pattern, meta_str), "Meta should not contain 12-digit account IDs"


def test_report_builder_with_regions_skipped():
    """Report correctly records regions_skipped."""
    findings = []
    
    builder = ReportBuilder(
        findings=findings,
        regions_scanned=["us-east-1", "eu-west-1"],
        regions_skipped=[
            {"region": "ap-south-1", "reason": "access denied"},
            {"region": "ap-southeast-1", "reason": "endpoint unreachable"},
        ],
        coroner=None,
        redacted=True,
    )
    
    with tempfile.TemporaryDirectory() as tmpdir:
        out_path = Path(tmpdir) / "report.json"
        builder.write(out_path)
        
        report = json.loads(out_path.read_text())
        assert len(report["meta"]["regions_scanned"]) == 2
        assert len(report["meta"]["regions_skipped"]) == 2


def test_report_builder_coroner_enabled():
    """ReportBuilder correctly sets coroner_enabled flag."""
    findings = []
    
    # Mock coroner object
    class MockCoroner:
        def explain(self, finding):
            return {
                "cause_of_death": "Test cause",
                "risk": "Test risk",
                "check_first": ["Check 1"],
            }
    
    coroner = MockCoroner()
    
    builder = ReportBuilder(
        findings=[],
        regions_scanned=[],
        regions_skipped=[],
        coroner=coroner,
        redacted=True,
    )
    
    report = builder.build()
    assert report["meta"]["coroner_enabled"] is True


def test_report_finding_fields_complete():
    """Every finding in the report has all required fields."""
    findings = [create_sample_finding()]
    
    builder = ReportBuilder(
        findings=findings,
        regions_scanned=["us-east-1"],
        regions_skipped=[],
        coroner=None,
        redacted=True,
    )
    
    with tempfile.TemporaryDirectory() as tmpdir:
        out_path = Path(tmpdir) / "report.json"
        builder.write(out_path)
        
        report = json.loads(out_path.read_text())
        finding = report["findings"][0]
        
        required_keys = {
            "detector_id",
            "resource_type",
            "display_id",
            "region",
            "size_label",
            "age_days",
            "evidence",
            "monthly_cost_usd",
            "cost_is_estimate",
            "exorcism_plan",
            "coroner",
        }
        assert set(finding.keys()) == required_keys


def test_report_builder_no_additional_properties():
    """Meta object has no additional properties beyond schema."""
    findings = []
    
    builder = ReportBuilder(
        findings=findings,
        regions_scanned=["us-east-1"],
        regions_skipped=[],
        coroner=None,
        redacted=True,
    )
    
    report = builder.build()
    
    # Build should only include expected keys
    expected_meta_keys = {
        "scanned_at",
        "scanner_version",
        "regions_scanned",
        "regions_skipped",
        "coroner_enabled",
        "redacted",
    }
    assert set(report["meta"].keys()) == expected_meta_keys


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
