"""
Nineteenth round: second-plan comment for a shared volume, coroner order of the
CreateSnapshot sentences, DeleteOnTermination=true evidence, check_first, and
the restored prohibitions ("Do not delete it unless ...").

No test calls AWS: stubbed clients only.
"""

from __future__ import annotations

import json
from pathlib import Path

from zombiescope.coroner.rule_based import RuleBasedCoroner
from zombiescope.detectors.base import Finding, has_runnable_command
from zombiescope.detectors.nat_gateway import NatGatewayDetector

from .test_review15 import _spot
from .test_review17 import SHARED, _by_id, _inst, _scan

REPO = Path(__file__).resolve().parents[2]

SECOND_PLAN = (
    f"# If the snapshot step for {SHARED} fails (for example because another "
    "plan's terminate step already made AWS delete it), this plan stops there "
    "before terminating anything."
)
DELETE_TRUE = f"Volume {SHARED} has DeleteOnTermination=true on this instance."
DELETE_FALSE = (
    f"Volume {SHARED} is set to stay on termination of this instance "
    "(DeleteOnTermination=false); the plan does not delete it."
)
NO_DELETE_SENTENCE = "The plan has no delete-volume command for it;"
CACHE = (
    "A snapshot of a volume that another instance is using may not include data "
    "cached by applications or the operating system there (CreateSnapshot)."
)
CONSISTENT = (
    "The CreateSnapshot page says that if you can pause any file systems on the "
    "volume long enough to take a snapshot, the snapshot should be complete, and "
    "that if you cannot pause all file writes to the volume you should unmount "
    "the volume from within the instance, issue the snapshot command and then "
    "remount the volume to ensure a consistent and complete snapshot; it adds "
    "that you may remount and use the volume while the snapshot status is "
    "pending, and it does not say how any of this applies to a volume attached "
    "to more than one instance (CreateSnapshot)."
)
CHECK_OTHERS = (
    "Check the other instances each shared volume is attached to, and their "
    "delete on termination setting for it."
)
STOPPED = RuleBasedCoroner.EXPLANATIONS["stopped_instance"]


def _all_text(finding: Finding) -> str:
    out = RuleBasedCoroner().explain(finding)
    return "\n".join([finding.exorcism_plan, *finding.evidence, json.dumps(out)])


def _assert_risk_order(risk: str) -> None:
    assert NO_DELETE_SENTENCE in risk
    assert CACHE in risk and CONSISTENT in risk
    assert risk.index(NO_DELETE_SENTENCE) < risk.index(CACHE) < risk.index(CONSISTENT)
    assert risk.endswith(CONSISTENT)
    assert risk.count(CACHE) == 1 and risk.count(CONSISTENT) == 1


def test_two_instances_sharing_a_volume() -> None:
    found = _by_id(
        _scan([_inst("i-a", "vol-root-a", True), _inst("i-b", "vol-root-b", False)])
    )
    assert set(found) == {"i-a", "i-b"}
    for finding in found.values():
        plan = finding.exorcism_plan
        assert plan.count(SECOND_PLAN) == 1
        lines = plan.splitlines()
        head = next(i for i, ln in enumerate(lines) if ln.startswith(f"# Volume {SHARED} is also attached"))
        assert "(Multi-Attach)" in lines[head]
        assert lines[head + 1] == SECOND_PLAN
        assert all(SECOND_PLAN not in e for e in finding.evidence)
        assert all("If the snapshot step for" not in e for e in finding.evidence)

        out = RuleBasedCoroner().explain(finding)
        risk = out["risk"]
        _assert_risk_order(risk)
        part = risk.split(NO_DELETE_SENTENCE)[0]
        assert "CreateSnapshot" not in part
        assert risk.startswith("For the volumes attached only to this instance: ")
        assert "The plan snapshots every attached volume first, but you cannot restart the instance afterward." in risk
        assert out["check_first"][-1] == CHECK_OTHERS
        assert out["check_first"][:3] == STOPPED["check_first"]
        text = _all_text(finding)
        assert "only if" not in text
        assert "the last one attached" not in text

    assert DELETE_TRUE in found["i-a"].evidence
    assert DELETE_FALSE not in found["i-a"].evidence
    assert DELETE_TRUE not in found["i-b"].evidence
    assert DELETE_FALSE in found["i-b"].evidence


def test_delete_true_line_is_redacted_like_the_other_lines() -> None:
    [finding, *_] = _scan(
        [_inst("i-a", "vol-root-a", True), _inst("i-b", "vol-root-b", False)],
        redact=True,
    )
    line = next(e for e in finding.evidence if "has DeleteOnTermination=true" in e)
    assert SHARED not in line
    assert SHARED not in finding.exorcism_plan


def test_all_shared_non_spot_has_the_same_risk_order() -> None:
    inst = _inst("i-a", "vol-root-a", True)
    inst["BlockDeviceMappings"] = [
        {"DeviceName": "/dev/sdf", "Ebs": {"VolumeId": SHARED, "DeleteOnTermination": True}}
    ]
    [finding] = _scan([inst])
    out = RuleBasedCoroner().explain(finding)
    risk = out["risk"]
    _assert_risk_order(risk)
    assert "For the volumes attached only" not in risk
    assert CACHE not in risk.split(NO_DELETE_SENTENCE)[0]
    assert finding.exorcism_plan.count(SECOND_PLAN) == 1
    assert out["check_first"][-1] == CHECK_OTHERS
    text = _all_text(finding)
    assert "only if" not in text
    assert "the last one attached" not in text


def test_spot_with_a_shared_volume_has_none_of_the_new_lines() -> None:
    spot = _inst("i-a", "vol-root-a", True)
    spot["InstanceLifecycle"] = "spot"
    spot["SpotInstanceRequestId"] = "sir-0abc1234"
    assert _spot()["InstanceLifecycle"] == "spot"
    [finding] = _scan([spot])
    assert any("(Multi-Attach)" in e for e in finding.evidence)
    assert "If the snapshot step for" not in finding.exorcism_plan
    assert DELETE_TRUE not in finding.evidence
    assert not has_runnable_command(finding.exorcism_plan)
    out = RuleBasedCoroner().explain(finding)
    assert CHECK_OTHERS not in out["check_first"]
    assert CONSISTENT not in out["risk"]
    text = _all_text(finding)
    assert "If the snapshot step for" not in text
    assert "only if" not in text
    assert "the last one attached" not in text


def test_without_shared_volumes_nothing_changes() -> None:
    inst = _inst("i-a", "vol-root-a", True)
    inst["BlockDeviceMappings"] = inst["BlockDeviceMappings"][:1]
    [finding] = _scan([inst])
    assert "If the snapshot step for" not in finding.exorcism_plan
    assert all("DeleteOnTermination=true" not in e for e in finding.evidence)
    out = RuleBasedCoroner().explain(finding)
    assert out["risk"] == STOPPED["risk"]
    assert out["check_first"] == STOPPED["check_first"]
    assert CONSISTENT not in out["risk"]


def test_prohibitions_are_restored() -> None:
    risk = RuleBasedCoroner.EXPLANATIONS["orphan_snapshot"]["risk"]
    assert "Do not delete it unless you are sure" in risk
    assert "Delete it when you are sure" not in risk
    plan = NatGatewayDetector.exorcism(
        "nat-0abc", "us-east-1", allocation_ids=["eipalloc-0abc"]
    )
    assert "Do not uncomment it if anything allowlists it." in plan
    assert "Uncomment it when" not in plan


def test_forbidden_phrases_appear_nowhere_in_scanner_or_readme() -> None:
    files: list[Path] = [REPO / "README.md"]
    files += sorted((REPO / "scanner" / "zombiescope").rglob("*.py"))
    files += sorted((REPO / "scanner" / "zombiescope").rglob("*.json"))
    assert len(files) > 5
    for path in files:
        text = path.read_text(encoding="utf-8")
        assert "only if" not in text, path
        assert "the last one attached" not in text, path


def test_readme_has_the_two_plan_sentence() -> None:
    text = (REPO / "README.md").read_text(encoding="utf-8")
    assert (
        "If two reported instances share a volume, each plan snapshots it, so "
        "running both can make two snapshots of it; both are kept and billed "
        "until you delete them. If the second plan's snapshot step for that "
        "volume fails (for example because AWS already deleted the volume when "
        "the first plan terminated its instance, or because both plans snapshot "
        "it at the same time and AWS limits concurrent snapshots of one "
        "volume), the plan stops there before it "
        "terminates anything. The snapshots it already made are kept and billed, "
        "and so is the first plan's snapshot of the shared volume, which may "
        "then be the only copy of its data. Rerunning the stopped plan, or "
        "running the plan from a new scan, starts again with a new "
        "create-snapshot step for each volume of that instance; neither reuses "
        "a snapshot from an earlier run. Run plans that share a volume one at "
        "a time, and run the scan again after the first plan."
    ) in text
    assert "so running both makes two snapshots of it" not in text
