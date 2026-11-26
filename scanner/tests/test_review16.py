"""
Sixteenth round (fifteenth independent review): Multi-Attach volumes, Spot plan
and coroner, NAT coroner and evidence, service-managed Elastic IPs on an older
botocore, Elastic IP coroner causes, one savings rule in the scan.

No test calls AWS: moto or stubbed clients only.
"""

from __future__ import annotations

from typing import Any

import pytest

import zombiescope.detectors.base as base
from zombiescope.coroner.rule_based import RuleBasedCoroner
from zombiescope.detectors.base import (
    NO_COMMAND_EVIDENCE,
    BaseDetector,
    Finding,
    has_runnable_command,
)
from zombiescope.detectors.nat_gateway import NatGatewayDetector
from zombiescope.detectors.stopped_instance import StoppedInstanceDetector
from zombiescope.scan import scan_region

from .scaling_stub import EMPTY_SCALING, SCALING_SERVICES
from .test_review8 import REGION, _FakeEc2, _instance
from .test_review14 import _nat
from .test_review15 import (
    REAL_BOTOCORE_VERSION,
    _address,
    _eip_findings,
    _meta_without,
    _NatSess,
    _spot,
    _stopped,
)


@pytest.fixture(autouse=True)
def _fresh_model_warnings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(base, "_model_warnings_shown", set())


# ---------------------------------------------------------------------------
# Item 1: Multi-Attach volumes on a stopped instance
# ---------------------------------------------------------------------------

SHARED = "vol-bigshared01"

# Item 1(a) of the eighteenth round (EBS user guide, Multi-Attach, "Considerations
# and limitations").
SHARED_SENTENCE = (
    f"Volume {SHARED} is also attached to 1 other instance(s) (Multi-Attach). "
    "AWS deletes a Multi-Attach volume on termination if the last attached "
    "instance is terminated and that instance is configured to delete it; when "
    "the instances have different settings, the last attached instance's setting "
    "decides. This plan snapshots it first and has no delete-volume command for "
    "it, so terminating the instances it is attached to may delete it or leave "
    "it (still billed). AWS advises enabling or disabling delete on termination "
    "for all of the instances it is attached to, for predictable behavior. Its "
    "cost is not counted because terminating this instance may not free it."
)


def _two_volume_instance() -> dict[str, Any]:
    inst = _instance("i-main", 40)
    inst["BlockDeviceMappings"] = [
        {"DeviceName": "/dev/xvda", "Ebs": {"VolumeId": "vol-root", "DeleteOnTermination": True}},
        {"DeviceName": "/dev/sdf", "Ebs": {"VolumeId": SHARED, "DeleteOnTermination": False}},
    ]
    return inst


def _detect_stopped(
    instance: dict[str, Any], volumes: list[dict[str, Any]], redact: bool = False
) -> list[Finding]:
    ec2 = _FakeEc2()
    ec2.instances = [instance]
    ec2.existing_volumes = volumes

    class _Sess:
        def client(self, name: str, region_name: str | None = None) -> Any:
            return EMPTY_SCALING if name in SCALING_SERVICES else ec2

    return StoppedInstanceDetector().detect(_Sess(), REGION, redact=redact)  # type: ignore[arg-type]


def _root(attachments: list[str] | None = None) -> dict[str, Any]:
    return {
        "VolumeId": "vol-root",
        "Size": 8,
        "VolumeType": "gp3",
        "Attachments": [{"InstanceId": i, "State": "attached"} for i in (attachments or ["i-main"])],
    }


def _shared(others: list[str]) -> dict[str, Any]:
    return {
        "VolumeId": SHARED,
        "Size": 500,
        "VolumeType": "io2",
        "MultiAttachEnabled": True,
        "Attachments": [{"InstanceId": i, "State": "attached"} for i in ["i-main", *others]],
    }


def _aws_lines(plan: str) -> list[str]:
    """Every non-comment line of the plan (commands and their continuation lines)."""
    return [ln for ln in plan.splitlines() if ln.strip() and not ln.strip().startswith("#")]


def test_shared_volume_is_left_out_of_cost_snapshots_and_deletes() -> None:
    [finding] = _detect_stopped(_two_volume_instance(), [_root(), _shared(["i-running"])])
    assert finding.monthly_cost_usd == StoppedInstanceDetector.monthly_cost([8.0], ["gp3"], REGION)
    plan = finding.exorcism_plan
    assert "create-snapshot" in plan
    assert "aws ec2 delete-volume" not in plan  # the only DeleteOnTermination=false volume is shared
    assert "Terminating this instance does not delete it" not in plan
    assert f"--volume-id {SHARED}" in plan.split("aws ec2 terminate-instances")[0]
    assert plan.count("aws ec2 create-snapshot") == 2
    comment = "# " + SHARED_SENTENCE
    assert comment in plan
    assert any(SHARED in e and "Multi-Attach" in e for e in finding.evidence)
    assert all("Terminating this instance does not delete it" not in e for e in finding.evidence)
    assert "Attached EBS volumes: 2" in finding.evidence
    assert "Attached storage not shared with other instances: 8 GiB" in finding.evidence
    assert "Not counted: 500 GiB on 1 volume(s) also attached to other instances." in finding.evidence
    assert any(ln.startswith("aws ec2 terminate-instances") for ln in _aws_lines(plan))


def test_two_stopped_instances_sharing_a_volume_both_snapshot_it() -> None:
    for name, other in (("i-main", "i-b"), ("i-main", "i-a")):
        inst = _two_volume_instance()
        inst["InstanceId"] = name
        [finding] = _detect_stopped(inst, [_root(), _shared([other])])
        plan = finding.exorcism_plan
        before = plan.split("aws ec2 terminate-instances")[0]
        assert f"--volume-id {SHARED}" in before
        assert "aws ec2 delete-volume" not in plan
        assert "Terminating this instance does not delete it" not in plan
        assert finding.monthly_cost_usd == StoppedInstanceDetector.monthly_cost(
            [8.0], ["gp3"], REGION
        )


def test_shared_volume_with_detaching_other_attachment_gets_the_same_plan() -> None:
    vol = _shared(["i-other"])
    vol["Attachments"][1]["State"] = "detaching"
    [finding] = _detect_stopped(_two_volume_instance(), [_root(), vol])
    plan = finding.exorcism_plan
    assert f"--volume-id {SHARED}" in plan.split("aws ec2 terminate-instances")[0]
    assert "aws ec2 delete-volume" not in plan
    assert "Not counted: 500 GiB on 1 volume(s) also attached to other instances." in finding.evidence


def test_volume_attached_only_to_this_instance_is_unchanged() -> None:
    only_here = _shared([])
    only_here["Attachments"] = [{"InstanceId": "i-main", "State": "attached"}]
    [finding] = _detect_stopped(_two_volume_instance(), [_root(), only_here])
    assert finding.monthly_cost_usd == StoppedInstanceDetector.monthly_cost(
        [8.0, 500.0], ["gp3", "io2"], REGION
    )
    assert any(SHARED in ln for ln in _aws_lines(finding.exorcism_plan))
    assert "delete-volume" in finding.exorcism_plan
    assert "Multi-Attach" not in finding.exorcism_plan
    assert all("Multi-Attach" not in e for e in finding.evidence)


def test_shared_volume_id_is_hashed_when_redacted() -> None:
    [finding] = _detect_stopped(
        _two_volume_instance(), [_root(), _shared(["i-a", "i-b"])], redact=True
    )
    assert SHARED not in finding.exorcism_plan
    assert all(SHARED not in e for e in finding.evidence)
    assert "is also attached to 2 other instance(s) (Multi-Attach)" in finding.exorcism_plan


def test_every_volume_shared_costs_nothing_and_keeps_terminate() -> None:
    inst = _instance("i-main", 40)
    inst["BlockDeviceMappings"] = [
        {"DeviceName": "/dev/sdf", "Ebs": {"VolumeId": SHARED, "DeleteOnTermination": True}}
    ]
    [finding] = _detect_stopped(inst, [_shared(["i-running"])])
    assert finding.monthly_cost_usd == 0.0
    assert "Cost not counted: every volume of this instance is also attached to another instance." in finding.evidence
    assert any(ln.startswith("aws ec2 terminate-instances") for ln in _aws_lines(finding.exorcism_plan))
    assert f"--volume-id {SHARED}" in finding.exorcism_plan.split("aws ec2 terminate-instances")[0]
    assert "aws ec2 delete-volume" not in finding.exorcism_plan
    cause = RuleBasedCoroner().explain(finding)["cause_of_death"]
    assert cause == (
        f"This EC2 instance has been stopped for {finding.age_days} days. Every EBS "
        "volume attached to it is also attached to another instance (Multi-Attach), "
        "so terminating it may not lower the storage bill."
    )
    risk = RuleBasedCoroner().explain(finding)["risk"]
    assert (
        "A volume also attached to another instance is snapshotted first. The plan "
        "has no delete-volume command for it; AWS deletes it on termination if the "
        "last attached instance is terminated and is set to delete it, so it may "
        "be deleted or left (still billed)."
    ) in risk  # nineteenth round: CreateSnapshot sentences now follow it


# ---------------------------------------------------------------------------
# Items 2 and 3: Spot plan and coroner
# ---------------------------------------------------------------------------


def test_spot_plan_has_the_five_comment_lines_and_no_command() -> None:
    [finding] = _stopped([_spot()], redact=False)
    plan = finding.exorcism_plan
    assert not has_runnable_command(plan)
    assert "cancel the request first" not in plan
    assert "# AWS: the request of a stopped Spot Instance is disabled (or cancelled if it expired).\n" in plan
    assert plan.rstrip().endswith("# No command is given.")


def test_spot_coroner_risk_does_not_claim_a_snapshot() -> None:
    [finding] = _stopped([_spot()], redact=False)
    out = RuleBasedCoroner().explain(finding)
    assert "The plan snapshots" not in out["risk"]
    assert out["risk"] == (
        "No command is given for a Spot Instance. Cancelling its request terminates "
        "the stopped instance and deletes the volumes set to delete on termination; "
        "terminating it re-opens a persistent request. Snapshot the volumes you need first."
    )
    assert "Check the state of the Spot Instance request." in out["check_first"]
    [od] = _stopped([_instance("i-od", 40)], redact=False)
    assert "The plan snapshots every attached volume" in RuleBasedCoroner().explain(od)["risk"]


# ---------------------------------------------------------------------------
# Item 4 and 10: NAT coroner and evidence
# ---------------------------------------------------------------------------


class _ValuesCw:
    def __init__(self, values: list[float]) -> None:
        self.values = values

    def get_metric_data(self, **kwargs: Any) -> dict[str, Any]:
        return {
            "MetricDataResults": [
                {"Id": "nat_bytes", "StatusCode": "Complete", "Values": self.values}
            ]
        }


def _nat_findings(values: list[float]) -> list[Finding]:
    session = _NatSess(_nat())
    session.cw = _ValuesCw(values)  # type: ignore[assignment]
    return NatGatewayDetector().detect(session, REGION)  # type: ignore[arg-type]


def test_nat_empty_values_say_no_datapoints_were_returned() -> None:
    [finding] = _nat_findings([])
    assert "No BytesOutToDestination datapoints were returned for the past 14 days." in finding.evidence
    assert all(not e.startswith("Bytes out to destination") for e in finding.evidence)
    assert finding.monthly_cost_usd == 0.0
    assert not has_runnable_command(finding.exorcism_plan)
    assert (
        "# No BytesOutToDestination datapoints were returned for the past 14 days, so "
        "the traffic is not known. No delete command is given." in finding.exorcism_plan
    )
    assert "# aws ec2 delete-nat-gateway" in finding.exorcism_plan
    cause = RuleBasedCoroner().explain(finding)["cause_of_death"]
    assert cause == (
        "CloudWatch returned no BytesOutToDestination datapoints for this NAT gateway "
        "for the past 14 days, so how much traffic went through it is not known. "
        "Check whether anything still routes through it."
    )
    assert "Less than 1 MiB" not in cause and "virtually no" not in cause


def test_nat_with_values_keeps_runnable_delete_and_cost() -> None:
    [finding] = _nat_findings([100.0])
    assert has_runnable_command(finding.exorcism_plan)
    assert finding.monthly_cost_usd == NatGatewayDetector.monthly_cost(REGION)


def test_nat_with_values_keeps_the_byte_line() -> None:
    [finding] = _nat_findings([100.0])
    assert "Bytes out to destination (past 14 days): 100" in finding.evidence
    assert all("No BytesOutToDestination" not in e for e in finding.evidence)


def test_nat_coroner_says_less_than_one_mib() -> None:
    [finding] = _nat_findings([100.0])
    cause = RuleBasedCoroner().explain(finding)["cause_of_death"]
    assert "Less than 1 MiB was sent out through it to destinations" in cause
    assert "No traffic was sent" not in cause


# ---------------------------------------------------------------------------
# Item 5 and 6: Elastic IPs on an older botocore, coroner causes
# ---------------------------------------------------------------------------


def test_old_model_eip_has_no_runnable_release_and_no_cost(
    capsys: pytest.CaptureFixture[str],
) -> None:
    meta = _meta_without(("Address", "ServiceManaged"))
    findings: list[Finding] = []
    for _ in range(3):
        findings = _eip_findings([_address()], meta=meta)
    [finding] = findings
    assert not has_runnable_command(finding.exorcism_plan)
    assert "# aws ec2 release-address" in finding.exorcism_plan
    assert "WARNING: a released address goes back to the pool" in finding.exorcism_plan
    assert finding.monthly_cost_usd == 0.0
    assert (
        f"Service-managed or not is not known (botocore {REAL_BOTOCORE_VERSION} has no "
        "ServiceManaged field)." in finding.evidence
    )
    assert NO_COMMAND_EVIDENCE in finding.evidence
    assert all(not e.startswith("Idle charge") for e in finding.evidence)
    err = capsys.readouterr().err
    assert err.count("so Elastic IP findings get no release command. Upgrade boto3/botocore.") == 1


def test_model_with_service_managed_field_is_unchanged() -> None:
    [finding] = _eip_findings([_address()])
    assert has_runnable_command(finding.exorcism_plan)
    assert finding.monthly_cost_usd > 0
    assert "Idle charge: $0.0050/hour" in finding.evidence
    assert NO_COMMAND_EVIDENCE not in finding.evidence
    assert all("not known" not in e for e in finding.evidence)


def test_coroner_cause_amazon_pool_keeps_the_hourly_fee_text() -> None:
    [finding] = _eip_findings([_address()])
    assert "AWS charges an hourly fee for every public IPv4 address" in (
        RuleBasedCoroner().explain(finding)["cause_of_death"]
    )


def test_coroner_cause_byoip_keeps_the_byoip_text() -> None:
    [finding] = _eip_findings([_address(PublicIpv4Pool="ipv4pool-ec2-0abc")])
    cause = RuleBasedCoroner().explain(finding)["cause_of_death"]
    assert "AWS does not charge for BYOIP public IPv4 addresses" in cause
    assert all(not e.startswith("Idle charge") for e in finding.evidence)


@pytest.mark.parametrize("pool", ["ipam-pool-0abc", "custom-pool-1"])
def test_coroner_cause_ipam_or_other_pool(pool: str) -> None:
    [finding] = _eip_findings([_address(PublicIpv4Pool=pool)])
    cause = RuleBasedCoroner().explain(finding)["cause_of_death"]
    assert cause == (
        f"This address is from the pool {pool}. Its cost is not counted: BYOIP and "
        "COIP addresses are not charged, and an address in an Amazon-provided "
        "contiguous IPv4 block is charged from the time the block is provisioned "
        "(VPC pricing, sections Public IPv4 Address and Amazon-provided contiguous IPv4 "
        "block), so releasing it may not lower the bill. "
        "It is reported because it is not associated."
    )
    assert "charges an hourly fee" not in cause
    assert all(not e.startswith("Idle charge") for e in finding.evidence)


def test_coroner_cause_service_managed_address() -> None:
    [finding] = _eip_findings([_address(ServiceManaged="rnat")])
    cause = RuleBasedCoroner().explain(finding)["cause_of_death"]
    assert cause == (
        "This address is managed by rnat and is not associated. Its cost is not "
        "counted because no release command is given."
    )
    assert all(not e.startswith("Idle charge") for e in finding.evidence)


# ---------------------------------------------------------------------------
# Item 9: one rule for the savings
# ---------------------------------------------------------------------------


class _FixedDetector(BaseDetector):
    DETECTOR_ID = "fixed"
    RESOURCE_TYPE = "AWS::Test::Thing"

    def __init__(self, findings: list[Finding]) -> None:
        self._findings = findings

    def detect(self, session: Any, region: str) -> list[Finding]:  # type: ignore[override]
        return self._findings

    @staticmethod
    def monthly_cost(*args: Any, **kwargs: Any) -> float:
        return 0.0

    @staticmethod
    def exorcism(display_id: str, region: str, **kwargs: Any) -> str:
        return ""


def _finding(plan: str, cost: float = 5.0) -> Finding:
    return Finding(
        detector_id="fixed",
        resource_type="AWS::Test::Thing",
        display_id="thing-1",
        region=REGION,
        size_label="N/A",
        age_days=1,
        evidence=["e"],
        monthly_cost_usd=cost,
        exorcism_plan=plan,
    )


def test_scan_zeroes_the_cost_of_a_comments_only_finding_once() -> None:
    comments = _finding("# REVIEW BEFORE RUNNING\n# Estimated monthly savings: $5.00\n# aws ec2 x\n")
    runnable = _finding("# REVIEW BEFORE RUNNING\naws ec2 delete-volume --volume-id v\n")
    for _ in range(2):  # the rule is idempotent
        findings, skipped = scan_region(None, REGION, [_FixedDetector([comments, runnable])])  # type: ignore[arg-type]
    assert skipped is None
    assert comments.monthly_cost_usd == 0.0
    assert comments.evidence.count(NO_COMMAND_EVIDENCE) == 1
    assert "Estimated monthly savings: $0.00" in comments.exorcism_plan
    assert runnable.monthly_cost_usd == 5.0
    assert NO_COMMAND_EVIDENCE not in runnable.evidence
