"""
Seventeenth round: Multi-Attach texts that stay true in both plan orders, Spot
instance with a shared volume, NAT no-datapoints plan, coroner wording.

No test calls AWS: stubbed clients only.
"""

from __future__ import annotations

import re
from typing import Any

from zombiescope.coroner.rule_based import RuleBasedCoroner
from zombiescope.detectors.base import Finding, has_runnable_command
from zombiescope.detectors.nat_gateway import NatGatewayDetector
from zombiescope.detectors.stopped_instance import StoppedInstanceDetector

from .scaling_stub import EMPTY_SCALING, SCALING_SERVICES
from .test_review8 import REGION, _FakeEc2, _instance
from .test_review14 import _nat
from .test_review15 import _NatSess, _spot
from .test_review16 import _ValuesCw

SHARED = "vol-bigshared01"

NEW_SENTENCE = (
    "AWS deletes a Multi-Attach volume on termination if the last attached "
    "instance is terminated and that instance is configured to delete it; when "
    "the instances have different settings, the last attached instance's setting "
    "decides. This plan snapshots it first and has no delete-volume command for "
    "it, so terminating the instances it is attached to may delete it or leave "
    "it (still billed). AWS advises enabling or disabling delete on termination "
    "for all of the instances it is attached to, for predictable behavior. Its "
    "cost is not counted because terminating this instance may not free it."
)
SPOT_SENTENCE = (
    "AWS deletes a Multi-Attach volume on termination if the last attached "
    "instance is terminated and that instance is configured to delete it. "
    "No command is given for this Spot Instance; snapshot this volume before "
    "cancelling the request or terminating the instance."
)


def _inst(iid: str, root: str, shared_delete: bool) -> dict[str, Any]:
    inst = _instance(iid, 40)
    inst["BlockDeviceMappings"] = [
        {"DeviceName": "/dev/xvda", "Ebs": {"VolumeId": root, "DeleteOnTermination": True}},
        {"DeviceName": "/dev/sdf", "Ebs": {"VolumeId": SHARED, "DeleteOnTermination": shared_delete}},
    ]
    return inst


def _volumes() -> list[dict[str, Any]]:
    def att(*ids: str) -> list[dict[str, Any]]:
        return [{"InstanceId": i, "State": "attached"} for i in ids]

    return [
        {"VolumeId": "vol-root-a", "Size": 8, "VolumeType": "gp3", "Attachments": att("i-a")},
        {"VolumeId": "vol-root-b", "Size": 8, "VolumeType": "gp3", "Attachments": att("i-b")},
        {
            "VolumeId": SHARED,
            "Size": 500,
            "VolumeType": "io2",
            "MultiAttachEnabled": True,
            "Attachments": att("i-a", "i-b"),
        },
    ]


def _scan(instances: list[dict[str, Any]], redact: bool = False) -> list[Finding]:
    ec2 = _FakeEc2()
    ec2.instances = instances  # one describe_instances response, one scan
    ec2.existing_volumes = _volumes()

    class _Sess:
        def client(self, name: str, region_name: str | None = None) -> Any:
            return EMPTY_SCALING if name in SCALING_SERVICES else ec2

    return StoppedInstanceDetector().detect(_Sess(), REGION, redact=redact)  # type: ignore[arg-type]


def _by_id(findings: list[Finding]) -> dict[str, Finding]:
    return {f.display_id: f for f in findings}


KEPT_LINE = (
    f"Volume {SHARED} is set to stay on termination of this instance "
    "(DeleteOnTermination=false); the plan does not delete it."
)


def test_two_instances_in_one_scan_share_a_volume() -> None:
    found = _by_id(
        _scan([_inst("i-a", "vol-root-a", True), _inst("i-b", "vol-root-b", False)])
    )
    assert set(found) == {"i-a", "i-b"}
    for finding in found.values():
        plan = finding.exorcism_plan
        before = plan.split("aws ec2 terminate-instances")[0]
        assert f"--volume-id {SHARED}" in before
        assert f"create-snapshot \\\n  --volume-id {SHARED}" in before
        assert f"delete-volume \\\n  --volume-id {SHARED}" not in plan
        assert f"--volume-id {SHARED}" not in plan.split("aws ec2 terminate-instances")[1]
        assert "Not counted: 500 GiB on 1 volume(s) also attached to other instances." in finding.evidence
        assert f"# Volume {SHARED} is also attached to 1 other instance(s) (Multi-Attach). {NEW_SENTENCE}" in plan
        assert f"Volume {SHARED} is also attached to 1 other instance(s) (Multi-Attach). {NEW_SENTENCE}" in finding.evidence
        assert "The plan does not delete it" not in plan
        assert all("The plan does not delete it" not in e for e in finding.evidence)
    assert KEPT_LINE not in found["i-a"].evidence
    assert KEPT_LINE in found["i-b"].evidence
    assert "aws ec2 delete-volume" not in found["i-b"].exorcism_plan  # shared volume is never deleted


def test_redacted_shared_id_is_in_the_snapshot_line_and_the_kept_line() -> None:
    finding = _by_id(
        _scan([_inst("i-a", "vol-root-a", True), _inst("i-b", "vol-root-b", False)], redact=True)
    )
    for f in finding.values():
        text = "\n".join(f.evidence)
        assert SHARED not in text and SHARED not in f.exorcism_plan
        [hashed] = re.findall(r"Volume (\S+) is also attached", text)
        assert f"create-snapshot \\\n  --volume-id {hashed} \\\n" in f.exorcism_plan
    b = [f for f in finding.values() if any("DeleteOnTermination=false" in e for e in f.evidence)]
    assert len(b) == 1
    [hashed] = re.findall(r"Volume (\S+) is also attached", "\n".join(b[0].evidence))
    assert (
        f"Volume {hashed} is set to stay on termination of this instance "
        "(DeleteOnTermination=false); the plan does not delete it."
    ) in b[0].evidence


def test_spot_with_shared_volume_has_no_command_and_no_snapshot_claim() -> None:
    spot = _spot()
    spot["BlockDeviceMappings"] = [
        {"DeviceName": "/dev/sdf", "Ebs": {"VolumeId": SHARED, "DeleteOnTermination": False}}
    ]
    spot["InstanceId"] = "i-a"
    [finding] = _scan([spot])
    plan = finding.exorcism_plan
    assert not has_runnable_command(plan)
    line = f"Volume {SHARED} is also attached to 1 other instance(s) (Multi-Attach). {SPOT_SENTENCE}"
    assert line in finding.evidence
    assert f"# {line}" in plan
    assert "this plan snapshots it" not in plan
    assert all("this plan snapshots it" not in e for e in finding.evidence)
    assert all("stay on termination" not in e for e in finding.evidence)
    risk = RuleBasedCoroner().explain(finding)["risk"]
    assert "snapshotted first" not in risk


def test_coroner_wording_with_some_and_all_shared() -> None:
    [finding] = [f for f in _scan([_inst("i-a", "vol-root-a", True)])]
    out = RuleBasedCoroner().explain(finding)
    assert out["cause_of_death"].endswith(
        "yet the 8 GiB of attached EBS storage that is not shared with other "
        "instances is still reserved and charged monthly. A stopped instance with "
        "data but no traffic is a common zombie."
    )
    assert out["risk"].startswith("For the volumes attached only to this instance: Terminating")
    assert "so it may be deleted or left (still billed)." in out["risk"]  # nineteenth round: CreateSnapshot sentences follow


def test_coroner_risk_without_shared_volume_is_unchanged() -> None:
    ec2 = _FakeEc2()
    ec2.instances = [_instance("i-x", 40)]
    ec2.existing_volumes = [{"VolumeId": "vol-1", "Size": 8, "VolumeType": "gp3"}]

    class _Sess:
        def client(self, name: str, region_name: str | None = None) -> Any:
            return EMPTY_SCALING if name in SCALING_SERVICES else ec2

    [finding] = StoppedInstanceDetector().detect(_Sess(), REGION, redact=False)  # type: ignore[arg-type]
    out = RuleBasedCoroner().explain(finding)
    assert out["risk"].startswith("Terminating a stopped instance destroys")
    assert "For the volumes attached only" not in out["risk"]
    assert "not shared with other instances" not in out["cause_of_death"]


def test_every_volume_shared_plan_has_the_bill_comment() -> None:
    inst = _instance("i-a", 40)
    inst["BlockDeviceMappings"] = [
        {"DeviceName": "/dev/sdf", "Ebs": {"VolumeId": SHARED, "DeleteOnTermination": True}}
    ]
    [finding] = _scan([inst])
    line = (
        "# Every volume of this instance is also attached to another instance, so "
        "terminating it may not lower the bill. The snapshots this plan creates "
        "are kept and billed until you delete them."
    )
    assert line in finding.exorcism_plan
    [other] = _scan([_inst("i-a", "vol-root-a", True)])
    assert "Every volume of this instance" not in other.exorcism_plan


def test_nat_no_datapoints_plan_header_and_coroner() -> None:
    session = _NatSess(_nat())
    session.cw = _ValuesCw([])  # type: ignore[assignment]
    [finding] = NatGatewayDetector().detect(session, REGION)  # type: ignore[arg-type]
    plan = finding.exorcism_plan
    assert "# Zombie: NAT Gateway, traffic not known (Tombstone)" in plan
    assert "Low Traffic" not in plan
    assert (
        "# Check whether anything still routes through it. The delete commands below "
        "are commented out; uncomment them only after that check." in plan
    )
    assert "To delete it anyway" not in plan
    risk = RuleBasedCoroner().explain(finding)["risk"]
    assert risk.endswith("No delete command is given because the traffic is not known.")
    session2 = _NatSess(_nat())
    session2.cw = _ValuesCw([100.0])  # type: ignore[assignment]
    [with_data] = NatGatewayDetector().detect(session2, REGION)  # type: ignore[arg-type]
    assert "# Zombie: NAT Gateway with Low Traffic (Tombstone)" in with_data.exorcism_plan
    assert "not known" not in RuleBasedCoroner().explain(with_data)["risk"]
