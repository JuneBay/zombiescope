"""
Twenty-third round: README says "snapshot wait step"; the all-shared line no
longer says "billed".

No test calls AWS: stubbed clients only.
"""

from __future__ import annotations

import re
from typing import Any

from zombiescope.detectors.base import Finding, has_runnable_command
from zombiescope.detectors.stopped_instance import StoppedInstanceDetector

from .scaling_stub import EMPTY_SCALING, SCALING_SERVICES
from .test_review8 import REGION, _FakeEc2, _instance
from .test_review15 import _spot
from .test_review17 import SHARED, SPOT_SENTENCE, _scan, _volumes
from .test_review22 import REPO

ALL_SHARED = "The snapshots this plan creates are kept."
OLD_ALL_SHARED = "kept and billed until you delete them"


def _unshared_instance() -> dict[str, Any]:
    inst = _instance("i-a", 40)
    inst["BlockDeviceMappings"] = [
        {"DeviceName": "/dev/xvda", "Ebs": {"VolumeId": "vol-root-a", "DeleteOnTermination": True}},
        {"DeviceName": "/dev/sdf", "Ebs": {"VolumeId": "vol-data-a", "DeleteOnTermination": False}},
    ]
    return inst


def _all_shared_instance() -> dict[str, Any]:
    inst = _instance("i-a", 40)
    inst["BlockDeviceMappings"] = [
        {"DeviceName": "/dev/sdf", "Ebs": {"VolumeId": SHARED, "DeleteOnTermination": True}}
    ]
    return inst


def _scan_unshared(redact: bool) -> Finding:
    ec2 = _FakeEc2()
    ec2.instances = [_unshared_instance()]
    ec2.existing_volumes = _volumes() + [
        {
            "VolumeId": "vol-data-a",
            "Size": 8,
            "VolumeType": "gp3",
            "Attachments": [{"InstanceId": "i-a", "State": "attached"}],
        }
    ]

    class _Sess:
        def client(self, name: str, region_name: str | None = None) -> Any:
            return EMPTY_SCALING if name in SCALING_SERVICES else ec2

    [finding] = StoppedInstanceDetector().detect(_Sess(), REGION, redact=redact)  # type: ignore[arg-type]
    return finding


def test_readme_says_snapshot_wait_step() -> None:
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    assert (
        "If a stopped-instance script stops at a snapshot wait step, it has "
        "terminated and deleted nothing;"
    ) in readme
    assert "stops at a wait step" not in readme


def test_terminated_wait_step_comes_after_terminate_and_makes_no_claim() -> None:
    # Guards the reading of item 1; may pass on the old code.
    plan = _scan_unshared(False).exorcism_plan
    marker = "wait until the instance is terminated"
    assert marker in plan
    assert plan.index("aws ec2 terminate-instances") < plan.index(marker)
    tail = plan[plan.index(marker) :]
    assert "nothing" not in tail
    assert "Do not run the remaining steps" not in tail


def test_all_shared_line_does_not_say_billed() -> None:
    [finding] = _scan([_all_shared_instance()])
    lines = [ln for ln in finding.exorcism_plan.splitlines() if "The snapshots this plan" in ln]
    assert len(lines) == 1
    assert ALL_SHARED in lines[0]
    assert OLD_ALL_SHARED not in lines[0]
    # Review 43: a deleted snapshot kept by a Recycle Bin rule is still billed.
    assert "until you delete" not in finding.exorcism_plan


def test_spot_with_shared_volume_has_none_of_these_texts() -> None:
    spot = _spot()
    spot["BlockDeviceMappings"] = [
        {"DeviceName": "/dev/sdf", "Ebs": {"VolumeId": SHARED, "DeleteOnTermination": False}}
    ]
    spot["InstanceId"] = "i-a"
    [finding] = _scan([spot])
    plan = finding.exorcism_plan
    assert ALL_SHARED not in plan
    assert OLD_ALL_SHARED not in plan
    assert "wait until the snapshot is complete" not in plan
    assert "wait until the instance is terminated" not in plan
    assert not has_runnable_command(plan)
    assert SPOT_SENTENCE in plan


def test_redacted_plans_have_no_original_ids() -> None:
    [shared] = _scan([_all_shared_instance()], redact=True)
    assert ALL_SHARED in shared.exorcism_plan
    unshared = _scan_unshared(True)
    assert "wait until the instance is terminated" in unshared.exorcism_plan
    for plan, ids in ((shared.exorcism_plan, [SHARED, "i-a"]),
                      (unshared.exorcism_plan, ["vol-root-a", "vol-data-a", "i-a"])):
        for original in ids:
            assert re.search(rf"(?<![\w-]){re.escape(original)}(?![\w-])", plan) is None, original
