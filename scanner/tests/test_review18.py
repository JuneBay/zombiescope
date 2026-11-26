"""
Eighteenth round: Multi-Attach wording that does not say which instance is the
last attached one, all-shared and Spot all-shared coroner text, evidence label,
CreateSnapshot caveat, NAT header with an older botocore and no datapoints.

No test calls AWS: stubbed clients only.
"""

from __future__ import annotations

import json

from zombiescope.coroner.rule_based import RuleBasedCoroner
from zombiescope.detectors.base import has_runnable_command
from zombiescope.detectors.nat_gateway import NatGatewayDetector

from .test_review8 import REGION
from .test_review14 import _nat
from .test_review15 import _meta_without, _NatSess, _spot
from .test_review16 import _ValuesCw
from .test_review17 import NEW_SENTENCE, SHARED, _by_id, _inst, _scan

RISK_SENTENCE = (
    "The plan has no delete-volume command for it; AWS deletes it on termination "
    "if the last attached instance is terminated and is set to delete it, so it "
    "may be deleted or left (still billed)."
)
CACHE_SENTENCE = (
    "The plan snapshots every attached volume first, but you cannot restart the "
    "instance afterward. A snapshot of a volume that another instance is using "
    "may not include data cached by applications or the operating system there "
    "(CreateSnapshot)."
)
LABEL = "Attached storage not shared with other instances: 8 GiB"


def _all_text(finding: object) -> str:
    out = RuleBasedCoroner().explain(finding)  # type: ignore[arg-type]
    return "\n".join(
        [
            finding.exorcism_plan,  # type: ignore[attr-defined]
            *finding.evidence,  # type: ignore[attr-defined]
            json.dumps(out),
        ]
    )


def test_shared_volume_texts_do_not_say_which_instance_is_last() -> None:
    found = _by_id(
        _scan([_inst("i-a", "vol-root-a", True), _inst("i-b", "vol-root-b", False)])
    )
    assert set(found) == {"i-a", "i-b"}
    for finding in found.values():
        line = f"Volume {SHARED} is also attached to 1 other instance(s) (Multi-Attach). {NEW_SENTENCE}"
        assert line in finding.evidence
        assert f"# {line}" in finding.exorcism_plan
        assert LABEL in finding.evidence
        assert "Total attached storage: 8 GiB" not in finding.evidence
        assert "Not counted: 500 GiB on 1 volume(s) also attached to other instances." in finding.evidence
        risk = RuleBasedCoroner().explain(finding)["risk"]
        assert RISK_SENTENCE in risk
        assert CACHE_SENTENCE in risk
        assert "so no data is lost" not in risk
        text = _all_text(finding)
        assert "only if" not in text
        assert "the last one attached" not in text


def test_all_shared_risk_leaves_out_the_unshared_volume_sentences() -> None:
    inst = _inst("i-a", "vol-root-a", True)
    inst["BlockDeviceMappings"] = [
        {"DeviceName": "/dev/sdf", "Ebs": {"VolumeId": SHARED, "DeleteOnTermination": True}}
    ]
    [finding] = _scan([inst])
    risk = RuleBasedCoroner().explain(finding)["risk"]
    assert not risk.startswith("For the volumes attached only")
    assert "Terminating a stopped instance destroys" not in risk
    assert "DeleteOnTermination=false" not in risk
    assert CACHE_SENTENCE in risk
    assert RISK_SENTENCE in risk
    assert "only if" not in risk


def test_spot_all_shared_gets_the_all_shared_cause_and_no_command() -> None:
    spot = _spot()
    spot["BlockDeviceMappings"] = [
        {"DeviceName": "/dev/sdf", "Ebs": {"VolumeId": SHARED, "DeleteOnTermination": False}}
    ]
    spot["InstanceId"] = "i-a"
    [finding] = _scan([spot])
    all_shared = (
        "Cost not counted: every volume of this instance is also attached to "
        "another instance."
    )
    assert all_shared in finding.evidence
    assert finding.monthly_cost_usd == 0.0
    cause = RuleBasedCoroner().explain(finding)["cause_of_death"]
    assert "Every EBS volume attached to it is also attached to another instance" in cause
    assert "0 GiB" not in cause
    assert not has_runnable_command(finding.exorcism_plan)
    assert "this plan snapshots it" not in finding.exorcism_plan
    assert all("this plan snapshots it" not in e for e in finding.evidence)


def test_nat_old_model_without_datapoints_has_the_not_known_header() -> None:
    session = _NatSess(_nat(), _meta_without(("NatGateway", "AvailabilityMode")))
    session.cw = _ValuesCw([])  # type: ignore[assignment]
    [finding] = NatGatewayDetector().detect(session, REGION)  # type: ignore[arg-type]
    plan = finding.exorcism_plan
    assert "# Zombie: NAT Gateway, traffic not known (Tombstone)" in plan
    assert "Low Traffic" not in plan
    assert not has_runnable_command(plan)
    # With datapoints (old model) the header stays.
    session2 = _NatSess(_nat(), _meta_without(("NatGateway", "AvailabilityMode")))
    session2.cw = _ValuesCw([100.0])  # type: ignore[assignment]
    [with_data] = NatGatewayDetector().detect(session2, REGION)  # type: ignore[arg-type]
    assert "# Zombie: NAT Gateway with Low Traffic (Tombstone)" in with_data.exorcism_plan


def test_without_shared_volumes_label_cause_and_risk_are_unchanged() -> None:
    inst = _inst("i-a", "vol-root-a", True)
    inst["BlockDeviceMappings"] = inst["BlockDeviceMappings"][:1]
    [finding] = _scan([inst])
    assert "Total attached storage: 8 GiB" in finding.evidence
    assert all("Attached storage not shared" not in e for e in finding.evidence)
    out = RuleBasedCoroner().explain(finding)
    assert out["risk"] == RuleBasedCoroner.EXPLANATIONS["stopped_instance"]["risk"]
    assert "so no data is lost, but you cannot restart the instance afterward." in out["risk"]
    assert "CreateSnapshot" not in out["risk"]
    assert out["cause_of_death"] == (
        f"This EC2 instance has been stopped for {finding.age_days} days, yet the "
        "8 GiB of attached EBS storage is still reserved and charged monthly. A "
        "stopped instance with data but no traffic is a common zombie."
    )
