"""
Detector: Stopped EC2 Instances with EBS Storage (stopped_instance)

Finds EC2 instances in `stopped` state that still have EBS volumes attached.
Instances stopped less than 14 days ago (when the stop time is known),
instances with the tag `aws:autoscaling:groupName`, instances that are members
of an Auto Scaling group or in its warm pool, and instances managed by an AWS
service are skipped. A Spot Instance is reported without a terminate command.
The cost reflects the EBS storage charges (instances in stopped state do not
incur compute charges, but the attached EBS volumes do).

Instances tagged `zombiescope:ignore=true` are skipped.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import boto3

from zombiescope.detectors.ebs_unattached import (
    provisioned_perf_note,
    snapshot_create_block,
    snapshot_wait_block,
    type_rate_missing_note,
)
from zombiescope.detectors.base import (
    NO_COMMAND_EVIDENCE,
    BaseDetector,
    Finding,
    is_managed,
    warn_if_operator_unknown,
)
from zombiescope.redact import resolve_display_id, with_redaction_notice
from zombiescope.resources import load_price_table
from zombiescope.retry import aws_call, paginate_all

# ---------------------------------------------------------------------------
# Price table (reuse ebs.json)
# ---------------------------------------------------------------------------

_PRICE_DATA: dict[str, Any] = load_price_table("ebs")
_REGIONS: dict[str, dict[str, float]] = _PRICE_DATA["regions"]
_FALLBACK_REGION: str = _PRICE_DATA["fallback_region"]
_DEFAULT_VOLUME_TYPE = "gp3"

# Instances stopped less than this many days ago are not reported (only when
# the stop time is known).
MIN_STOPPED_DAYS = 14
# Instances that belong to an Auto Scaling group are not reported.
ASG_TAG_KEY = "aws:autoscaling:groupName"


def _get_rate(region: str, volume_type: str) -> tuple[float, bool]:
    region_rates = _REGIONS.get(region)
    fallback = False
    if region_rates is None:
        region_rates = _REGIONS[_FALLBACK_REGION]
        fallback = True
    rate = region_rates.get(volume_type, region_rates.get(_DEFAULT_VOLUME_TYPE, 0.08))
    return rate, fallback


# Regex to extract date from StateTransitionReason like
# "User initiated (2024-05-01 10:00:00 GMT)"
_STATE_TRANSITION_RE = re.compile(
    r"\((\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})"
)


class StoppedInstanceDetector(BaseDetector):
    """Detects stopped EC2 instances still holding EBS volumes."""

    DETECTOR_ID = "stopped_instance"
    RESOURCE_TYPE = "AWS::EC2::Instance"

    # -- detect --------------------------------------------------------------

    def detect(
        self, session: boto3.Session, region: str, redact: bool = True
    ) -> list[Finding]:
        ec2 = session.client("ec2", region_name=region)
        warn_if_operator_unknown(ec2)
        findings: list[Finding] = []

        paginator = ec2.get_paginator("describe_instances")
        pages = paginate_all(
            paginator,
            Filters=[{"Name": "instance-state-name", "Values": ["stopped"]}],
        )

        now = datetime.now(timezone.utc)
        scaling_ids: set[str] | None = None

        for page in pages:
            for reservation in page["Reservations"]:
                for inst in reservation["Instances"]:
                    # Skip ignored instances
                    tags = {t["Key"]: t["Value"] for t in inst.get("Tags", [])}
                    if tags.get("zombiescope:ignore", "").lower() == "true":
                        continue
                    if is_managed(inst):
                        continue  # Managed by an AWS service; cannot be terminated directly.
                    if ASG_TAG_KEY in tags:
                        continue  # Auto Scaling stops and replaces its own instances.

                    raw_id: str = inst["InstanceId"]
                    bdms = inst.get("BlockDeviceMappings", [])
                    if not bdms:
                        continue  # No EBS volumes attached; no storage cost.

                    # The tag above is only there when tag propagation is on
                    # (Auto Scaling user guide, "Tag Auto Scaling groups and
                    # instances", "EC2 instance tagging lifecycle"), and
                    # DescribeAutoScalingGroups does not list warm pool
                    # instances (API reference). So group membership and warm
                    # pools are read as well, once per region, only now that
                    # there is a stopped candidate. Errors propagate.
                    if scaling_ids is None:
                        scaling_ids = self._scaling_instance_ids(session, region)
                    if raw_id in scaling_ids:
                        continue
                    # Collect volume sizes and types
                    volume_ids = [
                        b["Ebs"]["VolumeId"]
                        for b in bdms
                        if b.get("Ebs")
                    ]
                    # Volumes with DeleteOnTermination=false survive
                    # terminate-instances; the plan must delete them itself.
                    # A missing flag is treated as true (AWS default for root).
                    kept_volume_ids = [
                        b["Ebs"]["VolumeId"]
                        for b in bdms
                        if b.get("Ebs")
                        and b["Ebs"].get("DeleteOnTermination", True) is False
                    ]
                    # We need sizes, so look up volumes
                    vol_sizes: list[float] = []
                    vol_types: list[str] = []
                    vol_perf: list[tuple[int | None, int | None]] = []

                    # A volume that is also attached to another instance
                    # (Multi-Attach) cannot be deleted while attached (EC2 API
                    # reference, DeleteVolume: "The volume must be in the
                    # available state (not attached to an instance)"). The EBS
                    # user guide, "Attach an EBS volume to multiple EC2 instances
                    # using Multi-Attach", "Considerations and limitations", says
                    # AWS deletes a Multi-Attach volume on termination if the
                    # last attached instance is terminated and that instance is
                    # configured to delete it. So the plan snapshots it but has
                    # no delete-volume command for it, and its cost is left out.
                    shared: list[tuple[str, int]] = []
                    shared_gib = 0.0
                    unshared_ids: set[str] = set()
                    if volume_ids:
                        vols_resp = aws_call(ec2.describe_volumes, VolumeIds=volume_ids)
                        for v in vols_resp.get("Volumes", []):
                            others = {
                                a["InstanceId"]
                                for a in v.get("Attachments", [])
                                if a.get("InstanceId") and a["InstanceId"] != raw_id
                            }
                            if others:
                                shared.append((v["VolumeId"], len(others)))
                                shared_gib += float(v.get("Size", 0))
                                continue
                            if v.get("VolumeId"):
                                unshared_ids.add(v["VolumeId"])
                            vol_sizes.append(float(v.get("Size", 0)))
                            vol_types.append(v.get("VolumeType", "gp3"))
                            vol_perf.append((v.get("Iops"), v.get("Throughput")))
                    shared_kept_shown: list[str] = []
                    shared_delete_shown: list[str] = []
                    shared_unset_shown: list[str] = []
                    if shared:
                        # Shared volumes are snapshotted (they stay in
                        # volume_ids) but never deleted by the plan.
                        shared_ids = {s[0] for s in shared}
                        shared_kept_shown = [
                            resolve_display_id(x, "vol", redact)
                            for x in kept_volume_ids
                            if x in shared_ids
                        ]
                        kept_volume_ids = [
                            x for x in kept_volume_ids if x not in shared_ids
                        ]
                        shared_delete_shown = [
                            resolve_display_id(b["Ebs"]["VolumeId"], "vol", redact)
                            for b in bdms
                            if b.get("Ebs")
                            and b["Ebs"]["VolumeId"] in shared_ids
                            and b["Ebs"].get("DeleteOnTermination") is True
                        ]
                        shared_unset_shown = [
                            resolve_display_id(b["Ebs"]["VolumeId"], "vol", redact)
                            for b in bdms
                            if b.get("Ebs")
                            and b["Ebs"]["VolumeId"] in shared_ids
                            and "DeleteOnTermination" not in b["Ebs"]
                        ]
                    unshared_unset_shown = [
                        resolve_display_id(b["Ebs"]["VolumeId"], "vol", redact)
                        for b in bdms
                        if b.get("Ebs")
                        and b["Ebs"]["VolumeId"] in unshared_ids
                        and "DeleteOnTermination" not in b["Ebs"]
                    ]
                    shared_shown = [
                        (resolve_display_id(vid, "vol", redact), n) for vid, n in shared
                    ]

                    total_gib = sum(vol_sizes)
                    monthly = self.monthly_cost(vol_sizes, vol_types, region)

                    # Determine age from stop time; fall back to launch time
                    # only when the stop date is unknown.
                    age_days = 0
                    stop_known = False
                    state_reason = inst.get("StateTransitionReason", "")
                    if state_reason:
                        m = _STATE_TRANSITION_RE.search(state_reason)
                        if m:
                            try:
                                stop_date = datetime.strptime(
                                    re.sub(r"\s+", " ", m.group(1)),
                                    "%Y-%m-%d %H:%M:%S",
                                ).replace(tzinfo=timezone.utc)
                                age_days = max(0, (now - stop_date).days)
                                stop_known = True
                            except ValueError:
                                pass
                    if not stop_known and inst.get("LaunchTime"):
                        launch = inst["LaunchTime"]
                        if launch.tzinfo is None:
                            launch = launch.replace(tzinfo=timezone.utc)
                        age_days = max(0, (now - launch).days)

                    # Too recently stopped to judge. With an unknown stop time
                    # the launch age is not a stop age, so keep the finding.
                    if stop_known and age_days < MIN_STOPPED_DAYS:
                        continue

                    display_id = resolve_display_id(raw_id, "i", redact)

                    # A Spot Instance is reported without a command: cancelling
                    # its disabled request makes the Spot service terminate it
                    # (volumes set to delete on termination are deleted), and
                    # terminating it re-opens a persistent request (EC2 user
                    # guide, "Manage your Spot Instances", "Terminate a Spot
                    # Instance"; "State changes for a Spot request").
                    is_spot = inst.get("InstanceLifecycle") == "spot"
                    spot_request: str | None = None
                    if is_spot:
                        request_id = inst.get("SpotInstanceRequestId")
                        spot_request = (
                            resolve_display_id(request_id, "sir", redact)
                            if request_id
                            else "unknown"
                        )
                        monthly = 0.0

                    evidence = self.build_evidence(
                        region,
                        vol_sizes,
                        vol_types,
                        age_days,
                        stop_known,
                        len(kept_volume_ids),
                        vol_perf,
                        attached_count=len(vol_sizes) + len(shared),
                        shared_count=len(shared),
                        shared_gib=shared_gib,
                    )
                    for sid, n in shared_shown:
                        evidence.append(self.shared_volume_fact(sid, n, spot=is_spot))
                    if not is_spot:
                        for sid in shared_kept_shown:
                            evidence.append(self.shared_kept_fact(sid))
                        for sid in shared_delete_shown:
                            evidence.append(
                                f"Volume {sid} has DeleteOnTermination=true on "
                                "this instance."
                            )
                        for sid in shared_unset_shown:
                            evidence.append(
                                f"Volume {sid}: DescribeInstances returned no "
                                "DeleteOnTermination value for it on this "
                                "instance."
                            )
                        for sid in unshared_unset_shown:
                            evidence.append(
                                f"Volume {sid}: DescribeInstances returned no "
                                "DeleteOnTermination value for it on this "
                                "instance; the plan has no delete-volume step for "
                                "it and counts its cost in the savings."
                            )
                    if shared and not vol_sizes:
                        evidence.append(
                            "Cost not counted: every volume of this instance is also "
                            "attached to another instance."
                        )
                    if is_spot:
                        evidence.append(
                            f"Spot Instance from request {spot_request} "
                            "(InstanceLifecycle spot)"
                        )
                        evidence.append(NO_COMMAND_EVIDENCE)

                    findings.append(
                        Finding(
                            detector_id=self.DETECTOR_ID,
                            resource_type=self.RESOURCE_TYPE,
                            display_id=display_id,
                            region=region,
                            size_label=f"{total_gib:.0f} GiB",
                            age_days=age_days,
                            evidence=evidence,
                            monthly_cost_usd=monthly,
                            cost_is_estimate=True,
                            exorcism_plan=with_redaction_notice(
                                self.exorcism(
                                    display_id,
                                    region,
                                    cost=monthly,
                                    volume_ids=volume_ids,
                                    keep_volume_ids=kept_volume_ids,
                                    redact=redact,
                                    spot_request=spot_request,
                                    shared_volumes=shared_shown,
                                    all_shared=bool(shared) and not vol_sizes,
                                ),
                                redact,
                            ),
                        )
                    )

        return findings

    # -- Auto Scaling membership ---------------------------------------------

    @staticmethod
    def _scaling_instance_ids(session: boto3.Session, region: str) -> set[str]:
        """IDs of instances in any Auto Scaling group or warm pool of the region.

        DescribeAutoScalingGroups (paginator) lists the instances of each
        group; for a group with a WarmPoolConfiguration DescribeWarmPool
        (paginator) lists the warm pool instances. Errors propagate.
        """
        autoscaling = session.client("autoscaling", region_name=region)
        ids: set[str] = set()
        warm_groups: list[str] = []
        for page in paginate_all(autoscaling.get_paginator("describe_auto_scaling_groups")):
            for group in page.get("AutoScalingGroups", []):
                ids.update(
                    i["InstanceId"] for i in group.get("Instances", []) if i.get("InstanceId")
                )
                if group.get("WarmPoolConfiguration"):
                    warm_groups.append(group["AutoScalingGroupName"])
        for name in warm_groups:
            for page in paginate_all(
                autoscaling.get_paginator("describe_warm_pool"),
                AutoScalingGroupName=name,
            ):
                ids.update(
                    i["InstanceId"] for i in page.get("Instances", []) if i.get("InstanceId")
                )
        return ids

    # -- evidence ------------------------------------------------------------

    @staticmethod
    def shared_volume_fact(volume: str, others: int, spot: bool = False) -> str:
        """The Multi-Attach fact for a volume also attached to other instances."""
        head = (
            f"Volume {volume} is also attached to {others} other instance(s) "
            "(Multi-Attach). AWS deletes a Multi-Attach volume on termination if the "
            "last attached instance is terminated and that instance is configured to "
            "delete it"
        )
        if spot:
            return (
                f"{head}. No command is given for this Spot Instance; snapshot this "
                "volume before cancelling the request or terminating the instance."
            )
        # EBS user guide, "Attach an EBS volume to multiple EC2 instances using
        # Multi-Attach", "Considerations and limitations". The page does not
        # define "last attached instance", so the text does not say which one it is.
        return (
            f"{head}; when the instances have different settings, the last attached "
            "instance's setting decides. This plan snapshots it first and has no "
            "delete-volume command for it, so terminating the instances it is "
            "attached to may delete it or leave it (still billed). AWS advises "
            "enabling or disabling delete on termination for all of the instances it "
            "is attached to, for predictable behavior. Its cost is not counted "
            "because terminating this instance may not free it."
        )

    @staticmethod
    def shared_kept_fact(volume: str) -> str:
        """Evidence for a shared volume set to stay on termination of this instance."""
        return (
            f"Volume {volume} is set to stay on termination of this instance "
            "(DeleteOnTermination=false); the plan does not delete it."
        )

    @staticmethod
    def build_evidence(
        region: str,
        sizes_gib: list[float],
        volume_types: list[str],
        age_days: int,
        stop_known: bool,
        kept_count: int,
        perf: list[tuple[int | None, int | None]] | None = None,
        attached_count: int | None = None,
        shared_count: int = 0,
        shared_gib: float = 0.0,
    ) -> list[str]:
        """Evidence lines for a stopped instance (also used by the demo).

        *perf* holds an (Iops, Throughput) pair per volume, if known.
        *attached_count* is every attached volume, shared ones included
        (default: the number of *sizes_gib*); *sizes_gib* lists only the
        volumes that are not shared.
        """
        age_basis = "since stopped" if stop_known else "since launch"
        count = len(sizes_gib) if attached_count is None else attached_count
        storage_label = (
            "Attached storage not shared with other instances"
            if shared_count
            else "Total attached storage"
        )
        evidence = [
            "Instance state: stopped",
            f"Attached EBS volumes: {count}",
            f"{storage_label}: {sum(sizes_gib):.0f} GiB",
        ]
        if shared_count:
            evidence.append(
                f"Not counted: {shared_gib:.0f} GiB on {shared_count} volume(s) "
                "also attached to other instances."
            )
        evidence.append(f"Age: {age_days} days {age_basis}")
        if not stop_known:
            evidence.append("Stop time: unknown (age counted from launch)")
        if kept_count:
            evidence.append(
                f"Volumes kept by AWS after termination "
                f"(DeleteOnTermination=false): {kept_count}"
            )
        for vt in volume_types:
            note = type_rate_missing_note(region, vt)
            if note and note not in evidence:
                evidence.append(note)
        pairs = perf if perf is not None else [(None, None)] * len(volume_types)
        for vt, (iops, tput) in zip(volume_types, pairs):
            perf_note = provisioned_perf_note(vt, iops, tput)
            if perf_note and perf_note not in evidence:
                evidence.append(perf_note)
        if region not in _REGIONS:
            evidence.append(
                f"Note: price used us-east-1 fallback rate "
                f"(region '{region}' not in price table)"
            )
        return evidence

    # -- monthly_cost --------------------------------------------------------

    @staticmethod
    def monthly_cost(
        sizes_gib: list[float],
        volume_types: list[str],
        region: str,
    ) -> float:
        """Return total monthly EBS storage cost for all attached volumes.

        Formula: sum of (price_per_gib[region][type] * size_gib) per volume.
        Falls back to us-east-1 if region not in price table.
        """
        if not sizes_gib:
            return 0.0
        total = 0.0
        for sz, vt in zip(sizes_gib, volume_types):
            if sz <= 0:
                continue
            rate, _ = _get_rate(region, vt)
            total += rate * sz
        return round(total, 2)

    # -- exorcism ------------------------------------------------------------

    @staticmethod
    def exorcism(
        display_id: str,
        region: str,
        *,
        cost: float = 0.0,
        volume_ids: list[str] | None = None,
        keep_volume_ids: list[str] | None = None,
        redact: bool = True,
        spot_request: str | None = None,
        shared_volumes: list[tuple[str, int]] | None = None,
        all_shared: bool = False,
        **kwargs: Any,
    ) -> str:
        """Build the cleanup script.

        *keep_volume_ids* are the volumes with DeleteOnTermination=false: AWS
        keeps them when the instance is terminated, so the script waits for
        termination and deletes each of them (every volume in *volume_ids*
        has been snapshotted and the snapshot waited on before that).

        *shared_volumes* are (volume as shown, other instance count) pairs for
        Multi-Attach volumes also attached to other instances; they are
        snapshotted (they are in *volume_ids*) and get a comment, but the plan
        has no delete-volume command for them. *all_shared* adds a comment
        that every volume of the instance is shared.

        *spot_request* (the request ID as shown) marks a Spot Instance: the
        plan then has comments only and no terminate command; each shared
        volume gets a comment saying to snapshot it first.
        """
        if spot_request is not None:
            spot_shared = "".join(
                "# "
                + StoppedInstanceDetector.shared_volume_fact(vid, n, spot=True)
                + "\n"
                for vid, n in (shared_volumes or [])
            )
            return (
                f"# REVIEW BEFORE RUNNING\n"
                f"set -euo pipefail\n"
                f"# Zombie: Stopped EC2 Instance with EBS Storage (Tombstone)\n"
                f"# Estimated monthly savings: ${cost:.2f}\n"
                f"# Spot Instance from request {spot_request} (InstanceLifecycle spot).\n"
                f"# AWS: the request of a stopped Spot Instance is disabled (or cancelled if it expired).\n"
                f"# Cancelling a disabled request makes the Spot service terminate the stopped instance;\n"
                f"# volumes set to delete on termination are then deleted and cannot be recovered.\n"
                f"# Terminating the instance instead re-opens a persistent request so that a new Spot\n"
                f"# Instance can be launched. Snapshot the volumes you need before either step.\n"
                f"{spot_shared}"
                f"# No command is given.\n"
            )
        shared_comments = "".join(
            "# "
            + StoppedInstanceDetector.shared_volume_fact(vid, n)
            + "\n"
            + f"# If the snapshot step for {vid} fails (for example because another "
            "plan's terminate step already made AWS delete it), this plan stops "
            "there before terminating anything.\n"
            for vid, n in (shared_volumes or [])
        )
        if shared_volumes:
            shared_comments += (
                "# If this plan stops at a snapshot or wait step, the snapshots it "
                "already made are kept.\n"
                "# Rerunning this plan, and running the plan from a new scan, both "
                "start with a new create-snapshot step for each volume of this "
                "instance; neither reuses a snapshot from an earlier run.\n"
                "# Before you run a plan for this instance again, run the scan "
                "again to see whether each shared volume still exists.\n"
            )
        if all_shared:
            shared_comments += (
                "# Every volume of this instance is also attached to another instance, "
                "so terminating it may not lower the bill. The snapshots this plan "
                "creates are kept until you delete them.\n"
            )
        volume_ids = volume_ids or []
        keep_volume_ids = keep_volume_ids or []
        snap_steps = ""
        billed_note = (
            "# Completed snapshots are billed until you delete them.\n"
            if volume_ids
            else ""
        )
        step = 0
        for i, vid in enumerate(volume_ids, 1):
            var = f"SNAPSHOT_ID_{i}"
            step += 1
            snap_steps += (
                f"\n# Step {step} - snapshot volume before terminating\n"
                f"{snapshot_create_block(var, resolve_display_id(vid, 'vol', redact), region)}"
            )
            step += 1
            snap_steps += (
                f"\n# Step {step} - wait until the snapshot is complete\n"
                f"{snapshot_wait_block(var, region, stopped_instance=True)}"
            )

        terminate_step = step + 1
        after_steps = ""
        if keep_volume_ids:
            step = terminate_step + 1
            after_steps += (
                f"\n# Step {step} - wait until the instance is terminated\n"
                f"aws ec2 wait instance-terminated \\\n"
                f"  --instance-ids {display_id} \\\n"
                f"  --region {region} \\\n"
                f"  --no-cli-pager\n"
            )
            for vid in keep_volume_ids:
                step += 1
                after_steps += (
                    f"\n# Step {step} - delete a volume with DeleteOnTermination=false "
                    f"(AWS keeps it; its snapshot is complete above)\n"
                    f"aws ec2 delete-volume \\\n"
                    f"  --volume-id {resolve_display_id(vid, 'vol', redact)} \\\n"
                    f"  --region {region} \\\n"
                    f"  --no-cli-pager\n"
                )
        return (
            f"# REVIEW BEFORE RUNNING\n"
            f"set -euo pipefail\n"
            f"# Zombie: Stopped EC2 Instance with EBS Storage (Tombstone)\n"
            f"# Estimated monthly savings: ${cost:.2f}\n"
            f"{billed_note}"
            f"# NOTE: an Elastic IP associated with this instance stays allocated (and\n"
            f"# billed) after the instance is terminated. The Elastic IP check reports\n"
            f"# it separately once it is unassociated.\n"
            f"{shared_comments}"
            f"{snap_steps}\n"
            f"# Step {terminate_step} - terminate the instance (all snapshots are complete)\n"
            f"aws ec2 terminate-instances \\\n"
            f"  --instance-ids {display_id} \\\n"
            f"  --region {region} \\\n"
            f"  --no-cli-pager\n"
            f"{after_steps}"
        )
