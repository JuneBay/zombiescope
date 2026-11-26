"""
Twenty-second round: the wait-step comment of a stopped-instance plan says not
to run the remaining steps by hand; the shared-volume lines no longer say
"billed" or "creates new snapshots"; README sentences.

No test calls AWS: stubbed clients only.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from zombiescope.detectors.base import Finding, has_runnable_command
from zombiescope.detectors.ebs_unattached import EbsUnattachedDetector

from .test_review8 import _instance
from .test_review17 import SHARED, _by_id, _inst, _scan
from .test_review21 import L1, L2, L3, LINES, _all_text, _check_three, _scan_with

REPO = Path(__file__).resolve().parents[2]

ITEM1 = (
    "# The AWS CLI waiter gives up after about 10 minutes, so it is repeated\n"
    "# up to 6 times (about 1 hour). If the script stops here, nothing\n"
    "# was terminated or deleted. Do not run the remaining steps by hand:\n"
    "# they may terminate the instance before every volume has a completed\n"
    "# snapshot. Run the scan again and review the plan it writes.\n"
)
ITEM1_FIRST = "# was terminated or deleted. Do not run the remaining steps by hand:"
OLD_COMMENT_PARTS = ("then run\n# the delete steps by hand", "reuse the snapshot ID printed above")
README_ITEM2 = (
    "If the unattached-volume script stops there, reuse the snapshot ID printed "
    "by step 1 on a rerun instead of creating another snapshot. If a "
    "stopped-instance script stops at a snapshot wait step, it has terminated and "
    "deleted nothing; do not run its remaining steps by hand, because they may "
    "terminate the instance before every volume has a completed snapshot: run "
    "the scan again and review the plan it writes."
)
README_ITEM4A = (
    "Rerunning the stopped plan, or running the plan from a new scan, starts "
    "again with a new create-snapshot step for each volume of that instance; "
    "neither reuses a snapshot from an earlier run."
)
README_ITEM4B = (
    "Run plans that share a volume one at a time, and run the scan again after "
    "the first plan."
)
ITEM3_1 = (
    "# If this plan stops at a snapshot or wait step, the snapshots it already "
    "made are kept."
)
ITEM3_2 = (
    "# Rerunning this plan, and running the plan from a new scan, both start "
    "with a new create-snapshot step for each volume of this instance; neither "
    "reuses a snapshot from an earlier run."
)
ITEM3_3 = (
    "# Before you run a plan for this instance again, run the scan again to "
    "see whether each shared volume still exists."
)


def _snap_cmds(n: int, vol: str) -> list[str]:
    return [
        f"SNAPSHOT_ID_{n}=$(aws ec2 create-snapshot \\",
        f"  --volume-id {vol} \\",
        '  --description "ZombieScope pre-delete backup" \\',
        "  --tag-specifications 'ResourceType=snapshot,Tags=[{Key=zombiescope:backup,Value=true}]' \\",
        "  --region us-east-1 \\",
        "  --no-cli-pager \\",
        "  --query SnapshotId --output text)",
        "  if aws ec2 wait snapshot-completed \\",
        f'    --snapshot-ids "$SNAPSHOT_ID_{n}" \\',
        "    --region us-east-1 \\",
        "    --no-cli-pager; then",
    ]


# Command lines of the plan below as commit 97356c9 writes them.
EXPECTED_COMMANDS = (
    _snap_cmds(1, "vol-root-a")
    + _snap_cmds(2, "vol-data-a")
    + [
        "aws ec2 terminate-instances \\",
        "  --instance-ids i-a \\",
        "  --region us-east-1 \\",
        "  --no-cli-pager",
    ]
)


def _command_lines(plan: str) -> list[str]:
    return [
        ln for ln in plan.splitlines()
        if ln.startswith("aws ") or ln.startswith("  --") or "aws ec2" in ln
        or ln.lstrip().startswith("--")
    ]


def _plain_findings(redact: bool = False) -> list[Finding]:
    inst = _instance("i-a", 40)
    inst["BlockDeviceMappings"] = [
        {"DeviceName": "/dev/xvda", "Ebs": {"VolumeId": "vol-root-a", "DeleteOnTermination": True}},
        {"DeviceName": "/dev/sdh", "Ebs": {"VolumeId": "vol-data-a", "DeleteOnTermination": True}},
    ]
    vols: list[dict[str, Any]] = [
        {"VolumeId": "vol-root-a", "Size": 8, "VolumeType": "gp3",
         "Attachments": [{"InstanceId": "i-a", "State": "attached"}]},
        {"VolumeId": "vol-data-a", "Size": 100, "VolumeType": "gp3",
         "Attachments": [{"InstanceId": "i-a", "State": "attached"}]},
    ]
    return _scan_with([inst], vols, redact=redact)


def _check_wait_comments(plan: str, expected: int) -> None:
    lines = plan.splitlines()
    heads = [i for i, ln in enumerate(lines) if ln.startswith("# Step") and "wait until the snapshot" in ln]
    assert len(heads) == expected
    for h in heads:
        assert "\n".join(lines[h + 1:h + 6]) + "\n" == ITEM1
    assert plan.count(ITEM1) == expected
    for part in OLD_COMMENT_PARTS:
        assert part not in plan


def _no_forbidden(finding: Finding) -> None:
    text = _all_text(finding)
    assert "only if" not in text
    assert "the last one attached" not in text


def test_a_plain_stopped_instance_wait_comment_and_commands() -> None:
    [finding] = _plain_findings()
    plan = finding.exorcism_plan
    _check_wait_comments(plan, 2)
    assert _command_lines(plan) == EXPECTED_COMMANDS
    assert not any(ln in plan for ln in LINES)
    _no_forbidden(finding)


def test_b_unattached_volume_plan_keeps_its_comment() -> None:
    plan = EbsUnattachedDetector.exorcism("vol-x", "us-east-1", cost=1.0)
    assert (
        "# was deleted. On a rerun, reuse the snapshot ID printed above instead of\n"
        "# creating a new snapshot: wait for that snapshot to be completed, then run\n"
        "# the delete steps by hand.\n"
    ) in plan
    assert "Do not run the remaining steps by hand" not in plan
    assert ITEM1_FIRST not in plan
    assert "nothing\n# was terminated" not in plan


def test_c_two_instances_share_a_volume() -> None:
    found = _by_id(
        _scan([_inst("i-a", "vol-root-a", True), _inst("i-b", "vol-root-b", False)])
    )
    assert set(found) == {"i-a", "i-b"}
    for finding in found.values():
        plan = finding.exorcism_plan
        _check_three(plan)
        lines = plan.splitlines()
        for text in (ITEM3_1, ITEM3_2, ITEM3_3):
            assert lines.count(text) == 1
        assert lines.index(ITEM3_1) < lines.index(ITEM3_2) < lines.index(ITEM3_3)
        assert (L1, L2, L3) == (ITEM3_1, ITEM3_2, ITEM3_3)
        first_step = next(i for i, ln in enumerate(lines) if ln.startswith("# Step"))
        assert lines.index(ITEM3_3) < first_step
        for text in (ITEM3_1, ITEM3_2, ITEM3_3):
            assert "kept and billed." not in text
        _check_wait_comments(plan, 2)
        assert all(ln not in e for e in finding.evidence for ln in (ITEM3_1, ITEM3_2, ITEM3_3))
        _no_forbidden(finding)


def test_d_spot_with_a_shared_volume_gets_none_of_it() -> None:
    spot = _inst("i-a", "vol-root-a", True)
    spot["InstanceLifecycle"] = "spot"
    spot["SpotInstanceRequestId"] = "sir-0abc1234"
    [finding] = _scan([spot])
    plan = finding.exorcism_plan
    assert ITEM1_FIRST not in plan
    assert "Do not run the remaining steps by hand" not in plan
    for text in (ITEM3_1, ITEM3_2):
        assert text not in plan
        assert not any(text in e for e in finding.evidence)
    assert not has_runnable_command(plan)
    assert not any(ln.startswith("aws ") for ln in plan.splitlines())
    _no_forbidden(finding)


def test_e_readme_text() -> None:
    text = (REPO / "README.md").read_text(encoding="utf-8")
    assert README_ITEM2 in text
    assert README_ITEM4A in text
    assert README_ITEM4B in text
    assert "IncorrectState" not in text
    assert "still be pending" not in text
    assert "On a rerun, reuse the snapshot ID printed by step 1 instead of creating another snapshot." not in text
    assert "creates new snapshots of that instance's volumes" not in text
    assert "only if" not in text
    assert "the last one attached" not in text


def test_f_redaction_hides_original_ids() -> None:
    [plain] = _plain_findings(redact=True)
    found = _by_id(
        _scan([_inst("i-a", "vol-root-a", True), _inst("i-b", "vol-root-b", False)], redact=True)
    )
    texts = [_all_text(plain)] + [_all_text(f) for f in found.values()]
    for text in texts:
        for original in ("i-a", "i-b", "vol-root-a", "vol-root-b", "vol-data-a", SHARED):
            assert re.search(rf"(?<![\w-]){re.escape(original)}(?![\w-])", text) is None, original
    _check_wait_comments(plain.exorcism_plan, 2)
    for finding in found.values():
        _check_wait_comments(finding.exorcism_plan, 2)
