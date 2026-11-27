#!/usr/bin/env python3
"""Run a simulated AWS account on this computer, so `zombiescope scan` can be
tried without an AWS account.

It starts a local moto server (http://127.0.0.1:5055 by default), adds a few
idle resources to it in two regions (us-east-1, eu-west-1), and waits until
you press Ctrl+C. Point the scanner at it with AWS_ENDPOINT_URL and fake keys
(see "Try it without an AWS account" in README.md).

Seeded per region: one unattached gp3 volume, one Elastic IP with no
association, and one stopped t3.large instance. Their creation and stop times
are moved into the past so the scanner's own age rules apply. No orphan
snapshot is seeded: moto does not implement DescribeLockedSnapshots, which
that check calls.

Needs the dev extras: pip install -e "scanner[dev]" (moto with its server).
Nothing here talks to real AWS: the clients use fake keys and the local
endpoint only.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import datetime, timedelta, timezone

REGIONS = ["us-east-1", "eu-west-1"]
# region -> (volume age in days, volume size in GiB, days since the instance stopped)
_SEED = {"us-east-1": (120, 500, 90), "eu-west-1": (45, 100, 40)}

_FAKE_ENV = {
    "AWS_ACCESS_KEY_ID": "testing",
    "AWS_SECRET_ACCESS_KEY": "testing",
    "AWS_SESSION_TOKEN": "testing",
    "AWS_DEFAULT_REGION": "us-east-1",
    "AWS_CONFIG_FILE": os.devnull,
    "AWS_SHARED_CREDENTIALS_FILE": os.devnull,
    "AWS_EC2_METADATA_DISABLED": "true",
}


def use_fake_credentials() -> None:
    """Fake keys and no config files for this process, so no real account is reachable."""
    os.environ.update(_FAKE_ENV)
    os.environ.pop("AWS_PROFILE", None)


def seed(endpoint: str, now: datetime | None = None) -> None:
    """Add the demo resources to the moto server running in this process at `endpoint`."""
    import boto3
    from moto.core import DEFAULT_ACCOUNT_ID
    from moto.ec2.models import ec2_backends

    now = now or datetime.now(timezone.utc)
    for region in REGIONS:
        vol_days, vol_gib, stop_days = _SEED[region]
        ec2 = boto3.client("ec2", region_name=region, endpoint_url=endpoint)
        backend = ec2_backends[DEFAULT_ACCOUNT_ID][region]

        vol = ec2.create_volume(AvailabilityZone=f"{region}a", Size=vol_gib, VolumeType="gp3")["VolumeId"]
        backend.volumes[vol].create_time = now - timedelta(days=vol_days)

        ec2.allocate_address(Domain="vpc")

        image = ec2.describe_images(Owners=["amazon"])["Images"][0]["ImageId"]
        inst = ec2.run_instances(ImageId=image, MinCount=1, MaxCount=1, InstanceType="t3.large")[
            "Instances"
        ][0]["InstanceId"]
        ec2.stop_instances(InstanceIds=[inst])
        obj = backend.get_instance(inst)
        stopped_at = (now - timedelta(days=stop_days)).strftime("%Y-%m-%d %H:%M:%S")
        obj._reason = f"User initiated ({stopped_at} GMT)"
        obj.launch_time = (now - timedelta(days=stop_days + 30)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=5055, help="local port (default: 5055)")
    args = parser.parse_args(argv)

    use_fake_credentials()
    from moto.server import ThreadedMotoServer

    server = ThreadedMotoServer(ip_address="127.0.0.1", port=args.port)
    server.start()
    endpoint = f"http://127.0.0.1:{args.port}"
    try:
        seed(endpoint)
        print(f"Simulated AWS account ready at {endpoint} (regions: {', '.join(REGIONS)}).")
        print("In another terminal, set fake keys and this endpoint, then run zombiescope scan.")
        print("Press Ctrl+C to stop.", flush=True)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
    finally:
        server.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
