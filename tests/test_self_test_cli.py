"""Tests for `python agent.py --self-test` headless sandbox packaging gate."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from cli.self_test import run_self_test

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_run_self_test_passes_and_is_isolated(monkeypatch, tmp_path):
    sentinel_home = tmp_path / "real-home"
    sentinel_home.mkdir()
    monkeypatch.setenv("BOBODAN_HOME", str(sentinel_home))
    monkeypatch.setenv("BOBODAN_WORKSPACE", str(tmp_path / "real-workspace"))

    ok, payload = run_self_test()
    assert ok is True
    assert payload["ok"] is True

    checks = payload["checks"]
    assert checks["frozen_paths"]["ok"] is True
    assert checks["parsers"]["ok"] is True
    assert set(checks["parsers"]["formats"].keys()) == {"md", "pdf", "docx", "pptx"}
    for fmt, status in checks["parsers"]["formats"].items():
        assert status == "complete", f"parser {fmt} failed: {status}"
    assert checks["sqlite_wal_fts5"]["ok"] is True
    assert checks["sqlite_wal_fts5"]["cleanup_ok"] is True
    assert checks["app_health"]["ok"] is True
    assert checks["app_health"]["body"] == {"ok": True}
    assert checks["redaction"]["ok"] is True

    # Isolation: user's real BOBODAN_HOME must remain completely untouched
    assert list(sentinel_home.iterdir()) == []


def test_agent_cli_self_test_subprocess_outputs_deterministic_json(tmp_path):
    env = os.environ.copy()
    env["BOBODAN_HOME"] = str(tmp_path / "isolated-home")
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "agent.py"), "--self-test"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout}"
    data = json.loads(proc.stdout)
    assert data["ok"] is True
    assert data["checks"]["parsers"]["ok"] is True
    assert data["checks"]["sqlite_wal_fts5"]["ok"] is True
    assert data["checks"]["app_health"]["ok"] is True
    assert data["checks"]["redaction"]["ok"] is True
    assert not (tmp_path / "isolated-home").exists()


def test_run_self_test_reports_failure_when_a_check_fails(monkeypatch):
    import cli.self_test as self_test_mod

    monkeypatch.setattr(
        self_test_mod,
        "_check_redaction",
        lambda _sandbox: {"ok": False, "error": "injected failure"},
    )
    ok, payload = run_self_test()
    assert ok is False
    assert payload["ok"] is False
    assert payload["checks"]["redaction"]["ok"] is False


def test_packaging_artifacts_enforce_nsis_five_iron_laws_and_spec_syntax():
    import ast
    import yaml

    spec_text = (REPO_ROOT / "build" / "bobodan.spec").read_text(encoding="utf-8")
    ast.parse(spec_text, filename="build/bobodan.spec")
    assert "exclude_binaries=True" in spec_text
    assert "console=False" in spec_text
    assert "bobodan.ico" in spec_text
    for required in ("config.yaml", "skills", "web/frontend/dist", "socksio", "mcp", "kami-reading", "thesis"):
        assert required in spec_text, f"bobodan.spec missing {required}"

    nsh_text = (REPO_ROOT / "build" / "installer.nsh").read_text(encoding="utf-8")
    active_nsh = "\n".join(
        line for line in nsh_text.splitlines() if not line.lstrip().startswith(";")
    )
    assert "CRCCheck off" in active_nsh
    assert "*S-1-15-2-2:(OI)(CI)(RX)" in active_nsh
    assert "RequestExecutionLevel user" in active_nsh
    assert "Win32_Process" in active_nsh
    assert "ExecutablePath" in active_nsh
    assert "GetFullPath('$INSTDIR')" in active_nsh
    assert '\\"$INSTDIR\\"' not in active_nsh
    assert 'StrCmp "$INSTDIR" ""' in active_nsh
    assert 'IfFileExists "$INSTDIR\\*.*"' in active_nsh
    assert "taskkill" not in active_nsh.lower()
    assert 'RMDir /r "$INSTDIR"' in active_nsh

    builder_cfg = yaml.safe_load((REPO_ROOT / "build" / "electron-builder.yml").read_text(encoding="utf-8"))
    desktop_dir = REPO_ROOT / "desktop"
    assert builder_cfg["appId"] == "com.bobodan.app"
    assert builder_cfg["nsis"]["perMachine"] is False
    assert builder_cfg["nsis"]["allowElevation"] is False
    assert builder_cfg["nsis"]["deleteAppDataOnUninstall"] is False
    assert (desktop_dir / builder_cfg["directories"]["app"]).resolve() == desktop_dir.resolve()
    assert (desktop_dir / builder_cfg["directories"]["output"]).resolve() == (REPO_ROOT / "dist-desktop").resolve()
    assert (desktop_dir / builder_cfg["directories"]["buildResources"]).resolve() == (REPO_ROOT / "build").resolve()
    assert (desktop_dir / builder_cfg["extraResources"][0]["from"]).resolve() == (REPO_ROOT / "dist" / "bobodan-server").resolve()
    assert (desktop_dir / builder_cfg["win"]["icon"]).resolve().is_file()
    assert (desktop_dir / builder_cfg["nsis"]["installerIcon"]).resolve().is_file()
    assert (desktop_dir / builder_cfg["nsis"]["uninstallerIcon"]).resolve().is_file()
    assert (desktop_dir / builder_cfg["nsis"]["include"]).resolve() == (REPO_ROOT / "build" / "installer.nsh").resolve()

