"""Stub autoscaling/ecs clients for tests that use a single fake client per session.

The load balancer detector reads Auto Scaling groups and ECS services before it
reports a load balancer. `EMPTY_SCALING` answers every paginator with one empty
page (no Auto Scaling groups, no ECS clusters). No test calls AWS.
"""

from __future__ import annotations

from typing import Any


class _EmptyPaginator:
    def paginate(self, **kwargs: Any):
        yield {}


class EmptyScalingClient:
    def get_paginator(self, name: str) -> _EmptyPaginator:
        return _EmptyPaginator()


EMPTY_SCALING = EmptyScalingClient()
SCALING_SERVICES = ("autoscaling", "ecs")



def _real_ec2_meta() -> Any:
    """The `meta` of a real boto3 EC2 client (no network call is made).

    Stub EC2 clients expose it so detectors can read the service model.
    """
    import boto3

    return boto3.client(
        "ec2",
        region_name="us-east-1",
        aws_access_key_id="test",
        aws_secret_access_key="test",
    ).meta


EC2_META = _real_ec2_meta()
