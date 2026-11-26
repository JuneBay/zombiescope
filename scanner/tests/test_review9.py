"""
Ninth review: CloudWatch status codes, static ALB actions with target groups,
Classic LB rule, credential and authentication failures, regions where every
check failed, stop timestamps, 12-character redacted ids.

Only stubbed clients are used. No test calls AWS.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import botocore.exceptions
import pytest
from botocore.exceptions import ClientError, SSOError

from zombiescope import cli
from zombiescope.detectors.base import BaseDetector, Finding
from zombiescope.detectors.load_balancer import CLB_RESOURCE_TYPE, LoadBalancerDetector
from zombiescope.detectors.nat_gateway import NatGatewayDetector
from zombiescope.detectors.stopped_instance import StoppedInstanceDetector
from zombiescope.coroner.rule_based import RuleBasedCoroner
from zombiescope.redact import make_display_id
from zombiescope.scan import (
    AuthenticationFailedError,
    CREDENTIAL_ERRORS,
    scan_all,
    scan_region,
)

from .test_review7 import _FIXED, _REDIRECT, _TG, _detect, _FakeElbv2, _lb
from .scaling_stub import EC2_META, EMPTY_SCALING, SCALING_SERVICES
from .test_review8 import (  # noqa: F401  (real_age_floors is a fixture)
    _FakeEc2,
    _instance,
    _RaisingDetector,
    _Session,
    real_age_floors,
)

REGION = "us-east-1"
MIB = 1024 * 1024


class _Quiet(BaseDetector):
    DETECTOR_ID = "quiet"
    RESOURCE_TYPE = "AWS::Mock::Quiet"

    def detect(self, session: Any, region: str, redact: bool = True) -> list[Finding]:
        return []

    @staticmethod
    def monthly_cost(*args: Any, **kwargs: Any) -> float:
        return 0.0

    @staticmethod
    def exorcism(*args: Any, **kwargs: Any) -> str:
        return ""


# ---------------------------------------------------------------------------
# Item 1: NAT gateway, CloudWatch status codes and paging
# ---------------------------------------------------------------------------


class _Pager:
    def __init__(self, fn: Any) -> None:
        self._fn = fn

    def paginate(self, **kwargs: Any):
        yield self._fn(**kwargs)


class _NatEc2:
    meta = EC2_META  # the detector reads the botocore model (fourteenth review)

    def get_paginator(self, name: str) -> _Pager:
        nat = {
            "NatGatewayId": "nat-0abc",
            "State": "available",
            "CreateTime": datetime.now(timezone.utc),
            "NatGatewayAddresses": [],
            "Tags": [],
        }
        return _Pager(lambda **kw: {"NatGateways": [nat]})


class _FakeCw:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def get_metric_data(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return self.responses.pop(0)


class _NatSession:
    def __init__(self, cw: _FakeCw) -> None:
        self._cw = cw

    def client(self, name: str, region_name: str | None = None) -> Any:
        return _NatEc2() if name == "ec2" else self._cw


def _nat_detect(responses: list[dict[str, Any]]) -> list[Finding]:
    return NatGatewayDetector().detect(_NatSession(_FakeCw(responses)), REGION)  # type: ignore[arg-type]


def _result(status: str, values: list[float]) -> dict[str, Any]:
    return {"Id": "nat_bytes", "StatusCode": status, "Values": values}


@pytest.mark.parametrize("status", ["InternalError", "Forbidden", "PartialData"])
def test_nat_incomplete_cloudwatch_result_raises_and_no_finding(status: str) -> None:
    with pytest.raises(RuntimeError):
        _nat_detect([{"MetricDataResults": [_result(status, [])]}])
    failed: list[dict[str, str]] = []
    session = _NatSession(_FakeCw([{"MetricDataResults": [_result(status, [])]}]))
    findings, skipped = scan_region(
        session, REGION, [NatGatewayDetector(), _Quiet()], failed=failed  # type: ignore[arg-type]
    )
    assert findings == []
    assert skipped is None
    assert [f["detector_id"] for f in failed] == ["nat_gateway"]


def test_nat_empty_metric_data_results_raises_and_is_a_failed_detector() -> None:
    with pytest.raises(RuntimeError):
        _nat_detect([{"MetricDataResults": []}])
    failed: list[dict[str, str]] = []
    session = _NatSession(_FakeCw([{"MetricDataResults": []}]))
    findings, _ = scan_region(
        session, REGION, [NatGatewayDetector(), _Quiet()], failed=failed  # type: ignore[arg-type]
    )
    assert findings == []
    assert [f["detector_id"] for f in failed] == ["nat_gateway"]


def test_nat_follows_next_token_and_sums_pages() -> None:
    cw = _FakeCw(
        [
            {
                "MetricDataResults": [_result("PartialData", [0.0])],
                "NextToken": "t1",
            },
            {"MetricDataResults": [_result("Complete", [5.0 * MIB])]},
        ]
    )
    # PartialData with a NextToken means more points follow: read page 2.
    findings = NatGatewayDetector().detect(_NatSession(cw), REGION)  # type: ignore[arg-type]
    assert findings == []  # 5 MiB on page 2 is above the threshold
    assert len(cw.calls) == 2
    assert cw.calls[1]["NextToken"] == "t1"

    cw = _FakeCw(
        [
            {"MetricDataResults": [_result("Complete", [10.0])], "NextToken": "t1"},
            {"MetricDataResults": [_result("Complete", [5.0 * MIB])]},
        ]
    )
    findings = NatGatewayDetector().detect(_NatSession(cw), REGION)  # type: ignore[arg-type]
    assert findings == []  # 5 MiB on page 2 is above the threshold
    assert len(cw.calls) == 2
    assert cw.calls[1]["NextToken"] == "t1"
    assert "NextToken" not in cw.calls[0]


def test_nat_complete_with_no_values_is_still_a_finding() -> None:
    findings = _nat_detect([{"MetricDataResults": [_result("Complete", [])]}])
    assert len(findings) == 1


def test_nat_partial_data_on_second_page_raises() -> None:
    cw = _FakeCw(
        [
            {"MetricDataResults": [_result("Complete", [0.0])], "NextToken": "t1"},
            {"MetricDataResults": [_result("PartialData", [])]},
        ]
    )
    with pytest.raises(RuntimeError):
        NatGatewayDetector().detect(_NatSession(cw), REGION)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Item 2: ALB with static actions and target groups
# ---------------------------------------------------------------------------


def _alb_with(
    default_actions: list[dict[str, Any]], health: list[dict[str, Any]]
) -> _FakeElbv2:
    client = _FakeElbv2([_lb()], _TG, health)
    client.listeners = [{"ListenerArn": "arn:l/1", "DefaultActions": default_actions}]
    client.rules = []
    return client


def test_alb_one_empty_target_group_and_fixed_response_is_no_finding() -> None:
    assert _detect(_alb_with([_FIXED], [])) == []


def test_alb_only_unused_target_and_redirect_is_no_finding() -> None:
    health = [{"Target": {"Id": "i-1"}, "TargetHealth": {"State": "unused"}}]
    assert _detect(_alb_with([_REDIRECT], health)) == []


def test_alb_one_empty_target_group_and_forward_only_is_a_finding() -> None:
    findings = _detect(_alb_with([{"Type": "forward"}], []))
    assert len(findings) == 1


# ---------------------------------------------------------------------------
# Item 3: Classic load balancer rule
# ---------------------------------------------------------------------------


class _FakeElb:
    def __init__(self, instances: list[str], states: list[str]) -> None:
        self.instances = instances
        self.states = states

    def get_paginator(self, name: str) -> _Pager:
        lb = {
            "LoadBalancerName": "classic",
            "Instances": [{"InstanceId": i} for i in self.instances],
        }
        return _Pager(lambda **kw: {"LoadBalancerDescriptions": [lb]})

    def describe_tags(self, **kwargs: Any) -> dict[str, Any]:
        return {"TagDescriptions": [{"Tags": []}]}

    def describe_instance_health(self, **kwargs: Any) -> dict[str, Any]:
        return {
            "InstanceStates": [
                {"InstanceId": i, "State": s}
                for i, s in zip(self.instances, self.states)
            ]
        }


class _ElbSession:
    def __init__(self, client: Any) -> None:
        self._client = client

    def client(self, name: str, region_name: str | None = None) -> Any:
        if name in SCALING_SERVICES:
            return EMPTY_SCALING
        return self._client


def _clb(instances: list[str], states: list[str]) -> list[Finding]:
    return LoadBalancerDetector()._detect_clb(  # type: ignore[arg-type]
        _ElbSession(_FakeElb(instances, states)), REGION
    )


def test_clb_with_all_instances_out_of_service_is_no_finding() -> None:
    assert _clb(["i-1", "i-2"], ["OutOfService", "OutOfService"]) == []


def test_clb_with_zero_instances_is_a_finding() -> None:
    findings = _clb([], [])
    assert len(findings) == 1
    assert "Registered instances: 0" in findings[0].evidence
    assert "Healthy instances (InService): 0" in findings[0].evidence
    assert findings[0].resource_type == CLB_RESOURCE_TYPE


def test_clb_plan_and_coroner_talk_about_instances_not_target_groups() -> None:
    finding = _clb([], [])[0]
    assert "no registered instances" in finding.exorcism_plan
    assert "target group" not in finding.exorcism_plan.lower()
    text = RuleBasedCoroner().explain(finding)
    joined = text["cause_of_death"] + " ".join(text["check_first"])
    assert "registered instances" in joined
    assert "target group" not in joined.lower()


# ---------------------------------------------------------------------------
# Item 4: login and SSO provider errors stop the scan
# ---------------------------------------------------------------------------

# The 'aws login' provider errors exist only in newer botocore releases (not in
# 1.34.0, the declared minimum); scan.py looks them up with getattr, so here
# they are tested whenever the installed botocore has them.
_LOGIN_EXCS: list[BaseException] = [SSOError()]
if hasattr(botocore.exceptions, "LoginRefreshRequired"):
    _LOGIN_EXCS.append(botocore.exceptions.LoginRefreshRequired())
if hasattr(botocore.exceptions, "LoginTokenLoadError"):
    _LOGIN_EXCS.append(botocore.exceptions.LoginTokenLoadError(error_msg="no token"))


@pytest.mark.parametrize("exc", _LOGIN_EXCS, ids=lambda e: type(e).__name__)
def test_login_errors_are_credential_errors(exc: BaseException) -> None:
    assert isinstance(exc, CREDENTIAL_ERRORS)


def _run_cli(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, detectors: list[Any], regions: str
) -> Path:
    out = tmp_path / "report.json"
    monkeypatch.setattr(cli, "DETECTORS", detectors)
    monkeypatch.setattr(
        "sys.argv", ["zombiescope", "scan", "--regions", regions, "--out", str(out)]
    )
    return out


@pytest.mark.parametrize("exc", _LOGIN_EXCS, ids=lambda e: type(e).__name__)
def test_cli_login_errors_exit_1_without_report(
    exc: BaseException,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = _run_cli(monkeypatch, tmp_path, [_RaisingDetector(exc)], REGION)
    with pytest.raises(SystemExit) as info:
        cli.main()
    assert info.value.code == 1
    assert not out.exists()
    err = capsys.readouterr().err
    assert "missing or expired" in err
    assert "aws login" in err and "aws sso login" in err


# ---------------------------------------------------------------------------
# Item 5: authentication-failure codes stop the scan
# ---------------------------------------------------------------------------

_AUTH_CODES = [
    "ExpiredToken",
    "ExpiredTokenException",
    "RequestExpired",
    "InvalidClientTokenId",
    "AuthFailure",
    "UnrecognizedClientException",
]


def _ce(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": code}}, "DescribeVolumes")


@pytest.mark.parametrize("code", _AUTH_CODES)
def test_scan_all_raises_when_every_region_has_an_auth_failure(code: str) -> None:
    with pytest.raises(AuthenticationFailedError):
        scan_all(["us-east-1", "eu-west-1"], [_RaisingDetector(_ce(code))])  # type: ignore[list-item]


@pytest.mark.parametrize("code", _AUTH_CODES)
def test_cli_auth_failure_codes_exit_1_without_report(
    code: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = _run_cli(
        monkeypatch, tmp_path, [_RaisingDetector(_ce(code))], "us-east-1,eu-west-1"
    )
    with pytest.raises(SystemExit) as info:
        cli.main()
    assert info.value.code == 1
    assert not out.exists()
    assert "missing or expired" in capsys.readouterr().err


def test_signature_mismatch_still_only_skips_the_region() -> None:
    result = scan_all([REGION], [_RaisingDetector(_ce("SignatureDoesNotMatch"))])  # type: ignore[list-item]
    assert result.regions_scanned == []
    assert result.regions_skipped[0]["reason"] == "authentication failed (SignatureDoesNotMatch)"


# ---------------------------------------------------------------------------
# Item 6: a region where every check failed is skipped
# ---------------------------------------------------------------------------


def _six_failing() -> list[Any]:
    return [_RaisingDetector(_ce("InternalError")) for _ in range(6)]


def test_region_where_every_check_failed_is_skipped_not_scanned() -> None:
    result = scan_all(["us-east-1", "eu-west-1"], _six_failing())  # type: ignore[arg-type]
    assert result.regions_scanned == []
    assert sorted(s["region"] for s in result.regions_skipped) == ["eu-west-1", "us-east-1"]
    for s in result.regions_skipped:
        assert s["reason"].startswith("every check failed")
        assert "InternalError" in s["reason"]
    assert len(result.detectors_failed) == 12


def test_cli_exits_1_but_writes_report_when_nothing_was_scanned(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = _run_cli(monkeypatch, tmp_path, _six_failing(), "us-east-1,eu-west-1")
    with pytest.raises(SystemExit) as info:
        cli.main()
    assert info.value.code == 1
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["meta"]["regions_scanned"] == []
    assert len(report["meta"]["regions_skipped"]) == 2
    assert len(report["meta"]["detectors_failed"]) == 12
    assert "Nothing was scanned" in capsys.readouterr().err


def test_one_failed_check_among_working_ones_keeps_region_scanned() -> None:
    failed: list[dict[str, str]] = []
    _, skipped = scan_region(
        None,  # type: ignore[arg-type]
        REGION,
        [_RaisingDetector(_ce("InternalError")), _Quiet()],  # type: ignore[list-item]
        failed=failed,
    )
    assert skipped is None
    assert len(failed) == 1


# ---------------------------------------------------------------------------
# Item 7: stop timestamp keeps the time of day
# ---------------------------------------------------------------------------


def _stopped(instances: list[dict[str, Any]]) -> list[Finding]:
    ec2 = _FakeEc2()
    ec2.instances = instances
    ec2.existing_volumes = [{"VolumeId": "vol-1", "Size": 8, "VolumeType": "gp3"}]
    return StoppedInstanceDetector().detect(_Session(ec2), REGION)  # type: ignore[arg-type]


def test_stopped_13_days_23_hours_ago_is_skipped(real_age_floors: None) -> None:
    assert _stopped([_instance("i-a", 13 + 23 / 24)]) == []


def test_stopped_14_days_1_hour_ago_is_found(real_age_floors: None) -> None:
    assert len(_stopped([_instance("i-b", 14 + 1 / 24)])) == 1


# ---------------------------------------------------------------------------
# Item 8: 12-hex display ids
# ---------------------------------------------------------------------------


def test_display_id_has_12_hex_characters() -> None:
    assert re.fullmatch(r"vol-[0-9a-f]{12}", make_display_id("vol-0abc", "vol"))
