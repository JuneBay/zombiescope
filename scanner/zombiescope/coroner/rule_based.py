"""
Rule-based coroner that generates plain-English explanations for zombie resources.

The RuleBasedCoroner class receives a Finding (sanitised view of a resource)
and produces a coroner object with cause_of_death, risk, and check_first items.

This coroner runs on the user's machine and never sees account IDs, ARNs, or
raw resource identifiers – only the sanitised Finding fields.
"""

from __future__ import annotations

from typing import Any

from zombiescope.detectors.base import Finding


class RuleBasedCoroner:
    """Generates cause-of-death explanations for zombie resources.

    Usage:
        coroner = RuleBasedCoroner()
        explanation = coroner.explain(finding)
        # explanation is a dict with keys:
        #   cause_of_death: str
        #   risk: str
        #   check_first: list[str]
    """

    # Explanation templates per detector_id
    EXPLANATIONS: dict[str, dict[str, Any]] = {
        "ebs_unattached": {
            "cause_of_death": (
                "This EBS volume was created {age_days} days ago and is not attached to "
                "any instance. It is storing {size_label} of data but serving no instance, "
                "yet AWS charges you for the unused storage every month."
            ),
            "risk": (
                "Deleting this volume destroys its data if no snapshot "
                "has been taken. A deleted volume cannot be restored unless a "
                "Recycle Bin retention rule matches it. "
                "While it is in the Recycle Bin it is billed at the same rate, so "
                "the savings start when the retention period ends. "
                "Verify the data is no longer needed before proceeding."
            ),
            "check_first": [
                "Confirm the volume is not needed for archival or compliance.",
                "Check if a recent snapshot exists as a backup.",
                "Verify no instance references this volume in tags or metadata.",
            ],
        },
        "elastic_ip": {
            "cause_of_death": (
                "This Elastic IP address has been unassociated (not attached to any "
                "instance) for at least {age_days} days. AWS charges for idle EIPs "
                "whether they are in use or not."
            ),
            "risk": (
                "Releasing an EIP is low-risk: no data is stored or lost. "
                "A released address goes back to the pool. AWS says you might be "
                "able to recover it, but not if it was allocated to another "
                "account or recovery would exceed your Elastic IP quota."
            ),
            "check_first": [
                "Verify the IP is no longer used by any DNS records or external services.",
                "Confirm no application depends on this specific IP address.",
                "Check if this EIP is reserved for compliance or audit reasons.",
            ],
        },
        "stopped_instance": {
            "cause_of_death": (
                "This EC2 instance has been stopped for {age_days} days, yet the "
                "{size_label} of attached EBS storage is still reserved and charged "
                "monthly. A stopped instance with data but no traffic is a common zombie."
            ),
            "risk": (
                "Terminating a stopped instance destroys the EBS volumes marked "
                "DeleteOnTermination=true. Volumes marked DeleteOnTermination=false are "
                "kept by AWS and keep costing money, so the plan deletes them after "
                "their snapshot is complete. The plan snapshots every attached volume "
                "first, so no data is lost, but you cannot restart the instance afterward. "
                "The plan does not keep the instance's configuration (AMI, launch "
                "settings, instance type, network and IAM settings); only the volume "
                "snapshots are kept."
            ),
            "check_first": [
                "Verify this instance is no longer part of your active infrastructure.",
                "Review CloudWatch metrics to confirm no recent activity.",
                "Check auto-scaling groups or launch templates for references.",
            ],
        },
        "orphan_snapshot": {
            "cause_of_death": (
                "This EBS snapshot is over {age_days} days old, its source volume ID "
                "is not found, and it is not referenced by any AMI, launch template "
                "or launch configuration. Snapshot copies "
                "(for example cross-region or cross-account disaster-recovery copies) "
                "carry an arbitrary volume ID, so this may be a copy kept on purpose. "
                "AWS charges you monthly for snapshot storage."
            ),
            "risk": (
                "A deleted snapshot cannot be restored unless a Recycle Bin "
                "retention rule matches it. While it is in the Recycle Bin it is "
                "billed at the same rate, so the savings start when the retention "
                "period ends. The source "
                "volume ID is not found and no AMI, launch template or launch "
                "configuration references this snapshot, but "
                "it may be a copy (for example a disaster-recovery copy) with an "
                "arbitrary volume ID. Do not delete it unless you are sure it is "
                "not a copy you keep on purpose and you no longer need the data or "
                "have another backup of it."
            ),
            "check_first": [
                "Check that the snapshot is not a copy you keep on purpose (for example a cross-region or cross-account disaster-recovery copy).",
                "Verify you have an alternative backup of this data.",
                "Check if any non-standard tooling (custom backup scripts) might reference it.",
                "Confirm the snapshot is older than your organization's retention policy.",
            ],
        },
        "load_balancer": {
            "cause_of_death": (
                "This load balancer has no registered targets, or only draining or unused "
                "ones, and has likely been unused for "
                "{age_days} days. AWS charges for the load balancer itself every hour, "
                "regardless of traffic or targets."
            ),
            "risk": (
                "Deleting a load balancer is low-risk if it has no active targets. "
                "However, verify no external traffic is still routed to its DNS name "
                "before deletion."
            ),
            "check_first": [
                "Verify no auto-scaling group or external service is attached.",
                "Check if any DNS records point to this load balancer.",
                "Confirm the target groups have no registered targets on purpose, "
                "or only draining ones.",
            ],
        },
        "nat_gateway": {
            "cause_of_death": (
                "This NAT Gateway has been idle or underutilized for {age_days} days and "
                "processed virtually no outbound traffic in the past 14 days but is still "
                "charged hourly. Less than 1 MiB was sent out through it to destinations "
                "in the last 14 days (BytesOutToDestination); check whether anything "
                "still routes through it."
            ),
            "risk": (
                "Deleting a NAT Gateway is low-risk from a data perspective: it does not "
                "store data. However, any instance relying on this NAT for outbound access "
                "will lose connectivity."
            ),
            "check_first": [
                "Verify no subnets are configured to use this NAT Gateway in their routes.",
                "Check for auto-scaling groups that might create instances expecting this NAT.",
                "Review logs to confirm there is no active outbound traffic.",
            ],
        },
    }

    # Wording used when the scanner has no reliable age for the resource
    # (age_days == 0 for these types: the AWS APIs do not say how long the
    # resource has been idle). These texts state no number of days.
    NO_AGE_CAUSE_OF_DEATH: dict[str, str] = {
        "elastic_ip": (
            "This Elastic IP address is not associated with any instance or network "
            "interface. AWS charges an hourly fee for every public IPv4 address, "
            "including idle ones. AWS does not report how long it has been idle."
        ),
        "load_balancer": (
            "This load balancer has no registered targets, or only draining or unused "
            "ones, so it is not serving traffic. "
            "AWS charges for the load balancer itself every hour, regardless of traffic "
            "or targets. AWS does not report how long it has been without targets."
        ),
        "nat_gateway": (
            "This NAT Gateway processed virtually no outbound traffic during the "
            "observation window shown in the evidence, but it is still charged hourly. "
            "Less than 1 MiB was sent out through it to destinations in the last 14 "
            "days (BytesOutToDestination); check whether anything still routes "
            "through it. AWS does not report how "
            "long it has been idle."
        ),
    }

    def _elastic_ip_cause(self, finding: Finding) -> str | None:
        """Cause of death for an Elastic IP whose cost is 0, or None.

        Service-managed address, address of an unknown service state (older
        botocore), and addresses of an IPAM or other pool. The BYOIP and Amazon
        pool wording stays in ``_cause_of_death``.
        """
        prefix = "Managed by service: "
        for item in finding.evidence:
            if item.startswith(prefix):
                service = item[len(prefix):].split(" ", 1)[0]
                return (
                    f"This address is managed by {service} and is not associated. "
                    "Its cost is not counted because no release command is given."
                )
        if any(item.startswith("Service-managed or not is not known") for item in finding.evidence):
            return (
                "This Elastic IP address is not associated with any instance or "
                "network interface. Whether an AWS service manages it is not known "
                "(older botocore), so no release command is given and its cost is "
                "not counted. AWS does not report how long it has been idle."
            )
        pool_prefix = "Address pool: "
        for item in finding.evidence:
            if item.startswith(pool_prefix) and (
                "(IPAM pool;" in item or "(not the Amazon pool; the scan does not" in item
            ):
                pool = item[len(pool_prefix):].split(" (", 1)[0]
                return (
                    f"This address is from the pool {pool}. Its cost is not counted: "
                    "BYOIP and COIP addresses are not charged, and an address in an "
                    "Amazon-provided contiguous IPv4 block is charged from the time "
                    "the block is provisioned (VPC pricing, sections Public IPv4 "
                    "Address and Amazon-provided contiguous IPv4 block), so "
                    "releasing it may not lower the bill. It is reported because it "
                    "is not associated."
                )
        return None

    def _cause_of_death(self, finding: Finding, template: dict[str, Any]) -> str:
        """Pick the cause-of-death wording for *finding*.

        The age wording follows what the age really measures:
        - EBS volume: age comes from CreateTime, not from the time it was detached.
        - Stopped instance: stop date when known, otherwise LaunchTime (the
          detector marks this with "since launch" in the evidence).
        At age 0 no number of days is stated.
        """
        det = finding.detector_id
        age = finding.age_days
        size = finding.size_label

        if det == "elastic_ip":
            special = self._elastic_ip_cause(finding)
            if special is not None:
                return special

        if det == "nat_gateway" and any(
            item.startswith("No BytesOutToDestination datapoints") for item in finding.evidence
        ):
            return (
                "CloudWatch returned no BytesOutToDestination datapoints for this NAT "
                "gateway for the past 14 days, so how much traffic went through it is "
                "not known. Check whether anything still routes through it."
            )

        if age == 0 and det in self.NO_AGE_CAUSE_OF_DEATH:
            if det == "elastic_ip" and any(
                "AWS does not charge for BYOIP addresses" in item
                for item in finding.evidence
            ):
                return (
                    "This Elastic IP address is not associated with any instance or "
                    "network interface. AWS does not charge for BYOIP public IPv4 "
                    "addresses (VPC pricing, Public IPv4 Address); this address is "
                    "reported because it is not associated. AWS does not report how "
                    "long it has been idle."
                )
            return self.NO_AGE_CAUSE_OF_DEATH[det]

        if det == "ebs_unattached":
            when = "less than a day ago" if age == 0 else f"{age} days ago"
            return (
                f"This EBS volume was created {when} and is not attached to any "
                f"instance. It is storing {size} of data but serving no instance, "
                "yet AWS charges you for the unused storage every month. AWS does "
                "not report when it was detached."
            )

        if det == "stopped_instance":
            launch_based = any("since launch" in item for item in finding.evidence)
            if launch_based:
                when = "less than a day ago" if age == 0 else f"{age} days ago"
                lead = f"This EC2 instance was launched {when} and is now stopped"
            elif age == 0:
                lead = "This EC2 instance was stopped less than a day ago"
            else:
                lead = f"This EC2 instance has been stopped for {age} days"
            if any(
                item == "Cost not counted: every volume of this instance is also "
                "attached to another instance."
                for item in finding.evidence
            ):
                return (
                    f"{lead}. Every EBS volume attached to it is also attached to "
                    "another instance (Multi-Attach), so terminating it may not "
                    "lower the storage bill."
                )
            shared_some = any("(Multi-Attach)" in item for item in finding.evidence)
            if shared_some:
                return (
                    f"{lead}, yet the {size} of attached EBS storage that is not "
                    "shared with other instances is still reserved and charged "
                    "monthly. A stopped instance with data but no traffic is a "
                    "common zombie."
                )
            return (
                f"{lead}, yet the {size} of attached EBS storage is still reserved "
                "and charged monthly. A stopped instance with data but no traffic is "
                "a common zombie."
            )

        if det == "orphan_snapshot" and age == 0:
            return (
                "This EBS snapshot is less than a day old, its source volume ID is "
                "not found, and it is not referenced by any AMI, launch template or "
                "launch configuration. Snapshot copies "
                "(for example cross-region or cross-account disaster-recovery copies) "
                "carry an arbitrary volume ID, so this may be a copy kept on purpose. "
                "AWS charges you monthly for snapshot storage."
            )

        return str(template["cause_of_death"]).format(age_days=age, size_label=size)

    def explain(self, finding: Finding) -> dict[str, Any]:
        """Generate a coroner explanation for a finding.

        Args:
            finding: The sanitised Finding object (contains only detector_id,
                    resource_type, size_label, age_days, evidence, region; never
                    account IDs, ARNs, or raw resource identifiers).

        Returns:
            A dict with:
                cause_of_death (str): Why the resource is dead.
                risk (str): Data loss or operational risk.
                check_first (list[str]): Pre-deletion checks.

        Raises:
            ValueError: If detector_id is unknown.
        """
        if finding.detector_id not in self.EXPLANATIONS:
            raise ValueError(
                f"Unknown detector_id: {finding.detector_id}. "
                f"Cannot produce coroner explanation."
            )

        template = self.EXPLANATIONS[finding.detector_id]

        # Format cause_of_death with available evidence. Types without a
        # reliable age (age_days == 0) use wording that states no day count.
        cause_of_death = self._cause_of_death(finding, template)

        risk = template["risk"]
        check_first = template["check_first"]

        # A service-managed Elastic IP has no release command in its plan.
        if finding.detector_id == "elastic_ip":
            prefix = "Managed by service: "
            for item in finding.evidence:
                if item.startswith(prefix):
                    service = item[len(prefix):].split(" ", 1)[0]
                    risk = (
                        f"No release command is given: the address is managed by "
                        f"{service}."
                    )
                    break
            else:
                if any(
                    item.startswith("Service-managed or not is not known")
                    for item in finding.evidence
                ):
                    risk = (
                        "No release command is given: whether an AWS service manages "
                        "the address is not known."
                    )

        # A Spot Instance finding has a comments-only plan.
        if finding.detector_id == "stopped_instance" and any(
            "(InstanceLifecycle spot)" in item for item in finding.evidence
        ):
            risk = (
                "No command is given for a Spot Instance. Cancelling its request "
                "terminates the stopped instance and deletes the volumes set to "
                "delete on termination; terminating it re-opens a persistent "
                "request. Snapshot the volumes you need first."
            )
            check_first = [
                *check_first,
                "Check the state of the Spot Instance request.",
            ]

        if (
            finding.detector_id == "stopped_instance"
            and not any("(InstanceLifecycle spot)" in item for item in finding.evidence)
            and any("(Multi-Attach)" in item for item in finding.evidence)
        ):
            prefix = (
                "Terminating a stopped instance destroys the EBS volumes marked "
                "DeleteOnTermination=true. Volumes marked DeleteOnTermination=false are "
                "kept by AWS and keep costing money, so the plan deletes them after "
                "their snapshot is complete. "
            )
            every_shared = any(
                item == "Cost not counted: every volume of this instance is also "
                "attached to another instance."
                for item in finding.evidence
            )
            if risk.startswith(prefix):
                if every_shared:
                    # No volume is attached only to this instance, so the
                    # sentences about such volumes do not apply.
                    risk = risk[len(prefix):]
                else:
                    risk = "For the volumes attached only to this instance: " + risk
            risk = risk.replace(
                "The plan snapshots every attached volume first, so no data is "
                "lost, but you cannot restart the instance afterward.",
                "The plan snapshots every attached volume first, but you cannot "
                "restart the instance afterward.",
            )
            risk = risk.replace(
                "network and IAM settings); only the volume snapshots are kept.",
                "network and IAM settings); the volume snapshots are kept.",
            )
            # CreateSnapshot (EC2 API reference): a snapshot of an in-use volume
            # might exclude data cached by applications or the operating system,
            # and the page says a snapshot taken after pausing the file systems
            # "should be complete", and that unmounting, snapshotting and
            # remounting the volume is "to ensure a consistent and complete
            # snapshot". These come last, after the delete-volume sentence.
            risk = (
                f"{risk} A volume also attached to another instance is snapshotted "
                "first. The plan has no delete-volume command for it; AWS deletes it "
                "on termination if the last attached instance is terminated and is "
                "set to delete it, so it may be deleted or left (still billed). "
                "A snapshot of a volume that another instance is using may not "
                "include data cached by applications or the operating system there "
                "(CreateSnapshot). The CreateSnapshot page says that if you can "
                "pause any file systems on the volume long enough to take a "
                "snapshot, the snapshot should be complete, and that if you "
                "cannot pause all file writes to the volume you should unmount "
                "the volume from within the instance, issue the snapshot command "
                "and then remount the volume to ensure a consistent and complete "
                "snapshot; it adds that you may remount and use the volume while "
                "the snapshot status is pending, and it does not say how any of "
                "this applies to a volume attached to more than one instance "
                "(CreateSnapshot)."
            )
            check_first = [
                *check_first,
                "Check the other instances each shared volume is attached to, and "
                "their delete on termination setting for it.",
            ]

        # A NAT gateway with no CloudWatch datapoints has no delete command.
        if (
            finding.detector_id == "nat_gateway"
            and any(
                item.startswith("No BytesOutToDestination datapoints")
                for item in finding.evidence
            )
        ):
            risk = f"{risk} No delete command is given because the traffic is not known."

        # Classic load balancers have registered instances, not target groups.
        if (
            finding.detector_id == "load_balancer"
            and finding.resource_type == "AWS::ElasticLoadBalancing::LoadBalancer"
        ):
            cause_of_death = (
                "This Classic load balancer has no registered instances, so it is "
                "not serving traffic. AWS charges for the load balancer itself every "
                "hour, regardless of traffic. AWS does not report how long it has "
                "been without instances."
            )
            check_first = [
                "Verify no auto-scaling group or external service is attached.",
                "Check if any DNS records point to this load balancer.",
                "Confirm it has no registered instances on purpose.",
            ]

        return {
            "cause_of_death": cause_of_death,
            "risk": risk,
            "check_first": check_first,
        }
