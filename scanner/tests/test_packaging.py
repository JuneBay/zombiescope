"""
Packaging tests: the installed package must carry its price tables and the
report schema (``pip install ./scanner`` must give a working CLI).
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

SCANNER_DIR = Path(__file__).parent.parent
REPO_ROOT = SCANNER_DIR.parent
ROOT_SCHEMA = REPO_ROOT / "schema" / "report.schema.json"
PACKAGE_SCHEMA = SCANNER_DIR / "zombiescope" / "schema" / "report.schema.json"
PRICE_TABLES = ("ebs", "ec2", "eip", "elb", "nat")


def test_package_schema_is_byte_identical_to_repo_schema() -> None:
    """scanner/zombiescope/schema/report.schema.json is an exact copy of schema/report.schema.json."""
    assert ROOT_SCHEMA.is_file()
    assert PACKAGE_SCHEMA.is_file()
    assert PACKAGE_SCHEMA.read_bytes() == ROOT_SCHEMA.read_bytes(), (
        "Package schema differs from the repo-root schema; copy schema/report.schema.json "
        "to scanner/zombiescope/schema/report.schema.json"
    )


def test_resources_load_through_importlib() -> None:
    from zombiescope.resources import load_price_table, load_report_schema

    for name in PRICE_TABLES:
        assert "regions" in load_price_table(name)
    assert load_report_schema()["title"] == "ZombieScope Report"


def test_pyproject_declares_package_data() -> None:
    text = (SCANNER_DIR / "pyproject.toml").read_text(encoding="utf-8")
    assert "[tool.setuptools.package-data]" in text
    assert "prices/*.json" in text
    assert "schema/*.json" in text


def _copy_source(dest: Path) -> Path:
    """Copy pyproject.toml and the zombiescope package (no caches) to *dest*."""
    src = dest / "src"
    src.mkdir()
    shutil.copy2(SCANNER_DIR / "pyproject.toml", src / "pyproject.toml")
    shutil.copytree(
        SCANNER_DIR / "zombiescope",
        src / "zombiescope",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    return src


def test_wheel_contains_data_and_installed_cli_imports(tmp_path: Path) -> None:
    """Build a wheel offline, check its contents, install it with --target and import the CLI."""
    if importlib.util.find_spec("setuptools") is None:
        pytest.skip(
            "setuptools is not installed, so pip cannot build the wheel offline "
            "with --no-build-isolation (install the scanner[dev] extras)"
        )

    # Build from a copy of scanner/ so build artefacts do not land in the repo.
    src = _copy_source(tmp_path)
    wheel_dir = tmp_path / "wheels"
    build = subprocess.run(
        [
            sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation",
            "--no-index", "-w", str(wheel_dir), str(src),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )
    if build.returncode != 0:
        out = build.stdout + build.stderr
        if "No matching distribution" in out or "Could not find a version" in out:
            pytest.skip(f"pip cannot build offline: {out[-500:]}")
        pytest.fail(f"pip wheel failed:\n{out}")

    wheels = list(wheel_dir.glob("zombiescope-*.whl"))
    assert len(wheels) == 1, wheels
    names = set(zipfile.ZipFile(wheels[0]).namelist())
    for name in PRICE_TABLES:
        assert f"zombiescope/prices/{name}.json" in names
    assert "zombiescope/schema/report.schema.json" in names

    target = tmp_path / "site"
    install = subprocess.run(
        [
            sys.executable, "-m", "pip", "install", "--no-deps", "--no-index",
            "--target", str(target), str(wheels[0]),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )
    assert install.returncode == 0, install.stdout + install.stderr

    code = (
        "import pathlib, sys\n"
        "import zombiescope, zombiescope.cli, zombiescope.report as r\n"
        f"target = pathlib.Path({str(target)!r}).resolve()\n"
        "pkg = pathlib.Path(zombiescope.__file__).resolve()\n"
        "assert target in pkg.parents, pkg\n"
        "assert r._load_schema()['title'] == 'ZombieScope Report'\n"
        "print('ok', pkg)\n"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = str(target)
    run = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(tmp_path),
        env=env,
        timeout=120,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert run.stdout.startswith("ok")
