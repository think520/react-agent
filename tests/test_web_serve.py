"""P5G.1: `bobodan web` port selection and platform data directories."""

import socket

import pytest

from cli.web_serve import find_free_port, resolve_home, resolve_log_dir


def _listen(port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", port))
    sock.listen(1)
    return sock


def test_find_free_port_uses_preferred_when_free():
    port = find_free_port("127.0.0.1", 8019)
    assert port == 8019


def test_find_free_port_skips_occupied():
    occupied = _listen(8023)
    try:
        port = find_free_port("127.0.0.1", 8023)
        assert port != 8023
        assert port in (8024, 8025)
    finally:
        occupied.close()


def test_resolve_home_uses_configured_env(monkeypatch):
    monkeypatch.setenv("BOBODAN_HOME", "C:/tmp/custom-home")
    assert resolve_home().replace("\\", "/") == "C:/tmp/custom-home"


def test_resolve_home_defaults_to_dot_directory(monkeypatch):
    """~/.bobodan dot-directory is the production default on every OS
    (2026-08-12 decision, Codex/OpenHanako style)."""
    monkeypatch.delenv("BOBODAN_HOME", raising=False)
    monkeypatch.setenv("USERPROFILE", "C:/users/test")
    monkeypatch.delenv("HOMEDRIVE", raising=False)
    monkeypatch.delenv("HOMEPATH", raising=False)
    monkeypatch.setattr("os.name", "nt")
    assert resolve_home().replace("\\", "/") == "C:/users/test/.bobodan"

    monkeypatch.setattr("os.name", "posix")
    assert resolve_home().replace("\\", "/") == "C:/users/test/.bobodan"


def test_resolve_log_dir_windows_localappdata(monkeypatch):
    monkeypatch.setattr("os.name", "nt")
    monkeypatch.setenv("LOCALAPPDATA", "C:/Users/test/AppData/Local")
    assert resolve_log_dir().replace("\\", "/") == "C:/Users/test/AppData/Local/Bobodan/logs"


def test_bind_listen_socket_port_zero_zero_toctou():
    from cli.web_serve import bind_listen_socket

    sock, port = bind_listen_socket("127.0.0.1", 0)
    try:
        assert port > 0
        assert sock.getsockname()[1] == port
    finally:
        sock.close()


def test_write_server_info_is_atomic_and_never_writes_secret_token(monkeypatch, tmp_path):
    import json
    from cli.web_serve import write_server_info

    secret = "super-secret-256bit-token-never-persist"
    monkeypatch.setenv("BOBODAN_API_TOKEN", secret)
    target = tmp_path / "server-info.json"
    payload = write_server_info(target, port=45123)

    raw = target.read_text(encoding="utf-8")
    assert secret not in raw
    parsed = json.loads(raw)
    assert parsed["port"] == 45123
    assert parsed["pid"] > 0
    assert parsed["token_required"] is True
    assert parsed["version"] == payload["version"]
    assert "started_at" in parsed


def test_stdin_watchdog_fires_on_eof():
    import os
    import threading
    from cli.web_serve import start_stdin_watchdog

    r_fd, w_fd = os.pipe()
    triggered = threading.Event()
    reader = os.fdopen(r_fd, "rb", buffering=0)
    try:
        thread = start_stdin_watchdog(
            on_eof=triggered.set,
            stream=reader,
            enabled=True,
        )
        assert thread is not None
        assert not triggered.is_set()
        os.close(w_fd)
        assert triggered.wait(timeout=3.0), "stdin watchdog did not trigger on EOF"
    finally:
        reader.close()


def test_uvicorn_log_config_uses_redacting_copy_truncate_handler(tmp_path):
    from cli.web_serve import _uvicorn_log_config

    cfg = _uvicorn_log_config(str(tmp_path / "web.log"))
    file_handler = cfg["handlers"]["file"]
    assert file_handler["class"] == "core.log_rotation.CopyTruncateRotatingFileHandler"
    assert file_handler["maxBytes"] == 10 * 1024 * 1024
    assert file_handler["backupCount"] == 5


def test_pre_upgrade_snapshot_triggers_only_on_version_change(monkeypatch, tmp_path):
    import sqlite3
    from pathlib import Path
    from cli.web_serve import maybe_create_pre_upgrade_snapshots
    from service.library_service import LibraryService

    home = tmp_path / "home"
    lib_dir = tmp_path / "lib"
    home.mkdir()
    monkeypatch.setenv("BOBODAN_HOME", str(home))

    LibraryService(home=str(home)).initialize(str(lib_dir), name="TestLib")
    db = lib_dir / ".bobodan" / "bobodan.db"
    con = sqlite3.connect(str(db))
    try:
        con.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
        con.commit()
    finally:
        con.close()

    # First launch records version without creating an upgrade snapshot
    assert maybe_create_pre_upgrade_snapshots("0.1.0", home_dir=str(home)) == []
    # Same version does nothing
    assert maybe_create_pre_upgrade_snapshots("0.1.0", home_dir=str(home)) == []
    # Version upgrade triggers snapshot creation
    created = maybe_create_pre_upgrade_snapshots("0.2.0", home_dir=str(home))
    assert len(created) >= 1
    assert any(Path(c).exists() for c in created)


def test_pre_upgrade_snapshot_delegates_to_backup_service_hook_when_present(monkeypatch, tmp_path):
    from cli.web_serve import maybe_create_pre_upgrade_snapshots
    from service.backup_service import BackupService
    from service.library_service import LibraryService

    home = tmp_path / "home"
    lib_dir = tmp_path / "lib"
    home.mkdir()
    monkeypatch.setenv("BOBODAN_HOME", str(home))
    LibraryService(home=str(home)).initialize(str(lib_dir), name="HookLib")

    called_with = []

    def fake_hook(self, workspace):
        called_with.append(workspace)
        return {"ok": True, "snapshot_path": str(tmp_path / "hook-snap.zip")}

    monkeypatch.setattr(BackupService, "create_pre_upgrade_snapshot", fake_hook, raising=False)

    assert maybe_create_pre_upgrade_snapshots("0.1.0", home_dir=str(home)) == []
    created = maybe_create_pre_upgrade_snapshots("0.2.0", home_dir=str(home))
    assert len(called_with) == 1
    assert created == [str(tmp_path / "hook-snap.zip")]


def test_pre_upgrade_snapshot_handles_backup_service_skipped_and_snapshot_dir(monkeypatch, tmp_path):
    from pathlib import Path
    from cli.web_serve import maybe_create_pre_upgrade_snapshots
    from service.backup_service import BackupService
    from service.library_service import LibraryService

    home = tmp_path / "home"
    lib_dir = tmp_path / "lib"
    home.mkdir()
    monkeypatch.setenv("BOBODAN_HOME", str(home))
    LibraryService(home=str(home)).initialize(str(lib_dir), name="RealHookLib")

    seen: list[str] = []
    real_hook = BackupService.create_pre_upgrade_snapshot

    def spy_hook(self, workspace, app_version="", **kwargs):
        seen.append(app_version)
        return real_hook(self, workspace, app_version=app_version, **kwargs)

    monkeypatch.setattr(BackupService, "create_pre_upgrade_snapshot", spy_hook)

    # First run records version; upgrade on empty lib returns skipped=True -> not appended.
    assert maybe_create_pre_upgrade_snapshots("0.1.0", home_dir=str(home)) == []
    assert maybe_create_pre_upgrade_snapshots("0.2.0", home_dir=str(home)) == []
    assert seen == ["0.2.0"]

    # Now create a real SQLite DB -> snapshot_dir returned and appended.
    import sqlite3
    db = lib_dir / ".bobodan" / "bobodan.db"
    con = sqlite3.connect(str(db))
    try:
        con.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
        con.commit()
    finally:
        con.close()

    created = maybe_create_pre_upgrade_snapshots("0.3.0", home_dir=str(home))
    assert len(created) == 1
    assert Path(created[0]).is_dir()
    assert seen == ["0.2.0", "0.3.0"]


def test_pre_upgrade_fallback_snapshots_live_bobodan_knowledge_db_not_stale_legacy(
    monkeypatch, tmp_path
):
    import sqlite3
    from pathlib import Path
    from cli.web_serve import maybe_create_pre_upgrade_snapshots
    from service.library_service import LibraryService

    home = tmp_path / "home"
    lib_dir = tmp_path / "PortableSnapLib"
    home.mkdir()
    monkeypatch.setenv("BOBODAN_HOME", str(home))
    LibraryService(home=str(home)).initialize(str(lib_dir), name="PortableSnapLib")

    live_db = lib_dir / ".bobodan" / "knowledge.db"
    con = sqlite3.connect(str(live_db))
    try:
        con.executescript("CREATE TABLE marker (tag TEXT); INSERT INTO marker VALUES ('LIVE');")
    finally:
        con.close()

    (lib_dir / ".knowledge").mkdir(parents=True, exist_ok=True)
    stale_db = lib_dir / ".knowledge" / "knowledge.db"
    con = sqlite3.connect(str(stale_db))
    try:
        con.executescript("CREATE TABLE marker (tag TEXT); INSERT INTO marker VALUES ('STALE');")
    finally:
        con.close()

    assert maybe_create_pre_upgrade_snapshots("0.1.0", home_dir=str(home)) == []
    created = maybe_create_pre_upgrade_snapshots("0.2.0", home_dir=str(home))
    assert len(created) == 1
    snapped_kb = Path(created[0]) / "knowledge.db"
    assert snapped_kb.is_file()
    con = sqlite3.connect(str(snapped_kb))
    try:
        assert con.execute("SELECT tag FROM marker").fetchone()[0] == "LIVE"
    finally:
        con.close()


def test_ensure_stdio_streams_handles_none_for_console_false(monkeypatch):
    import sys
    from core.paths import ensure_stdio_streams

    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    try:
        ensure_stdio_streams()
        assert sys.stdout is not None
        assert sys.stderr is not None
        print("silent-gui-print-ok")
    finally:
        for stream in (sys.stdout, sys.stderr):
            if stream is not None and not stream.closed:
                stream.close()



