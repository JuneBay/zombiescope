"""scanner/tools/demo_moto_server.py: the simulated account in README's
"Try it without an AWS account" gives the scan shown in the demo video.

The test starts the tool's moto server on a free local port, seeds it with the
tool's own seed(), and runs the real CLI against it through AWS_ENDPOINT_URL and
fake keys, as README step 3 does. Unlike step 3, it also sets the rest of the
tool's _FAKE_ENV (a fake session token, AWS_CONFIG_FILE and
AWS_SHARED_CREDENTIALS_FILE pointed at the null device, and
AWS_EC2_METADATA_DISABLED=true) and removes AWS_PROFILE, so the test machine's
own AWS settings cannot affect the result.
"""

from __future__ import annotations

import importlib.util
import json
import socket
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load_tool():
    spec = importlib.util.spec_from_file_location(
        "demo_moto_server_under_test", ROOT / "scanner/tools/demo_moto_server.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_scan_against_demo_server_matches_the_video(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("flask", reason="moto server needs the dev extras (moto[server])")
    tool = _load_tool()
    for key, value in tool._FAKE_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("AWS_PROFILE", raising=False)

    from moto.server import ThreadedMotoServer

    port = _free_port()
    endpoint = f"http://127.0.0.1:{port}"
    server = ThreadedMotoServer(ip_address="127.0.0.1", port=port)
    server.start()
    try:
        tool.seed(endpoint)
        monkeypatch.setenv("AWS_ENDPOINT_URL", endpoint)
        out = tmp_path / "report.json"
        monkeypatch.setattr(
            sys, "argv", ["zombiescope", "scan", "--regions", ",".join(tool.REGIONS), "--out", str(out)]
        )
        from zombiescope import cli

        try:
            cli.main()
        except SystemExit as exc:
            assert not exc.code, exc.code
    finally:
        server.stop()

    report = json.loads(out.read_text(encoding="utf-8"))
    findings = report["findings"]
    assert len(findings) == 6
    assert round(sum(f["monthly_cost_usd"] for f in findings), 2) == 57.78
    assert sorted(report["meta"]["regions_scanned"]) == sorted(tool.REGIONS)
    assert sorted({f["detector_id"] for f in findings}) == ["ebs_unattached", "elastic_ip", "stopped_instance"]


def test_tool_binds_only_to_localhost_and_uses_fake_keys() -> None:
    text = (ROOT / "scanner/tools/demo_moto_server.py").read_text(encoding="utf-8")
    assert 'ip_address="127.0.0.1"' in text
    assert "0.0.0.0" not in text
    tool = _load_tool()
    assert tool._FAKE_ENV["AWS_ACCESS_KEY_ID"] == "testing"
    assert tool._FAKE_ENV["AWS_SECRET_ACCESS_KEY"] == "testing"
