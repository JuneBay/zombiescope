"""
Twenty-first round: one three-line rerun comment per plan with a shared volume,
the CreateSnapshot sentence quoted in full, the shared no-DeleteOnTermination
line without "the plan treats it as true", a line for an unshared volume with no
DeleteOnTermination value, and the README text.

No test calls AWS: stubbed clients only.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from zombiescope.coroner.rule_based import RuleBasedCoroner
from zombiescope.detectors.base import Finding, has_runnable_command
from zombiescope.detectors.stopped_instance import StoppedInstanceDetector

from .scaling_stub import EMPTY_SCALING, SCALING_SERVICES
from .test_review8 import REGION, _FakeEc2
from .test_review17 import SHARED, _by_id, _inst, _scan, _volumes

REPO = Path(__file__).resolve().parents[2]

IF_PREFIX = "# If the snapshot step for "
L1 = "# If this plan stops at a snapshot or wait step, the snapshots it already made are kept."
L2 = "# Rerunning this plan, and running the plan from a new scan, both start with a new create-snapshot step for each volume of this instance; neither reuses a snapshot from an earlier run."
L3 = "# Before you run a plan for this instance again, run the scan again to see whether each shared volume still exists."
LINES = [L1, L2, L3]
OLD_LINE = "Run the scan again instead of rerunning this plan"
NEW_RISK_END = (
    "The CreateSnapshot page says that if you can pause any file systems on the "
    "volume long enough to take a snapshot, the snapshot should be complete, and "
    "that if you cannot pause all file writes to the volume you should unmount "
    "the volume from within the instance, issue the snapshot command and then "
    "remount the volume to ensure a consistent and complete snapshot; it adds "
    "that you may remount and use the volume while the snapshot status is "
    "pending, and it does not say how any of this applies to a volume attached "
    "to more than one instance (CreateSnapshot)."
)
OLD_RISK_PART = "if you can pause the file systems on the volume"
SHARED_UNSET = (
    f"Volume {SHARED}: DescribeInstances returned no DeleteOnTermination value "
    "for it on this instance."
)
SECOND = "vol-bigshared02"
EXTRA = "vol-extra0001"
# 8 GiB root + 100 GiB extra, both gp3, in the test region. Cost handling is
# unchanged, so commit 039bd25 gives the same number for this input.
EXPECTED_SAVINGS = 8.64


def _scan_with(
    instances: list[dict[str, Any]],
    volumes: list[dict[str, Any]],
    redact: bool = False,
) -> list[Finding]:
    ec2 = _FakeEc2()
    ec2.instances = instances
    ec2.existing_volumes = volumes

    class _Sess:
        def client(self, name: str, region_name: str | None = None) -> Any:
            return EMPTY_SCALING if name in SCALING_SERVICES else ec2

    return StoppedInstanceDetector().detect(_Sess(), REGION, redact=redact)  # type: ignore[arg-type]


def _all_text(finding: Finding) -> str:
    out = RuleBasedCoroner().explain(finding)
    return "\n".join([finding.exorcism_plan, *finding.evidence, json.dumps(out)])


def _no_forbidden(finding: Finding) -> None:
    text = _all_text(finding)
    assert "only if" not in text
    assert "the last one attached" not in text


def _check_three(plan: str, n_if: int = 1) -> None:
    lines = plan.splitlines()
    for ln in LINES:
        assert lines.count(ln) == 1
    assert OLD_LINE not in plan
    if_idx = [i for i, ln in enumerate(lines) if ln.startswith(IF_PREFIX)]
    assert len(if_idx) == n_if
    i1, i2, i3 = (lines.index(ln) for ln in LINES)
    assert if_idx[-1] < i1 < i2 < i3
    first_step = next(i for i, ln in enumerate(lines) if ln.startswith("# Step"))
    assert i3 < first_step


def test_a_two_instances_share_a_volume() -> None:
    found = _by_id(
        _scan([_inst("i-a", "vol-root-a", True), _inst("i-b", "vol-root-b", False)])
    )
    assert set(found) == {"i-a", "i-b"}
    for finding in found.values():
        _check_three(finding.exorcism_plan)
        assert all(ln not in e for e in finding.evidence for ln in LINES)
        risk = RuleBasedCoroner().explain(finding)["risk"]
        assert risk.endswith(NEW_RISK_END)
        assert OLD_RISK_PART not in risk
        _no_forbidden(finding)


def test_b_two_shared_volumes() -> None:
    inst = _inst("i-a", "vol-root-a", True)
    inst["BlockDeviceMappings"].append(
        {"DeviceName": "/dev/sdg", "Ebs": {"VolumeId": SECOND, "DeleteOnTermination": True}}
    )
    vols = _volumes() + [
        {
            "VolumeId": SECOND,
            "Size": 300,
            "VolumeType": "io2",
            "MultiAttachEnabled": True,
            "Attachments": [
                {"InstanceId": "i-a", "State": "attached"},
                {"InstanceId": "i-b", "State": "attached"},
            ],
        }
    ]
    [finding] = _scan_with([inst], vols)
    _check_three(finding.exorcism_plan, n_if=2)
    plan = finding.exorcism_plan
    assert plan.count(f"{IF_PREFIX}{SHARED} fails") == 1
    assert plan.count(f"{IF_PREFIX}{SECOND} fails") == 1
    _no_forbidden(finding)


def test_c_all_shared_non_spot() -> None:
    inst = _inst("i-a", "vol-root-a", True)
    inst["BlockDeviceMappings"] = [
        {"DeviceName": "/dev/sdf", "Ebs": {"VolumeId": SHARED, "DeleteOnTermination": True}}
    ]
    [finding] = _scan([inst])
    _check_three(finding.exorcism_plan)
    lines = finding.exorcism_plan.splitlines()
    all_shared = next(
        i for i, ln in enumerate(lines) if ln.startswith("# Every volume of this instance")
    )
    assert lines.index(L3) < all_shared
    _no_forbidden(finding)


def test_d_shared_volume_without_delete_on_termination() -> None:
    inst = _inst("i-a", "vol-root-a", True)
    inst["BlockDeviceMappings"][1]["Ebs"].pop("DeleteOnTermination")
    [finding] = _scan([inst])
    assert finding.evidence.count(SHARED_UNSET) == 1
    assert not any("the plan treats it as true" in e for e in finding.evidence)
    assert not any("counts its cost in the savings" in e for e in finding.evidence)
    _no_forbidden(finding)


def _unshared_unset(spot: bool = False, redact: bool = False) -> list[Finding]:
    inst = _inst("i-a", "vol-root-a", True)
    inst["BlockDeviceMappings"] = [
        {"DeviceName": "/dev/xvda", "Ebs": {"VolumeId": "vol-root-a", "DeleteOnTermination": True}},
        {"DeviceName": "/dev/sdh", "Ebs": {"VolumeId": EXTRA}},
    ]
    if spot:
        inst["InstanceLifecycle"] = "spot"
        inst["SpotInstanceRequestId"] = "sir-0abc1234"
    vols = [
        {"VolumeId": "vol-root-a", "Size": 8, "VolumeType": "gp3",
         "Attachments": [{"InstanceId": "i-a", "State": "attached"}]},
        {"VolumeId": EXTRA, "Size": 100, "VolumeType": "gp3",
         "Attachments": [{"InstanceId": "i-a", "State": "attached"}]},
    ]
    return _scan_with([inst], vols, redact=redact)


def test_e_unshared_volume_without_delete_on_termination() -> None:
    [finding] = _unshared_unset()
    line = (
        f"Volume {EXTRA}: DescribeInstances returned no DeleteOnTermination value "
        "for it on this instance; the plan has no delete-volume step for it and "
        "counts its cost in the savings."
    )
    assert finding.evidence.count(line) == 1
    assert "aws ec2 delete-volume" not in finding.exorcism_plan
    assert finding.monthly_cost_usd == EXPECTED_SAVINGS
    assert finding.monthly_cost_usd > 0
    assert not any(ln in finding.exorcism_plan for ln in LINES)
    _no_forbidden(finding)

    [red] = _unshared_unset(redact=True)
    assert all(EXTRA not in e for e in red.evidence)
    assert EXTRA not in red.exorcism_plan
    assert any(
        e.startswith("Volume ") and "returned no DeleteOnTermination value" in e
        and "counts its cost in the savings." in e
        for e in red.evidence
    )
    assert red.monthly_cost_usd == EXPECTED_SAVINGS


def test_f_spot_gets_none_of_the_new_lines() -> None:
    spot = _inst("i-a", "vol-root-a", True)
    spot["InstanceLifecycle"] = "spot"
    spot["SpotInstanceRequestId"] = "sir-0abc1234"
    spot["BlockDeviceMappings"][1]["Ebs"].pop("DeleteOnTermination")
    [shared] = _scan([spot])
    [unshared] = _unshared_unset(spot=True)
    for finding in (shared, unshared):
        assert not any(ln in finding.exorcism_plan for ln in LINES)
        assert not any("returned no DeleteOnTermination value" in e for e in finding.evidence)
        assert not has_runnable_command(finding.exorcism_plan)
        assert not any(ln.startswith("aws ") for ln in finding.exorcism_plan.splitlines())
        _no_forbidden(finding)


def test_g_no_shared_volumes_risk_is_the_base_risk() -> None:
    inst = _inst("i-a", "vol-root-a", True)
    inst["BlockDeviceMappings"] = inst["BlockDeviceMappings"][:1]
    [finding] = _scan([inst])
    out = RuleBasedCoroner().explain(finding)
    assert out["risk"] == RuleBasedCoroner.EXPLANATIONS["stopped_instance"]["risk"]
    assert not any("returned no DeleteOnTermination value" in e for e in finding.evidence)


def test_h_readme_text() -> None:
    text = (REPO / "README.md").read_text(encoding="utf-8")
    assert (
        "or because both plans snapshot it at the same time and AWS limits "
        "concurrent snapshots of one volume), the plan stops there before it "
        "terminates anything."
    ) in text
    assert (
        "which may then be the only copy of its data. Rerunning the stopped "
        "plan, or running the plan from a new scan, starts again with a new "
        "create-snapshot step for each volume of that instance; neither reuses "
        "a snapshot from an earlier run. Run plans that share a volume one at a time, "
        "and run the scan again after the first plan."
    ) in text
    assert "AWS limits how often one volume can be snapshotted" not in text
