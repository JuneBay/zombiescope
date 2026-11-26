"""
Twentieth round: CreateSnapshot sentence, two-line plan comment, README text,
"the volume snapshots are kept.", check_first wording and the evidence line for
a shared volume with no DeleteOnTermination value.

No test calls AWS: stubbed clients only.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from zombiescope.coroner.rule_based import RuleBasedCoroner
from zombiescope.detectors.base import Finding, has_runnable_command

from .test_review17 import SHARED, _by_id, _inst, _scan

REPO = Path(__file__).resolve().parents[2]

PLAN_1 = (
    f"# If the snapshot step for {SHARED} fails (for example because another "
    "plan's terminate step already made AWS delete it), this plan stops there "
    "before terminating anything."
)
PLAN_2 = (
    "# If this plan stops at a snapshot or wait step, the snapshots it already "
    "made are kept."
)
OLD_PLAN = "this plan stops at its snapshot step for it"
SNAPSHOT_SENTENCE = (
    "The CreateSnapshot page says that if you can pause any file systems on the "
    "volume long enough to take a snapshot, the snapshot should be complete, and "
    "that if you cannot pause all file writes to the volume you should unmount "
    "the volume from within the instance, issue the snapshot command and then "
    "remount the volume to ensure a consistent and complete snapshot; it adds "
    "that you may remount and use the volume while the snapshot status is "
    "pending, and it does not say how any of this applies to a volume attached "
    "to more than one instance (CreateSnapshot)."
)
CHECK_EACH = (
    "Check the other instances each shared volume is attached to, and their "
    "delete on termination setting for it."
)
KEPT = "the volume snapshots are kept."
UNSET_LINE = (
    f"Volume {SHARED}: DescribeInstances returned no DeleteOnTermination value "
    "for it on this instance."
)
STOPPED = RuleBasedCoroner.EXPLANATIONS["stopped_instance"]


def _texts(finding: Finding) -> str:
    out = RuleBasedCoroner().explain(finding)
    return "\n".join([finding.exorcism_plan, *finding.evidence, json.dumps(out)])


def _check_risk(risk: str) -> None:
    assert risk.endswith(SNAPSHOT_SENTENCE)
    assert risk.count(SNAPSHOT_SENTENCE) == 1
    assert "AWS advises pausing" not in risk
    assert KEPT in risk
    assert "only the volume snapshots are kept." not in risk


def _no_forbidden(finding: Finding) -> None:
    text = _texts(finding)
    assert "only if" not in text
    assert "the last one attached" not in text


def test_a_two_instances_sharing_a_volume() -> None:
    found = _by_id(
        _scan([_inst("i-a", "vol-root-a", True), _inst("i-b", "vol-root-b", False)])
    )
    assert set(found) == {"i-a", "i-b"}
    for finding in found.values():
        plan = finding.exorcism_plan
        assert plan.count(PLAN_1) == 1 and plan.count(PLAN_2) == 1
        assert OLD_PLAN not in plan
        lines = plan.splitlines()
        head = next(
            i for i, ln in enumerate(lines)
            if ln.startswith(f"# Volume {SHARED} is also attached")
        )
        assert "(Multi-Attach)" in lines[head]
        assert lines[head + 1] == PLAN_1
        assert lines[head + 2] == PLAN_2
        assert all(PLAN_1 not in e and PLAN_2 not in e for e in finding.evidence)
        out = RuleBasedCoroner().explain(finding)
        _check_risk(out["risk"])
        assert out["check_first"][-1] == CHECK_EACH
        _no_forbidden(finding)


def test_b_all_shared_non_spot() -> None:
    inst = _inst("i-a", "vol-root-a", True)
    inst["BlockDeviceMappings"] = [
        {"DeviceName": "/dev/sdf", "Ebs": {"VolumeId": SHARED, "DeleteOnTermination": True}}
    ]
    [finding] = _scan([inst])
    out = RuleBasedCoroner().explain(finding)
    _check_risk(out["risk"])
    assert out["check_first"][-1] == CHECK_EACH
    assert finding.exorcism_plan.count(PLAN_1) == 1
    _no_forbidden(finding)


def test_c_shared_volume_without_delete_on_termination_value() -> None:
    inst = _inst("i-a", "vol-root-a", True)
    inst["BlockDeviceMappings"][1]["Ebs"].pop("DeleteOnTermination")
    [finding] = _scan([inst])
    assert finding.evidence.count(UNSET_LINE) == 1
    assert f"Volume {SHARED} has DeleteOnTermination=true on this instance." not in finding.evidence
    assert not any(
        e.startswith(f"Volume {SHARED}") and "DeleteOnTermination=false" in e
        for e in finding.evidence
    )
    assert not any("is set to stay on termination" in e for e in finding.evidence)

    [red] = _scan([inst], redact=True)
    assert all(SHARED not in e for e in red.evidence)
    assert SHARED not in red.exorcism_plan
    assert any(
        "DescribeInstances returned no DeleteOnTermination value" in e
        for e in red.evidence
    )
    _no_forbidden(finding)


def test_d_spot_with_a_shared_volume() -> None:
    spot = _inst("i-a", "vol-root-a", True)
    spot["InstanceLifecycle"] = "spot"
    spot["SpotInstanceRequestId"] = "sir-0abc1234"
    spot["BlockDeviceMappings"][1]["Ebs"].pop("DeleteOnTermination")
    [finding] = _scan([spot])
    assert any("(Multi-Attach)" in e for e in finding.evidence)
    assert PLAN_1 not in finding.exorcism_plan
    assert PLAN_2 not in finding.exorcism_plan
    assert UNSET_LINE not in finding.evidence
    assert not any("returned no DeleteOnTermination" in e for e in finding.evidence)
    assert not has_runnable_command(finding.exorcism_plan)
    assert not any(
        ln.startswith("aws ") for ln in finding.exorcism_plan.splitlines()
    )
    out = RuleBasedCoroner().explain(finding)
    assert SNAPSHOT_SENTENCE not in json.dumps(out)
    assert CHECK_EACH not in out["check_first"]
    _no_forbidden(finding)


def test_e_without_shared_volumes_nothing_changes() -> None:
    inst = _inst("i-a", "vol-root-a", True)
    inst["BlockDeviceMappings"] = inst["BlockDeviceMappings"][:1]
    [finding] = _scan([inst])
    out: dict[str, Any] = RuleBasedCoroner().explain(finding)
    assert out["risk"] == STOPPED["risk"]
    assert out["check_first"] == STOPPED["check_first"]
    assert "only the volume snapshots are kept." in out["risk"]


def test_f_readme_text() -> None:
    text = (REPO / "README.md").read_text(encoding="utf-8")
    assert (
        "If the second plan's snapshot step for that volume fails (for example "
        "because AWS already deleted the volume when the first plan terminated "
        "its instance, or because both plans snapshot it at the same time and "
        "AWS limits concurrent snapshots of one volume), the plan stops there "
        "before it terminates anything. The "
        "snapshots it already made are kept and billed, and so is the first "
        "plan's snapshot of the shared volume, which may then be the only copy "
        "of its data. Rerunning the stopped plan, or running the plan from a "
        "new scan, starts again with a new create-snapshot step for each volume "
        "of that instance; neither reuses a snapshot from an earlier run. Run plans "
        "that share a volume one at a time, and run the "
        "scan again after the first plan."
    ) in text
    assert (
        "If two reported instances share a volume, each plan snapshots it, so "
        "running both can make two snapshots of it; both are kept and billed "
        "until you delete them."
    ) in text
    assert "the second plan stops at its snapshot step for that volume" not in text
