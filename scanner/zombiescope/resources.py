"""
Package-data loaders.

Price tables (``zombiescope/prices/*.json``) and the report schema
(``zombiescope/schema/report.schema.json``) ship inside the package, so they
are read through importlib.resources and work from an installed wheel.
"""

from __future__ import annotations

import json
from importlib import resources
from typing import Any

_PACKAGE = "zombiescope"


def load_price_table(name: str) -> dict[str, Any]:
    """Load ``prices/<name>.json`` (for example ``"ebs"``) as a dict."""
    text = (
        resources.files(_PACKAGE)
        .joinpath("prices", f"{name}.json")
        .read_text(encoding="utf-8")
    )
    data: dict[str, Any] = json.loads(text)
    return data


def load_report_schema() -> dict[str, Any]:
    """Load the report JSON schema bundled with the package."""
    text = (
        resources.files(_PACKAGE)
        .joinpath("schema", "report.schema.json")
        .read_text(encoding="utf-8")
    )
    schema: dict[str, Any] = json.loads(text)
    return schema
