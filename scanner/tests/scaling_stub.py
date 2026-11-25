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
