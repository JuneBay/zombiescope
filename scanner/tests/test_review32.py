"""Tests for review 32: plans that create a backup snapshot say it is billed."""

from __future__ import annotations

from zombiescope.detectors.ebs_unattached import EbsUnattachedDetector
from zombiescope.detectors.elastic_ip import ElasticIpDetector
from zombiescope.detectors.orphan_snapshot import OrphanSnapshotDetector
from zombiescope.detectors.stopped_instance import StoppedInstanceDetector

REGION = "us-east-1"
SAVINGS = "# Estimated monthly savings: "
ONE = "# A completed snapshot is billed until you delete it."
MANY = "# Completed snapshots are billed until you delete them."


def _assert_once_after_savings(plan: str, sentence: str) -> None:
    lines = plan.splitlines()
    assert lines.count(sentence) == 1
    savings = [i for i, line in enumerate(lines) if line.startswith(SAVINGS)]
    assert len(savings) == 1
    assert lines[savings[0] + 1] == sentence


def test_unattached_volume_plan_says_snapshot_is_billed() -> None:
    plan = EbsUnattachedDetector.exorcism("vol-1", REGION, cost=1.0)
    _assert_once_after_savings(plan, ONE)
    assert MANY not in plan


def test_stopped_instance_plan_says_snapshots_are_billed() -> None:
    plan = StoppedInstanceDetector.exorcism(
        "i-1", REGION, cost=1.0, volume_ids=["vol-1"]
    )
    _assert_once_after_savings(plan, MANY)
    assert ONE not in plan


def test_orphan_snapshot_and_elastic_ip_plans_have_neither_sentence() -> None:
    plans = [
        OrphanSnapshotDetector.exorcism("snap-1", REGION, cost=1.0),
        ElasticIpDetector.exorcism("eipalloc-1", REGION, cost=1.0),
    ]
    for plan in plans:
        assert ONE not in plan
        assert MANY not in plan
