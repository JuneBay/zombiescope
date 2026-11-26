"""
Thirteenth review: DLM archived tag, Elastic IP address pools, and the text
that names AMIs, launch templates and launch configurations.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from zombiescope.detectors.orphan_snapshot import (
    DLM_ARCHIVED_EVIDENCE,
    DLM_COUNT_EVIDENCE,
    dlm_age_evidence,
)

from .test_review10 import _snapshot, _snapshot_findings
from .test_review12 import _dlm, _eip, _eip_findings, _iso

from datetime import timedelta


def _tagged(*extra: tuple[str, str]) -> list[Any]:
    tags = [{"Key": "aws:dlm:lifecycle-policy-id", "Value": "policy-1"}]
    tags += [{"Key": k, "Value": v} for k, v in extra]
    return _snapshot_findings([_snapshot("snap-dlm", tags)])


def test_dlm_archived_text_is_exact() -> None:
    assert DLM_ARCHIVED_EVIDENCE == (
        "Archived by a Data Lifecycle Manager schedule (aws:dlm:archived); the "
        "policy's archive retention rule may still delete it, and the scan does "
        "not read DLM policies; check the policy before deleting"
    )


def test_dlm_archived_with_past_expiration_gets_archived_line_only() -> None:
    past = _iso(-timedelta(days=3))
    [finding] = _tagged(("aws:dlm:archived", "true"), ("aws:dlm:expirationTime", past))
    assert DLM_ARCHIVED_EVIDENCE in finding.evidence
    assert f"# {DLM_ARCHIVED_EVIDENCE}" in finding.exorcism_plan
    assert dlm_age_evidence(past) not in finding.evidence
    assert DLM_COUNT_EVIDENCE not in finding.evidence


def test_dlm_archived_with_future_expiration_is_still_reported() -> None:
    future = _iso(timedelta(days=3))
    [finding] = _tagged(("aws:dlm:archived", "true"), ("aws:dlm:expirationTime", future))
    assert DLM_ARCHIVED_EVIDENCE in finding.evidence


def test_dlm_archived_without_expiration_gets_archived_line() -> None:
    [finding] = _tagged(("aws:dlm:archived", "true"))
    assert DLM_ARCHIVED_EVIDENCE in finding.evidence
    assert DLM_COUNT_EVIDENCE not in finding.evidence


def test_dlm_other_cases_keep_the_new_texts() -> None:
    [count] = _dlm(None)
    assert DLM_COUNT_EVIDENCE in count.evidence
    past = _iso(-timedelta(days=3))
    [aged] = _dlm(past)
    assert dlm_age_evidence(past) in aged.evidence
    assert _dlm(_iso(timedelta(days=3))) == []
    assert _dlm("soon") == []


def test_count_based_is_not_stated_as_fact_elsewhere() -> None:
    root = Path(__file__).resolve().parents[2]
    text = (root / "scanner/zombiescope/detectors/orphan_snapshot.py").read_text(
        encoding="utf-8"
    )
    assert text.count("count-based schedule snapshot") == 1


# -- Elastic IP pools -------------------------------------------------------


def test_pool_missing_and_amazon_unchanged() -> None:
    [a, b] = _eip_findings(_eip(PublicIpv4Pool="amazon"), _eip())
    assert a.monthly_cost_usd == b.monthly_cost_usd == 3.65
    assert not any(e.startswith("Address pool") for e in a.evidence + b.evidence)


def test_pool_byoip() -> None:
    pool = "ipv4pool-ec2-0123456789abcdef"
    [f] = _eip_findings(_eip(PublicIpv4Pool=pool), redact=False)
    assert f.monthly_cost_usd == 0
    # Changed on purpose (thirteenth review, item 12): wording is no longer "Bring Your Own IP".
    assert (
        f"Address pool: {pool} (a public IPv4 pool you own, not the Amazon pool; "
        "AWS does not charge for BYOIP addresses)"
    ) in f.evidence


def test_pool_ipam() -> None:
    pool = "ipam-pool-0123456789abcdef0"
    [f] = _eip_findings(_eip(PublicIpv4Pool=pool), redact=False)
    assert f.monthly_cost_usd == 0
    assert (
        f"Address pool: {pool} (IPAM pool; it may be an Amazon-provided contiguous "
        "IPv4 block at $0.008 per hour or BYOIP at no charge; the scan cannot tell "
        "which, so the cost is not counted)"
    ) in f.evidence


def test_pool_other() -> None:
    [f] = _eip_findings(_eip(PublicIpv4Pool="mystery-pool"), redact=False)
    assert f.monthly_cost_usd == 0
    assert (
        "Address pool: mystery-pool (not the Amazon pool; the scan does not know "
        "its price, so the cost is not counted)"
    ) in f.evidence


@pytest.mark.parametrize(
    "pool,fragment",
    [
        ("ipv4pool-ec2-0123456789abcdef", "a public IPv4 pool you own"),
        ("ipam-pool-0123456789abcdef0", "IPAM pool"),
        ("mystery-pool", "not the Amazon pool"),
    ],
)
def test_pool_id_is_redacted_in_evidence(pool: str, fragment: str) -> None:
    [f] = _eip_findings(_eip(PublicIpv4Pool=pool))
    line = next(e for e in f.evidence if e.startswith("Address pool"))
    assert pool not in line
    assert fragment in line
    assert f.monthly_cost_usd == 0
    assert pool not in f.exorcism_plan
    # Item 10 (thirteenth review): the redacted pool ID has the prefix "pool" for every kind.
    assert "Address pool: pool-" in line

# -- text that named only AMIs ----------------------------------------------


def test_coroner_names_amis_templates_and_configurations() -> None:
    root = Path(__file__).resolve().parents[2]
    text = (root / "scanner/zombiescope/coroner/rule_based.py").read_text(encoding="utf-8")
    assert "any AMI. Snapshot" not in text
    assert "no AMI references" not in text
    assert "launch template" in text
    assert "launch configuration" in text


def test_removed_dlm_sentence_is_gone_everywhere() -> None:
    root = Path(__file__).resolve().parents[2]
    for rel in (
        "scanner/zombiescope/detectors/orphan_snapshot.py",
        "scanner/zombiescope/coroner/rule_based.py",
        "README.md",
        ".kiro/specs/scanner/requirements.md",
    ):
        text = (root / rel).read_text(encoding="utf-8")
        assert "DLM no longer manages a snapshot once its source volume is gone" not in text, rel
