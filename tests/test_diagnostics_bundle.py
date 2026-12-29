"""Tests for SQLite URI escaping in diagnose, redacted diagnostic ZIP bundle, CLI & router."""

from __future__ import annotations

import io
import json
import sqlite3
import zipfile
from pathlib import Path

import pytest

from cli import diagnose as diagnose_module
from service.diagnostics_service import DiagnosticsService, sqlite_readonly_uri


def _create_sample_library(lib_dir: Path) -> None:
    (lib_dir / ".bobodan" / "sessions").mkdir(parents=True, exist_ok=True)
    (lib_dir / "raw").mkdir(parents=True, exist_ok=True)
    (lib_dir / "raw" / "secret_notes.md").write_text(
        "# Confidential Lecture\nRAW_DOCUMENT_SENTINEL_NEVER_EXPORT\n",
        encoding="utf-8",
    )
    (lib_dir / ".bobodan" / "sessions" / "s1.json").write_text(
        json.dumps({"messages": [{"role": "user", "content": "CHAT_TRANSCRIPT_SENTINEL"}]}),
        encoding="utf-8",
    )

    kdb = lib_dir / ".bobodan" / "knowledge.db"
    con = sqlite3.connect(str(kdb))
    try:
        con.executescript(
            "CREATE TABLE documents (id TEXT PRIMARY KEY, title TEXT);"
            "CREATE TABLE chunks (id TEXT PRIMARY KEY, text TEXT);"
            "INSERT INTO documents VALUES ('d1', 'RAW_DOC_TITLE_SENTINEL');"
            "INSERT INTO chunks VALUES ('c1', 'RAW_CHUNK_BODY_SENTINEL');"
        )
    finally:
        con.close()

    gdb = lib_dir / ".bobodan" / "concept_graph.db"
    con = sqlite3.connect(str(gdb))
    try:
        con.executescript(
            "CREATE TABLE concepts (id TEXT PRIMARY KEY, name TEXT);"
            "CREATE TABLE relationships (id TEXT PRIMARY KEY);"
            "INSERT INTO concepts VALUES ('k1', 'Dijkstra');"
        )
    finally:
        con.close()


def test_sqlite_readonly_uri_escapes_special_characters():
    uri = sqlite_readonly_uri(Path("C:/Courses/C# 100% ?notes/knowledge.db"))
    assert "%23" in uri
    assert "%25" in uri
    assert "%3F" in uri
    assert uri.endswith("?mode=ro")


def test_diagnose_sqlite_counts_handles_hash_and_percent_in_path(tmp_path):
    special_dir = tmp_path / "C# 100% 课程"
    special_dir.mkdir(parents=True)
    db_path = special_dir / "knowledge.db"
    con = sqlite3.connect(str(db_path))
    try:
        con.executescript(
            "CREATE TABLE documents (id TEXT);"
            "CREATE TABLE chunks (id TEXT);"
            "INSERT INTO documents VALUES ('1'), ('2');"
            "INSERT INTO chunks VALUES ('a');"
        )
    finally:
        con.close()

    counts = diagnose_module._sqlite_counts(
        db_path,
        {"documents": "SELECT COUNT(*) FROM documents", "chunks": "SELECT COUNT(*) FROM chunks"},
    )
    assert counts == {"documents": 2, "chunks": 1}


def test_diagnostics_bundle_redacts_all_secrets_and_excludes_user_content(monkeypatch, tmp_path):
    from service.library_service import LibraryService

    home = tmp_path / "home"
    logs_dir = tmp_path / "logs"
    lib_dir = tmp_path / "C# 100% Library"
    home.mkdir()
    logs_dir.mkdir()

    monkeypatch.setenv("BOBODAN_HOME", str(home))
    monkeypatch.setenv("BOBODAN_LOG_DIR", str(logs_dir))
    monkeypatch.setenv("BOBODAN_API_TOKEN", "topsecret_runtime_bearer_token_256bit_xyz")

    LibraryService(home=str(home)).initialize(str(lib_dir), name="C# 100% 课程")
    _create_sample_library(lib_dir)

    (home / "provider.json").write_text(
        json.dumps(
            {
                "version": 1,
                "providers": {
                    "deepseek": {
                        "type": "deepseek",
                        "api_key": "sk-SUPERSECRETKEY1234567890",
                        "model": "deepseek-chat",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    (home / "server-info.json").write_text(
        json.dumps(
            {
                "port": 18123,
                "pid": 9999,
                "started_at": "2026-12-29T01:00:00Z",
                "version": "0.1.0",
                "token_required": True,
            }
        ),
        encoding="utf-8",
    )
    (logs_dir / "web.log").write_text(
        "2026-12-29 INFO startup ok\n"
        "2026-12-29 ERROR auth failed with sk-LOGLEAKEDKEY9876543210 and Bearer topsecret_runtime_bearer_token_256bit_xyz\n",
        encoding="utf-8",
    )

    service = DiagnosticsService(home_dir=home, logs_dir=logs_dir)
    zip_bytes, filename = service.build_bundle_bytes()
    assert filename.startswith("bobodan-diagnostics-")
    assert filename.endswith(".zip")

    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        names = set(zf.namelist())
        assert "REPORT.json" in names
        assert "SUMMARY.txt" in names
        assert "RECENT_ERRORS.txt" in names
        assert "logs/web.log" in names

        all_text = "\n".join(zf.read(n).decode("utf-8", errors="replace") for n in names)
        for forbidden in (
            "sk-SUPERSECRETKEY1234567890",
            "sk-LOGLEAKEDKEY9876543210",
            "topsecret_runtime_bearer_token_256bit_xyz",
            "RAW_DOCUMENT_SENTINEL_NEVER_EXPORT",
            "RAW_CHUNK_BODY_SENTINEL",
            "RAW_DOC_TITLE_SENTINEL",
            "CHAT_TRANSCRIPT_SENTINEL",
        ):
            assert forbidden not in all_text, f"Leaked forbidden string: {forbidden}"

        report = json.loads(zf.read("REPORT.json").decode("utf-8"))
        assert report["providers"]["deepseek"]["configured"] is True
        assert "api_key" not in report["providers"]["deepseek"]
        assert len(report["libraries"]) == 1
        lib_entry = report["libraries"][0]
        assert lib_entry["stores"]["knowledge.db"]["counts"]["documents"] == 1
        assert lib_entry["stores"]["knowledge.db"]["counts"]["chunks"] == 1
        assert lib_entry["stores"]["knowledge.db"]["integrity"] == "ok"


def test_diagnose_cli_bundle_writes_valid_zip(monkeypatch, tmp_path, capsys):
    home = tmp_path / "home"
    logs_dir = tmp_path / "logs"
    home.mkdir()
    logs_dir.mkdir()
    monkeypatch.setenv("BOBODAN_HOME", str(home))
    monkeypatch.setenv("BOBODAN_LOG_DIR", str(logs_dir))

    out_zip = tmp_path / "diag.zip"
    code = diagnose_module.run_diagnose(bundle_path=str(out_zip))
    assert code == 0
    assert out_zip.is_file()
    with zipfile.ZipFile(out_zip, "r") as zf:
        assert "REPORT.json" in zf.namelist()
    assert str(out_zip) in capsys.readouterr().out


def test_diagnostics_router_streams_zip(monkeypatch, tmp_path):
    fastapi = pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from web.backend.routers import diagnostics

    home = tmp_path / "home"
    logs_dir = tmp_path / "logs"
    home.mkdir()
    logs_dir.mkdir()
    monkeypatch.setenv("BOBODAN_HOME", str(home))
    monkeypatch.setenv("BOBODAN_LOG_DIR", str(logs_dir))

    mini_app = fastapi.FastAPI()
    mini_app.include_router(diagnostics.router)
    client = TestClient(mini_app)

    resp = client.get("/api/diagnostics/bundle")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/zip"
    assert "attachment;" in resp.headers.get("content-disposition", "")
    assert resp.headers.get("cache-control") == "no-store"

    with zipfile.ZipFile(io.BytesIO(resp.content), "r") as zf:
        assert "REPORT.json" in zf.namelist()
        report = json.loads(zf.read("REPORT.json").decode("utf-8"))
        assert report["schema_version"] == 1


def test_diagnostics_includes_usage_db_errors_and_respects_home_dir_and_keyless_models(
    monkeypatch, tmp_path
):
    from service.usage_service import UsageService

    # Point global BOBODAN_HOME elsewhere to prove DiagnosticsService(home_dir=...) honors home_dir
    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / "other-home"))
    home = tmp_path / "explicit-home"
    logs_dir = tmp_path / "logs"
    home.mkdir()
    logs_dir.mkdir()

    (home / "provider.json").write_text(
        json.dumps(
            {
                "version": 1,
                "providers": {
                    "ollama_empty": {
                        "type": "openai_compatible",
                        "keyless": True,
                        "models": [],
                        "model_default": "",
                    },
                    "ollama_ready": {
                        "type": "openai_compatible",
                        "keyless": True,
                        "models": [{"id": "qwen2.5:7b", "name": "Qwen"}],
                        "model_default": "qwen2.5:7b",
                    },
                },
            }
        ),
        encoding="utf-8",
    )

    usage = UsageService(home=str(home))
    try:
        usage.record(
            subsystem="chat",
            operation="stream",
            provider="deepseek",
            model="deepseek-chat",
            status="error",
            error_kind="rate_limit",
        )
    finally:
        usage.close()

    zip_bytes, _ = DiagnosticsService(home_dir=home, logs_dir=logs_dir).build_bundle_bytes()
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        report = json.loads(zf.read("REPORT.json").decode("utf-8"))
        recent_errors = zf.read("RECENT_ERRORS.txt").decode("utf-8")

    assert report["providers"]["ollama_empty"]["configured"] is False
    assert report["providers"]["ollama_ready"]["configured"] is True
    assert report["recent_error_count"] >= 1
    assert "rate_limit" in recent_errors
    assert "subsystem=chat" in recent_errors


def test_portable_library_prefers_bobodan_knowledge_db_over_stale_legacy_dir(
    monkeypatch, tmp_path, capsys
):
    from service.library_service import LibraryService

    home = tmp_path / "home"
    logs_dir = tmp_path / "logs"
    lib_dir = tmp_path / "PortableLib"
    home.mkdir()
    logs_dir.mkdir()
    monkeypatch.setenv("BOBODAN_HOME", str(home))
    monkeypatch.setenv("BOBODAN_LOG_DIR", str(logs_dir))

    LibraryService(home=str(home)).initialize(str(lib_dir), name="PortableLib")

    # Authoritative live DB under .bobodan/ has 1 document
    live_db = lib_dir / ".bobodan" / "knowledge.db"
    con = sqlite3.connect(str(live_db))
    try:
        con.executescript(
            "CREATE TABLE documents (id TEXT PRIMARY KEY);"
            "CREATE TABLE chunks (id TEXT PRIMARY KEY);"
            "INSERT INTO documents VALUES ('live-1');"
            "INSERT INTO chunks VALUES ('live-c1');"
        )
    finally:
        con.close()

    # Stale legacy DB under .knowledge/ has 3 documents (must NOT shadow .bobodan/)
    (lib_dir / ".knowledge").mkdir(parents=True, exist_ok=True)
    stale_db = lib_dir / ".knowledge" / "knowledge.db"
    con = sqlite3.connect(str(stale_db))
    try:
        con.executescript(
            "CREATE TABLE documents (id TEXT PRIMARY KEY);"
            "CREATE TABLE chunks (id TEXT PRIMARY KEY);"
            "INSERT INTO documents VALUES ('old-1'), ('old-2'), ('old-3');"
        )
    finally:
        con.close()

    report = DiagnosticsService(home_dir=home, logs_dir=logs_dir).collect_report()
    assert report["libraries"][0]["stores"]["knowledge.db"]["counts"]["documents"] == 1

    assert diagnose_module.run_diagnose() == 0
    out = capsys.readouterr().out
    assert "'documents': 1" in out


def test_diagnostics_bundle_mounted_on_real_create_app(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from web.backend.app import create_app

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("BOBODAN_HOME", str(home))
    monkeypatch.setenv("BOBODAN_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.delenv("BOBODAN_API_TOKEN", raising=False)

    client = TestClient(create_app())
    resp = client.get("/api/diagnostics/bundle")
    assert resp.status_code == 200
    assert resp.headers.get("content-type", "").startswith("application/zip")
    with zipfile.ZipFile(io.BytesIO(resp.content), "r") as zf:
        assert "REPORT.json" in zf.namelist()

