"""
Tests for scan.py: region scanning, detector isolation, error handling.
"""

import pytest
import boto3
from moto import mock_aws
from botocore.exceptions import ClientError

from zombiescope.scan import scan_region, scan_all, ScanResult
from zombiescope.detectors.base import BaseDetector, Finding


class MockDetectorSuccess(BaseDetector):
    """Mock detector that always succeeds."""

    DETECTOR_ID = "mock_success"
    RESOURCE_TYPE = "AWS::Mock::Success"

    def detect(self, session, region):
        # Return one dummy finding
        return [
            Finding(
                detector_id=self.DETECTOR_ID,
                resource_type=self.RESOURCE_TYPE,
                display_id="mock-001",
                region=region,
                size_label="1 unit",
                age_days=10,
                evidence=["Test evidence"],
                monthly_cost_usd=1.0,
                cost_is_estimate=True,
                exorcism_plan="# no-op",
                coroner=None,
            )
        ]

    @staticmethod
    def monthly_cost(*args, **kwargs):
        return 1.0

    @staticmethod
    def exorcism(display_id, region, **kwargs):
        return "# no-op"


class MockDetectorFails(BaseDetector):
    """Mock detector that always raises an exception."""

    DETECTOR_ID = "mock_fails"
    RESOURCE_TYPE = "AWS::Mock::Fails"

    def detect(self, session, region):
        raise ValueError("Intentional detector failure")

    @staticmethod
    def monthly_cost(*args, **kwargs):
        return 0.0

    @staticmethod
    def exorcism(display_id, region, **kwargs):
        return "# no-op"


class MockDetectorAccessDenied(BaseDetector):
    """Mock detector that raises ClientError AccessDenied."""

    DETECTOR_ID = "mock_access_denied"
    RESOURCE_TYPE = "AWS::Mock::AccessDenied"

    def detect(self, session, region):
        error_response = {"Error": {"Code": "AccessDenied", "Message": "Access Denied"}}
        raise ClientError(error_response, "DescribeVolumes")

    @staticmethod
    def monthly_cost(*args, **kwargs):
        return 0.0

    @staticmethod
    def exorcism(display_id, region, **kwargs):
        return "# no-op"


def test_detector_isolation_one_fails():
    """One detector fails; others still return findings.
    
    Per requirement R17: each detector is isolated. If one fails,
    the findings from other detectors in that region are retained.
    """
    detectors = [MockDetectorSuccess(), MockDetectorFails(), MockDetectorSuccess()]
    
    with mock_aws():
        session = boto3.Session(region_name="us-east-1")
        findings, skipped = scan_region(session, "us-east-1", detectors)
        
        # Should have 2 findings (from the successful detectors)
        assert len(findings) == 2
        assert findings[0].detector_id == "mock_success"
        assert findings[1].detector_id == "mock_success"
        
        # No region-level skip; the region itself didn't fail
        assert skipped is None


def test_detector_isolation_access_denied():
    """AccessDenied on EVERY detector skips the region.

    Review 6, item 2: access denied on only some detectors no longer skips the
    region (see test_review6.py); the region is skipped when every detector is
    denied, because nothing in it could be read.
    """
    detectors = [
        MockDetectorAccessDenied(),
        MockDetectorAccessDenied(),
    ]
    
    with mock_aws():
        session = boto3.Session(region_name="us-east-1")
        findings, skipped = scan_region(session, "us-east-1", detectors)
        
        assert findings == []
        assert skipped is not None
        assert skipped["region"] == "us-east-1"
        assert "access denied" in skipped["reason"].lower()


def test_scan_all_multiple_regions():
    """scan_all aggregates findings across regions."""
    detectors = [MockDetectorSuccess()]
    regions = ["us-east-1", "eu-west-1"]
    
    with mock_aws():
        result = scan_all(regions, detectors, max_workers=2)
        
        assert isinstance(result, ScanResult)
        # 1 finding per region × 2 regions = 2 findings
        assert len(result.findings) == 2
        assert len(result.regions_scanned) == 2
        assert set(result.regions_scanned) == {"us-east-1", "eu-west-1"}
        assert len(result.regions_skipped) == 0


def test_scan_all_one_region_fails():
    """If one region fails, others still complete.
    
    Per R17: regional failures are recorded and scanning continues.
    """
    # Use a detector that will fail for us-east-1 due to AccessDenied,
    # but succeed for other regions.
    class ConditionalFailDetector(BaseDetector):
        DETECTOR_ID = "conditional"
        RESOURCE_TYPE = "AWS::Conditional"

        def detect(self, session, region):
            if region == "us-east-1":
                error_response = {"Error": {"Code": "AccessDenied"}}
                raise ClientError(error_response, "DescribeVolumes")
            return [
                Finding(
                    detector_id=self.DETECTOR_ID,
                    resource_type=self.RESOURCE_TYPE,
                    display_id="mock-001",
                    region=region,
                    size_label="1 unit",
                    age_days=5,
                    evidence=["Evidence"],
                    monthly_cost_usd=0.5,
                    cost_is_estimate=True,
                    exorcism_plan="# plan",
                    coroner=None,
                )
            ]

        @staticmethod
        def monthly_cost(*args, **kwargs):
            return 0.5

        @staticmethod
        def exorcism(display_id, region, **kwargs):
            return "# plan"

    detectors = [ConditionalFailDetector()]
    regions = ["us-east-1", "eu-west-1", "ap-southeast-1"]
    
    with mock_aws():
        result = scan_all(regions, detectors, max_workers=3)
        
        # 2 regions succeed, 1 fails
        assert len(result.findings) == 2
        assert len(result.regions_scanned) == 2
        assert len(result.regions_skipped) == 1
        assert result.regions_skipped[0]["region"] == "us-east-1"


def test_detector_isolation_non_critical_error():
    """A non-critical detector error (not AccessDenied) doesn't skip the region.
    
    Per design.md §9: throttling and other non-critical errors are per-detector,
    not fatal to the entire region.
    """
    detectors = [
        MockDetectorSuccess(),
        MockDetectorFails(),  # Fails with ValueError
        MockDetectorSuccess(),
    ]
    
    with mock_aws():
        session = boto3.Session(region_name="us-east-1")
        findings, skipped = scan_region(session, "us-east-1", detectors)
        
        # Region should not be skipped (skipped is None or not set)
        # We should have findings from the successful detectors
        assert skipped is None  # Non-fatal errors don't skip the region
        assert len(findings) == 2


if __name__ == "__main__":
    pytest.main([__file__, "-v"])


# ---------------------------------------------------------------------------
# Review 4, item 3: permission / auth / opt-in / connection / throttling
# errors are recorded as "region skipped" with a reason.
# ---------------------------------------------------------------------------

from unittest.mock import MagicMock, patch

from botocore.exceptions import ConnectTimeoutError, EndpointConnectionError

from zombiescope.detectors.elastic_ip import ElasticIpDetector


class _RaisingDetector(BaseDetector):
    DETECTOR_ID = "raising"
    RESOURCE_TYPE = "AWS::Mock::Raising"

    def __init__(self, exc: Exception) -> None:
        self.exc = exc

    def detect(self, session, region):
        raise self.exc

    @staticmethod
    def monthly_cost(*args, **kwargs):
        return 0.0

    @staticmethod
    def exorcism(display_id, region, **kwargs):
        return "# no-op"


def _client_error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": code}}, "DescribeVolumes")


@pytest.mark.parametrize(
    "code, expected",
    [
        ("AccessDenied", "access denied"),
        ("AccessDeniedException", "access denied"),
        ("UnauthorizedOperation", "access denied"),
        ("AuthFailure", "authentication failed"),
        ("InvalidClientTokenId", "authentication failed"),
        ("OptInRequired", "region not enabled"),
        ("Throttling", "throttled"),
        ("ThrottlingException", "throttled"),
        ("RequestLimitExceeded", "throttled"),
        ("TooManyRequestsException", "throttled"),
    ],
)
def test_region_skipped_for_error_code(code: str, expected: str) -> None:
    """Every detector fails with the code, so nothing in the region was read."""
    session = MagicMock()
    findings, skipped = scan_region(
        session,
        "eu-west-1",
        [_RaisingDetector(_client_error(code)), _RaisingDetector(_client_error(code))],
    )
    assert skipped is not None
    assert skipped["region"] == "eu-west-1"
    assert expected in skipped["reason"]
    assert code in skipped["reason"]
    assert findings == []


@pytest.mark.parametrize("code", ["AuthFailure", "InvalidClientTokenId", "OptInRequired"])
def test_auth_and_opt_in_skip_region_at_once(code: str) -> None:
    """Auth and opt-in errors affect the whole region: later detectors do not run."""
    findings, skipped = scan_region(
        MagicMock(), "eu-west-1", [_RaisingDetector(_client_error(code)), MockDetectorSuccess()]
    )
    assert skipped is not None
    assert code in skipped["reason"]
    assert findings == []


@pytest.mark.parametrize(
    "exc",
    [
        EndpointConnectionError(endpoint_url="https://ec2.xx-east-9.amazonaws.com"),
        ConnectTimeoutError(endpoint_url="https://ec2.xx-east-9.amazonaws.com"),
    ],
)
def test_region_skipped_for_connection_errors(exc: Exception) -> None:
    findings, skipped = scan_region(MagicMock(), "xx-east-9", [_RaisingDetector(exc)])
    assert skipped is not None
    assert "endpoint unreachable" in skipped["reason"]
    assert type(exc).__name__ in skipped["reason"]


def test_region_scanned_for_other_client_error() -> None:
    """An unrelated error code still affects only that detector."""
    findings, skipped = scan_region(
        MagicMock(),
        "us-east-1",
        [_RaisingDetector(_client_error("InvalidParameterValue")), MockDetectorSuccess()],
    )
    assert skipped is None
    assert len(findings) == 1


def test_scan_all_records_unauthorized_region_as_skipped() -> None:
    with mock_aws():
        result = scan_all(
            ["us-east-1"], [_RaisingDetector(_client_error("UnauthorizedOperation"))]
        )
    assert result.regions_scanned == []
    assert result.regions_skipped[0]["region"] == "us-east-1"
    assert "UnauthorizedOperation" in result.regions_skipped[0]["reason"]


def _session_with_ec2(ec2: MagicMock) -> MagicMock:
    session = MagicMock()
    session.client.return_value = ec2
    return session


def test_throttling_is_retried_by_detector_calls() -> None:
    """A detector's AWS call is retried on throttling and then succeeds."""
    ec2 = MagicMock()
    ec2.describe_addresses.side_effect = [
        _client_error("RequestLimitExceeded"),
        _client_error("Throttling"),
        {"Addresses": [{"AllocationId": "eipalloc-1", "PublicIp": "203.0.113.1", "Domain": "vpc"}]},
    ]
    with patch("time.sleep") as sleep:
        findings, skipped = scan_region(
            _session_with_ec2(ec2), "us-east-1", [ElasticIpDetector()]
        )
    assert skipped is None
    assert len(findings) == 1
    assert ec2.describe_addresses.call_count == 3
    assert sleep.call_count == 2


def test_persistent_throttling_skips_region() -> None:
    """Throttling that outlasts the retries records the region as skipped."""
    ec2 = MagicMock()
    ec2.describe_addresses.side_effect = _client_error("RequestLimitExceeded")
    with patch("time.sleep"):
        findings, skipped = scan_region(
            _session_with_ec2(ec2), "us-east-1", [ElasticIpDetector()]
        )
    assert ec2.describe_addresses.call_count == 6  # 1 call + 5 retries
    assert skipped is not None
    assert "throttled" in skipped["reason"]
    assert "RequestLimitExceeded" in skipped["reason"]
