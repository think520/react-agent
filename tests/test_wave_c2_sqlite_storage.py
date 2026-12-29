"""Wave C2 Track A regression tests: SQLite pool, concurrency locks, storage hygiene & backup."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import sqlite3
import threading
import time
import zipfile
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from core.atomic_io import workspace_write_lock
from core.db import (
    close_all_connections,
    create_connection,
    integrity_check_sqlite,
)
from core.persistence_registry import ASSET_DIRECTORIES
from core.session import Session


# ── 1. Core DB: cross-thread close, URI escaping, auto_vacuum, BEGIN IMMEDIATE ──


def test_cross_thread_close_never_leaks_windows_file_handle(tmp_path):
    """Opening pooled SQLite stores on thread A and closing from thread B must not swallow ProgrammingError or cause WinError 32."""
    from service.concept_service import ConceptService
    from service.memory_service import MemoryService
    from service.usage_service import UsageService
    from rag.sqlite_store import KBSQLiteStore

    ws = tmp_path / "cross-thread-lib"
    home = tmp_path / "home"
    ws.mkdir()
    home.mkdir()
    errors: list[BaseException] = []

    def worker_open_and_write() -> None:
        try:
            kb = KBSQLiteStore(str(ws))
            kb.init_db()
            kb.upsert_document("d1", "raw/a.md", "h1", title="A")

            mem = MemoryService(str(ws), home=str(home))
            mem.create_knowledge(scope="library", kind="course_insight", title="T", content="C")

            cs = ConceptService(str(ws))
            cs.upsert_concept(name="Dijkstra", level="core", definition="Shortest path")

            usage = UsageService(home=str(home))
            usage.record(subsystem="chat", operation="test", provider="p", model="m")
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    t1 = threading.Thread(target=worker_open_and_write)
    t1.start()
    t1.join(timeout=10)
    assert not errors, errors

    # Close all connections from a *different* worker thread.
    close_errors: list[BaseException] = []

    def worker_close() -> None:
        try:
            close_all_connections(str(ws))
            close_all_connections(str(home))
        except BaseException as exc:  # noqa: BLE001
            close_errors.append(exc)

    t2 = threading.Thread(target=worker_close)
    t2.start()
    t2.join(timeout=10)
    assert not close_errors, close_errors

    # On Windows, any leaked SQLite handle raises PermissionError (WinError 32) here.
    shutil.rmtree(ws)
    shutil.rmtree(home)
    assert not ws.exists()
    assert not home.exists()


def test_sqlite_uri_path_and_readonly_connection_handle_csharp_and_special_chars(tmp_path):
    """Paths containing `#`, `%`, spaces and CJK (e.g. `C# 100% 课程`) must open cleanly via URI."""
    from core.db import open_readonly_connection, sqlite_uri_path

    # Check pure URI escaping including '?' (valid on POSIX even if illegal on Windows NTFS)
    escaped_posix = sqlite_uri_path("/tmp/C# 100% 课程/a?b=1/knowledge.db", mode="ro")
    assert "%23" in escaped_posix
    assert "%25" in escaped_posix
    assert "%3F" in escaped_posix
    assert escaped_posix.endswith("?mode=ro")

    # End-to-end real SQLite DB in a directory with `#`, `%`, spaces, and CJK
    weird_dir = tmp_path / "C# 100% 课程"
    weird_dir.mkdir(parents=True)
    db_file = weird_dir / "knowledge.db"
    conn = create_connection(str(db_file))
    try:
        conn.execute("CREATE TABLE items (v TEXT)")
        conn.execute("INSERT INTO items VALUES ('ok')")
        conn.commit()
    finally:
        conn.close()

    with open_readonly_connection(str(db_file)) as ro:
        assert ro.execute("SELECT v FROM items").fetchone()[0] == "ok"
        with pytest.raises(sqlite3.OperationalError):
            ro.execute("INSERT INTO items VALUES ('blocked')")


def test_new_db_enables_incremental_auto_vacuum_before_wal_and_write_tx_helper(tmp_path):
    """New DBs must configure auto_vacuum=INCREMENTAL before WAL; write_transaction must use BEGIN IMMEDIATE."""
    from core.db import open_write_transaction

    db_path = str(tmp_path / "fresh.db")
    conn = create_connection(db_path, wal=True)
    try:
        conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
        conn.commit()
        auto_vacuum = conn.execute("PRAGMA auto_vacuum").fetchone()[0]
        journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    finally:
        conn.close()

    assert auto_vacuum == 2  # 2 == INCREMENTAL
    assert str(journal_mode).lower() == "wal"

    with open_write_transaction(db_path, busy_timeout_ms=0) as writer:
        writer.execute("INSERT INTO t VALUES (1)")
        # Another writer with 0ms timeout must fail immediately because BEGIN IMMEDIATE took the write lock.
        with pytest.raises(sqlite3.OperationalError):
            with open_write_transaction(db_path, busy_timeout_ms=0):
                pass


def test_sync_status_and_recall_eval_work_on_csharp_directory_path(tmp_path):
    """library_files.sync_status() and rag.recall_eval.cases_from_workspace() must handle `C#` paths."""
    from rag.recall_eval import cases_from_workspace
    from rag.sqlite_store import KBSQLiteStore
    from service.kb_service import KBService

    ws = tmp_path / "C# 100% 课程"
    ws.mkdir(parents=True)
    note = ws / "intro.md"
    note.write_text("# C# 入门\n\n委托与事件基础。\n", encoding="utf-8")

    kb = KBSQLiteStore(str(ws))
    kb.init_db()
    kb.upsert_document("d1", "course/intro.md", hashlib.sha256(note.read_bytes()).hexdigest(), path=str(note), title="C# 入门")
    kb.insert_chunks([
        {
            "id": "c1",
            "document_id": "d1",
            "source": "course/intro.md",
            "chunk_index": 0,
            "text": "委托与事件基础。",
        }
    ])
    kb.upsert_directory_entry("d1", title="C# 入门", summary="委托", keywords=["委托"], source="course/intro.md", path=str(note), chunk_count=1)
    kb.close()

    status = KBService(str(ws)).sync_status()
    assert status["ok"] is True
    assert status["dirty"] is False

    cases = cases_from_workspace(str(ws), limit=5)
    assert len(cases) == 1
    assert "C# 入门" in cases[0].query


# ── 2. Atomic IO & Persistence Registry ──


def test_workspace_write_lock_is_reentrant_on_same_thread_and_exclusive_across_threads(tmp_path):
    """Nested workspace_write_lock on same thread must not self-deadlock; concurrent threads must serialize."""
    ws = str(tmp_path / "ws")
    os.makedirs(ws, exist_ok=True)

    # Re-entrant on same thread
    with workspace_write_lock(ws, timeout=2.0):
        with workspace_write_lock(ws, timeout=2.0):
            inside = True
    assert inside is True

    # Exclusive across threads
    timeline: list[tuple[str, float]] = []
    entered = threading.Event()

    def holder() -> None:
        with workspace_write_lock(ws, timeout=5.0):
            timeline.append(("t1_enter", time.monotonic()))
            entered.set()
            time.sleep(0.15)
            timeline.append(("t1_exit", time.monotonic()))

    def waiter() -> None:
        entered.wait(timeout=2.0)
        with workspace_write_lock(ws, timeout=5.0):
            timeline.append(("t2_enter", time.monotonic()))

    t1 = threading.Thread(target=holder)
    t2 = threading.Thread(target=waiter)
    t1.start()
    t2.start()
    t1.join(timeout=5)
    t2.join(timeout=5)

    events = {name: ts for name, ts in timeline}
    assert events["t2_enter"] >= events["t1_exit"] - 0.005


def test_attachments_asset_directory_registered():
    assert "attachments" in ASSET_DIRECTORIES
    entry = ASSET_DIRECTORIES["attachments"]
    assert entry["scope"] == "library"
    assert entry["rebuildable"] is False


# ── 3. Session projection cache & per-session write mutex ──


def test_session_summary_cache_uses_size_mtime_ns_and_invalidates_on_change(tmp_path, monkeypatch):
    from core.session import clear_session_summary_cache, session_write_lock

    clear_session_summary_cache()
    save_dir = tmp_path / "sessions"
    save_dir.mkdir()

    s1 = Session.new(str(tmp_path))
    s1.name = "会话一"
    s1.add_message("user", "你好")
    p1 = save_dir / f"{s1.session_id}.json"
    s1.save_to_file(str(p1))

    s2 = Session.new(str(tmp_path))
    s2.name = "会话二"
    s2.add_message("user", "世界")
    p2 = save_dir / f"{s2.session_id}.json"
    s2.save_to_file(str(p2))

    real_load = json.load
    load_calls = 0

    def spy_load(*args, **kwargs):
        nonlocal load_calls
        load_calls += 1
        return real_load(*args, **kwargs)

    monkeypatch.setattr(json, "load", spy_load)

    first = Session.list_session_summaries(str(save_dir))
    assert len(first) == 2
    assert load_calls == 2

    # Second call with untouched files must hit cache: ZERO json.load calls!
    second = Session.list_session_summaries(str(save_dir))
    assert len(second) == 2
    assert load_calls == 2

    # Mutate s1 -> only s1 is reparsed
    s1.name = "会话一（已改名）"
    s1.save_to_file(str(p1))
    third = Session.list_session_summaries(str(save_dir))
    assert load_calls == 3
    by_id = {item["session_id"]: item for item in third}
    assert by_id[s1.session_id]["name"] == "会话一（已改名）"

    # Delete s2 -> disappears immediately
    p2.unlink()
    fourth = Session.list_session_summaries(str(save_dir))
    assert [item["session_id"] for item in fourth] == [s1.session_id]

    # Verify per-session write mutex is re-entrant RLock keyed by path
    lock_a = session_write_lock(str(p1))
    lock_b = session_write_lock(str(p1))
    assert lock_a is lock_b
    with lock_a:
        with lock_b:
            pass


# ── 4. KBSQLiteStore atomic transaction & rag/retriever refcount + UAR ──


def test_kb_sqlite_store_transaction_rolls_back_atomically(tmp_path):
    from rag.sqlite_store import KBSQLiteStore

    store = KBSQLiteStore(str(tmp_path))
    store.init_db()
    store.upsert_document("d1", "raw/a.md", "h1", title="Original")
    store.insert_chunks([
        {"id": "c1", "document_id": "d1", "source": "raw/a.md", "chunk_index": 0, "text": "keep me"}
    ])

    with pytest.raises(RuntimeError, match="mid-tx crash"):
        with store.transaction():
            store.upsert_document("d1", "raw/a.md", "h2", title="Updated")
            store.delete_chunks_by_document("d1")
            raise RuntimeError("mid-tx crash")

    assert store.get_document("d1")["title"] == "Original"
    chunks = store.get_chunks_by_document("d1")
    assert len(chunks) == 1 and chunks[0]["text"] == "keep me"
    store.close()


def test_retriever_lru_eviction_does_not_evict_pinned_pipeline(tmp_path, monkeypatch):
    """Bug (a): LRU eviction must skip pipelines with refcount > 0."""
    from rag import retriever

    closed: list[str] = []

    class FakeSQLite:
        def __init__(self, workspace, **kwargs):
            self.workspace = workspace

        def init_db(self):
            pass

        def close(self):
            closed.append(self.workspace)

    class FakeQdrant:
        def close(self):
            pass

    class FakeEmbedding:
        def __init__(self, _cfg):
            self.provider = None

        def get_model_info(self):
            return {"name": "none", "model": "", "dim": None}

    monkeypatch.setattr("rag.sqlite_store.KBSQLiteStore", FakeSQLite)
    monkeypatch.setattr("rag.qdrant_store.shared_qdrant_store", lambda *_a: FakeQdrant())
    monkeypatch.setattr("rag.qdrant_store.release_shared_qdrant_store", lambda *_a: None)
    monkeypatch.setattr("rag.embedding_service.EmbeddingService", FakeEmbedding)
    monkeypatch.setattr("rag.hybrid.HybridRetriever", lambda *_a: object())
    monkeypatch.setattr("rag.directory.DirectoryRetriever", lambda *_a: object())
    monkeypatch.setattr("rag.grep_retriever.GrepRetriever", lambda *_a: object())
    monkeypatch.setattr("rag.orchestrator.RetrievalOrchestrator", lambda *_a: object())
    monkeypatch.setattr(retriever, "_PIPELINE_CACHE_LIMIT", 2)

    retriever.clear_retrieval_cache()
    ws0 = str(tmp_path / "ws0")
    ws1 = str(tmp_path / "ws1")
    ws2 = str(tmp_path / "ws2")
    ws3 = str(tmp_path / "ws3")

    pinned = retriever._acquire_retrieval_pipeline(ws0, {})
    try:
        retriever._retrieval_pipeline(ws1, {})
        retriever._retrieval_pipeline(ws2, {})
        retriever._retrieval_pipeline(ws3, {})
        # ws0 is pinned (refcount=1) so it MUST NOT have been closed!
        assert ws0 not in closed
        assert pinned._closed is False
        # Unpinned ws1 should have been evicted instead.
        assert ws1 in closed
    finally:
        retriever._release_retrieval_pipeline(pinned)
        retriever.clear_retrieval_cache()


def test_retriever_no_use_after_release_when_cache_cleared_mid_search(tmp_path, monkeypatch):
    """Bug (b): semantic_reason stats must be collected BEFORE _release_retrieval_pipeline closes sqlite."""
    from rag import retriever
    from rag.schema import RetrievalResult

    class FakeSQLite:
        def __init__(self, workspace, **kwargs):
            self.closed = False

        def init_db(self):
            pass

        def close(self):
            self.closed = True

        def log_retrieval(self, *_a):
            pass

        def get_stats(self):
            if self.closed:
                raise AssertionError("Use-After-Release: get_stats called after sqlite.close()!")
            return {"vector_indexed": 3}

    class FakeHybrid:
        vector_error_detail = ""

    class FakeOrchestrator:
        def __init__(self, workspace):
            self.hybrid = FakeHybrid()
            self._workspace = workspace

        def search(self, **_kwargs):
            # Simulate /kb reset clearing cache while search is in flight!
            retriever.clear_retrieval_cache(self._workspace)
            return RetrievalResult(
                hits=[],
                mode="hybrid",
                debug={"vector_available": False},
            )

    class FakeEmbedding:
        def __init__(self, _cfg):
            self.provider = None

        def get_model_info(self):
            return {"name": "none", "model": "", "dim": None}

    monkeypatch.setattr("rag.sqlite_store.KBSQLiteStore", FakeSQLite)
    monkeypatch.setattr("rag.qdrant_store.shared_qdrant_store", lambda *_a: object())
    monkeypatch.setattr("rag.qdrant_store.release_shared_qdrant_store", lambda *_a: None)
    monkeypatch.setattr("rag.embedding_service.EmbeddingService", FakeEmbedding)
    monkeypatch.setattr("rag.hybrid.HybridRetriever", lambda *_a: FakeHybrid())
    monkeypatch.setattr("rag.directory.DirectoryRetriever", lambda *_a: object())
    monkeypatch.setattr("rag.grep_retriever.GrepRetriever", lambda *_a: object())
    monkeypatch.setattr(
        "rag.orchestrator.RetrievalOrchestrator",
        lambda _h, _d, _g, _c: FakeOrchestrator(str(tmp_path)),
    )

    retriever.clear_retrieval_cache()
    _results, status = retriever._search_v2_with_status(str(tmp_path), "query", None, 5, {}, "auto")
    assert status["semantic_available"] is False
    assert status["semantic_reason"] is not None
    retriever.clear_retrieval_cache()


# ── 5. Stale static config caches ──


def test_tools_and_specialists_reload_live_config_without_restart(monkeypatch):
    import importlib

    from providers.factory import ProviderFactory
    from tools.base import TOOL_REGISTRY
    from web.backend import specialists

    rag_search_mod = importlib.import_module("tools.rag_search")
    obsidian_tool_mod = importlib.import_module("tools.obsidian_tool")

    state = {"version": 1}

    def fake_load_config(_path="config.yaml"):
        return {"rag": {"version": state["version"]}, "llm": {"default_provider": f"p{state['version']}"}}

    monkeypatch.setattr(ProviderFactory, "load_config", staticmethod(fake_load_config))

    assert rag_search_mod._load_config()["rag"]["version"] == 1
    assert obsidian_tool_mod._load_config()["rag"]["version"] == 1

    state["version"] = 2
    assert rag_search_mod._load_config()["rag"]["version"] == 2
    assert obsidian_tool_mod._load_config()["rag"]["version"] == 2

    # Specialists must read live config from web.backend.deps.get_config(), not the initial startup dict.
    captured_configs: list[dict] = []
    monkeypatch.setattr(
        "tools.agents.run_specialist",
        lambda _reg, _name, _task, _sess, app_cfg, cancel_token=None: (
            captured_configs.append(app_cfg) or MagicMock(ok=True, content="ok")
        ),
    )
    monkeypatch.setattr("web.backend.deps.get_config", lambda: fake_load_config())

    for name in specialists.DELEGATE_TOOL_NAMES:
        TOOL_REGISTRY.pop(name, None)
    monkeypatch.setattr(specialists, "_registered", False)
    try:
        specialists.ensure_specialist_tools({"llm": {"default_provider": "stale-initial"}})
        state["version"] = 3
        TOOL_REGISTRY["delegate_triage"](query="test")
        assert captured_configs[-1]["llm"]["default_provider"] == "p3"
    finally:
        for name in specialists.DELEGATE_TOOL_NAMES:
            TOOL_REGISTRY.pop(name, None)
        monkeypatch.setattr(specialists, "_registered", False)


# ── 6. LibraryService, KBService, LibraryFiles ──


def test_library_service_onedrive_known_folder_and_fallback(monkeypatch, tmp_path):
    from service import library_service
    from service.library_service import LibraryService

    # When SHGetKnownFolderPath reports a OneDrive Documents folder, default_library_path uses it.
    onedrive_docs = str(tmp_path / "OneDrive" / "Documents")
    monkeypatch.setattr("os.name", "nt")
    monkeypatch.setattr(library_service, "_windows_documents_dir", lambda: onedrive_docs)

    path = LibraryService().default_library_path()
    assert path == os.path.join(onedrive_docs, "Bobodan 资料库")

    # When _windows_documents_dir returns None (API error), fall back cleanly to USERPROFILE/Documents.
    monkeypatch.setattr(library_service, "_windows_documents_dir", lambda: None)
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "fallback_user"))
    fallback = LibraryService().default_library_path()
    assert fallback == os.path.join(str(tmp_path / "fallback_user"), "Documents", "Bobodan 资料库")

    # Direct verification of ctypes SHGetKnownFolderPath on Windows returns a real path (or None cleanly).
    if os.name == "nt":
        resolved = library_service._windows_known_folder_path(library_service._FOLDERID_DOCUMENTS)
        assert resolved is None or os.path.isabs(resolved)


def test_kb_service_import_files_short_circuits_by_size_before_sha256(tmp_path, monkeypatch):
    from service.kb_service import KBService
    from service.library_service import LibraryService

    root = tmp_path / "lib"
    LibraryService(str(tmp_path / "home")).initialize(str(root), name="SizeShortCircuit")
    inbox = root / "raw" / "inbox"
    different_size = inbox / "huge_existing.md"
    different_size.write_bytes(b"x" * 1024)

    opened_paths: list[str] = []
    real_open = open

    def spy_open(file, *args, **kwargs):
        try:
            p = os.fspath(file)
            if os.path.abspath(p) == os.path.abspath(str(different_size)):
                opened_paths.append(p)
        except TypeError:
            pass
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr("builtins.open", spy_open)
    monkeypatch.setattr(
        KBService,
        "_sync_registered_sources",
        lambda self, **kwargs: MagicMock(to_dict=lambda: {"extraction_counts": {}, "error_files": 0}, errors=[]),
    )

    svc = KBService(str(root))
    res = svc.import_files([("small.md", b"hello world")], duplicate_strategy="keep_existing")
    assert res["ok"] is True
    # Existing inbox file had size 1024 != 11, so it MUST NOT have been opened to compute SHA-256!
    assert opened_paths == []


def test_kb_service_run_document_ocr_is_single_atomic_transaction(tmp_path, monkeypatch):
    from rag.ocr_deepseek import DeepSeekOCRResult, OCRPage
    from rag.sqlite_store import KBSQLiteStore
    from service.kb_service import KBService

    ws = tmp_path / "ws"
    ws.mkdir()
    pdf = ws / "slides.pdf"
    pdf.write_bytes(b"%PDF-1.4 dummy")

    store = KBSQLiteStore(str(ws))
    store.init_db()
    store.upsert_document("doc-pdf", "course/slides.pdf", "h1", path=str(pdf), kind="pdf", title="Slides")
    store.insert_chunks([
        {"id": "old-chunk", "document_id": "doc-pdf", "source": "course/slides.pdf", "chunk_index": 0, "text": "original text"}
    ])
    store.close()

    monkeypatch.setattr(
        "rag.ocr_deepseek.recognize_file_with_deepseek_ocr",
        lambda *a, **k: DeepSeekOCRResult(
            ocr_id="ocr-1",
            purpose="rich_layout_recognition",
            page_count=1,
            pages=[OCRPage(index=0, text="Recognized OCR content for page 1.")],
            warnings=[],
            usage={},
        ),
    )

    def explode_insert(self, chunks):
        raise sqlite3.OperationalError("injected crash during insert_chunks")

    monkeypatch.setattr(KBSQLiteStore, "insert_chunks", explode_insert)

    with pytest.raises(sqlite3.OperationalError, match="injected crash"):
        KBService(str(ws)).run_document_ocr("doc-pdf", confirmed=True, config={})

    # Because upsert_document + delete_chunks_by_document + insert_chunks ran in ONE transaction,
    # the old chunk MUST still exist after rollback!
    verify = KBSQLiteStore(str(ws))
    verify.init_db()
    try:
        chunks = verify.get_chunks_by_document("doc-pdf")
        assert len(chunks) == 1
        assert chunks[0]["id"] == "old-chunk"
        assert chunks[0]["text"] == "original text"
    finally:
        verify.close()


def test_move_document_rolls_back_file_and_db_on_db_error(tmp_path, monkeypatch):
    from rag.sqlite_store import KBSQLiteStore
    from service.kb_service import KBService
    from service.library_service import LibraryService

    root = tmp_path / "lib"
    LibraryService(str(tmp_path / "home")).initialize(str(root), name="AtomicMove")
    src = root / "chapter1.md"
    src.write_text("# 第一章\n\n足够长的正文内容。", encoding="utf-8")

    store = KBSQLiteStore(str(root))
    store.init_db()
    store.upsert_document("doc-1", "course/chapter1.md", "h1", path=str(src), kind="markdown", title="第一章")
    store.insert_chunks([
        {"id": "c-orig", "document_id": "doc-1", "source": "course/chapter1.md", "chunk_index": 0, "text": "足够长的正文内容。"}
    ])
    store.close()

    def explode_update_location(self, *args, **kwargs):
        raise sqlite3.OperationalError("injected db error after remap_chunk_ids")

    monkeypatch.setattr(KBSQLiteStore, "update_document_location", explode_update_location)

    with pytest.raises(sqlite3.OperationalError, match="injected db error"):
        KBService(str(root)).move_document("doc-1", "chapter2.md", sync=False)

    # Both filesystem move AND chunk remap must have rolled back!
    assert src.is_file()
    assert not (root / "chapter2.md").exists()
    check = KBSQLiteStore(str(root))
    check.init_db()
    try:
        assert check.get_document("doc-1")["source"] == "course/chapter1.md"
        assert [c["id"] for c in check.get_chunks_by_document("doc-1")] == ["c-orig"]
    finally:
        check.close()


# ── 7. Backup: organize + attachments, conflict guard, pre-upgrade snapshot ──


def test_backup_includes_organize_and_attachments_and_guards_same_machine_conflict(tmp_path):
    from service.backup_service import BackupService, create_pre_upgrade_snapshot
    from service.chat_attachment_service import store_chat_attachment_bytes
    from service.library_service import LibraryService

    home = tmp_path / "home"
    libs = tmp_path / "libs"
    libs.mkdir()
    lib_svc = LibraryService(home=str(home))
    lib = lib_svc.create("Courses", str(libs))
    root = Path(lib_svc.resolve(lib["library_id"])["path"])

    # Seed .bobodan/organize/organize_index.json and .bobodan/attachments/<sha>.png
    org_dir = root / ".bobodan" / "organize"
    org_dir.mkdir(parents=True, exist_ok=True)
    (org_dir / "organize_index.json").write_text(json.dumps([{"batch_id": "b1", "moves": []}]), encoding="utf-8")

    att_ref = store_chat_attachment_bytes(str(root), b"\x89PNG\r\n\x1a\nfake-png", "shot.png", "image/png")
    att_id = att_ref["attachment_id"]

    # Create backup
    archive = tmp_path / "backup.zip"
    b_svc = BackupService(home=str(home))
    created = b_svc.create_backup(str(root), str(archive), include_global=False)
    assert created["ok"] is True, created

    with zipfile.ZipFile(archive, "r") as zf:
        names = zf.namelist()
        assert "library/.bobodan/organize/organize_index.json" in names
        assert any(name.startswith(f"library/.bobodan/attachments/{att_id}") for name in names)

    # Same-machine restore WITHOUT new_library_id=True MUST fail with conflict and preserve original pointer!
    conflict_target = tmp_path / "restored-conflict"
    conflict = b_svc.restore_backup(str(archive), str(conflict_target), new_library_id=False)
    assert conflict["ok"] is False
    assert conflict["code"] == "restore_library_id_conflict"
    assert not conflict_target.exists()
    assert Path(lib_svc.resolve(lib["library_id"])["path"]).resolve() == root.resolve()

    # Same-machine restore WITH new_library_id=True MUST succeed and restore organize + attachments!
    ok_target = tmp_path / "restored-copy"
    restored = b_svc.restore_backup(str(archive), str(ok_target), new_library_id=True)
    assert restored["ok"] is True, restored
    assert (ok_target / ".bobodan" / "organize" / "organize_index.json").is_file()
    assert any((ok_target / ".bobodan" / "attachments").glob(f"{att_id}*"))
    # Both original and restored libraries exist in registry
    assert len(lib_svc.list_libraries()["libraries"]) == 2
    assert Path(lib_svc.resolve(lib["library_id"])["path"]).resolve() == root.resolve()

    # Pre-upgrade snapshot helper creates verified SQLite snapshot and prunes beyond max_snapshots
    from rag.sqlite_store import KBSQLiteStore

    kb = KBSQLiteStore(str(root))
    kb.init_db()
    kb.upsert_document("d1", "raw/a.md", "h1", title="A")
    kb.close()

    snap1 = create_pre_upgrade_snapshot(str(root), app_version="0.2.0", home=str(home), max_snapshots=2)
    assert snap1["ok"] is True and snap1["skipped"] is False
    assert "knowledge.db" in snap1["databases"]
    snap_db = Path(snap1["snapshot_dir"]) / "knowledge.db"
    assert snap_db.is_file()
    ok_db, detail = integrity_check_sqlite(str(snap_db))
    assert ok_db, detail

    time.sleep(0.02)
    snap2 = create_pre_upgrade_snapshot(str(root), app_version="0.2.1", home=str(home), max_snapshots=2)
    time.sleep(0.02)
    snap3 = create_pre_upgrade_snapshot(str(root), app_version="0.2.2", home=str(home), max_snapshots=2)
    assert snap2["ok"] and snap3["ok"]
    pre_upgrade_root = home / "backups" / "pre-upgrade"
    remaining = [p for p in pre_upgrade_root.iterdir() if p.is_dir()]
    assert len(remaining) == 2


# ── 8. Chat Attachments: SHA-256 writeOnce, lightweight session refs, endpoint & hydration ──


def test_chat_attachments_write_once_lightweight_session_serve_and_hydration(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from service.chat_attachment_service import (
        dehydrate_chat_attachments,
        hydrate_chat_attachments,
        store_chat_attachments,
    )
    from service.library_service import LibraryService
    from web.backend.app import create_app
    from web.backend.deps import reset_dependency_caches

    home = tmp_path / "home"
    libs = tmp_path / "libs"
    libs.mkdir()
    lib_svc = LibraryService(home=str(home))
    lib_a = lib_svc.create("LibA", str(libs))
    lib_b = lib_svc.create("LibB", str(libs))
    root_a = Path(lib_svc.resolve(lib_a["library_id"])["path"])

    png_bytes = b"\x89PNG\r\n\x1a\n" + b"0123456789abcdef" * 8
    b64 = base64.b64encode(png_bytes).decode("ascii")
    data_url = f"data:image/png;base64,{b64}"
    expected_sha = hashlib.sha256(png_bytes).hexdigest()

    stored1 = store_chat_attachments(
        str(root_a),
        [
            {"type": "image", "name": "diagram.png", "mime_type": "image/png", "data_url": data_url},
            {"type": "file", "name": "algo.py", "mime_type": "text/x-python", "text": "def f(): return 1", "char_count": 17, "truncated": False},
        ],
    )
    assert stored1[0]["attachment_id"] == expected_sha
    assert "data_url" not in stored1[0]
    assert "text" not in stored1[1]
    assert stored1[1]["attachment_id"]

    # writeOnce: second store does not rewrite existing file mtime
    img_path = root_a / ".bobodan" / "attachments" / f"{expected_sha}.png"
    assert img_path.is_file()
    mtime_before = img_path.stat().st_mtime_ns
    stored2 = store_chat_attachments(
        str(root_a),
        [{"type": "image", "name": "diagram.png", "mime_type": "image/png", "data_url": data_url}],
    )
    assert stored2[0]["attachment_id"] == expected_sha
    assert img_path.stat().st_mtime_ns == mtime_before

    # Hydration restores full data_url & text for provider; dehydration strips them back
    hydrated = hydrate_chat_attachments(str(root_a), stored1)
    assert hydrated[0]["data_url"] == data_url
    assert hydrated[1]["text"] == "def f(): return 1"
    dehydrated = dehydrate_chat_attachments(hydrated)
    assert "data_url" not in dehydrated[0]
    assert "text" not in dehydrated[1]

    # Library-scoped HTTP endpoint serves image for LibA and returns 404 for LibB (strict isolation)
    monkeypatch.setenv("BOBODAN_HOME", str(home))
    monkeypatch.setenv("BOBODAN_WORKSPACE", str(root_a))
    reset_dependency_caches()
    try:
        client = TestClient(create_app())
        ok_resp = client.get(
            f"/api/chat/attachments/{expected_sha}/raw",
            headers={"X-Bobodan-Library-ID": lib_a["library_id"]},
        )
        assert ok_resp.status_code == 200
        assert ok_resp.content == png_bytes
        assert ok_resp.headers["content-type"].startswith("image/png")

        # Query-param library scoping works for <img src> too
        ok_query = client.get(f"/api/chat/attachments/{expected_sha}/raw?library={lib_a['library_id']}")
        assert ok_query.status_code == 200
        assert ok_query.content == png_bytes

        # Cross-library request MUST be 404!
        cross_resp = client.get(
            f"/api/chat/attachments/{expected_sha}/raw",
            headers={"X-Bobodan-Library-ID": lib_b["library_id"]},
        )
        assert cross_resp.status_code == 404

        # Session with stored ref AND legacy inline base64 session both serialize cleanly via GET /api/chat/sessions/{id}
        s = Session.new(str(root_a))
        s.library_id = lib_a["library_id"]
        s.add_message("user", "看新附件", attachments=stored1)
        s.add_message(
            "user",
            "看旧内联附件",
            attachments=[{"type": "image", "name": "legacy.png", "mime_type": "image/png", "data_url": data_url}],
        )
        sess_dir = root_a / ".session"
        sess_dir.mkdir(exist_ok=True)
        s.save_to_file(str(sess_dir / f"{s.session_id}.json"))

        raw_json = (sess_dir / f"{s.session_id}.json").read_text(encoding="utf-8")
        # Stored ref turn has attachment_id (not duplicated base64)
        parsed = json.loads(raw_json)
        assert "data_url" not in parsed["messages"][0]["attachments"][0]
        assert parsed["messages"][0]["attachments"][0]["attachment_id"] == expected_sha

        detail_resp = client.get(
            f"/api/chat/sessions/{s.session_id}",
            headers={"X-Bobodan-Library-ID": lib_a["library_id"]},
        )
        assert detail_resp.status_code == 200
        msgs = detail_resp.json()["messages"]
        assert msgs[0]["attachments"][0]["attachment_id"] == expected_sha
        assert f"/api/chat/attachments/{expected_sha}/raw" in msgs[0]["attachments"][0]["data_url"]
        assert msgs[1]["attachments"][0]["data_url"] == data_url
    finally:
        reset_dependency_caches()


def test_replay_stream_disconnect_calls_note_disconnect_in_finally(tmp_path, monkeypatch):
    """Regression test: closing /replay mid-stream must call note_disconnect so run doesn't become a zombie."""
    import asyncio
    from types import SimpleNamespace

    from web.backend.deps import reset_dependency_caches
    from web.backend.routers.chat import replay_stream
    from web.backend.run_pump import RunPump, register_pump, unregister_pump
    from web.backend.run_registry import get_run_registry
    from web.backend.sse import get_stream_store

    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("BOBODAN_WORKSPACE", str(tmp_path / "ws"))
    (tmp_path / "ws").mkdir(parents=True, exist_ok=True)
    reset_dependency_caches()

    stream_id = "replay-disconnect-test-1"
    release_producer = threading.Event()
    disconnect_calls: list[str] = []

    store = get_stream_store(str(tmp_path / "ws"))
    registry = get_run_registry()
    orig_note_disconnect = registry.note_disconnect

    def spy_disconnect(sid: str):
        disconnect_calls.append(sid)
        return orig_note_disconnect(sid)

    monkeypatch.setattr(registry, "note_disconnect", spy_disconnect)

    def producer():
        store.append(stream_id, "run_started", {"run_id": "r1"})
        yield ""
        release_producer.wait(timeout=5.0)
        store.append(stream_id, "run_completed", {"run_id": "r1"})
        yield ""

    registry.start(stream_id, grace_seconds=30.0)
    pump = register_pump(RunPump(stream_id, producer(), store=store, registry=registry)).start()
    try:
        # Wait until first frame is emitted while producer is still blocked.
        deadline = time.monotonic() + 2.0
        while not store.replay(stream_id, 0) and time.monotonic() < deadline:
            time.sleep(0.01)

        fake_request = SimpleNamespace(
            state=SimpleNamespace(library_workspace=str(tmp_path / "ws")),
            headers={},
        )
        response = replay_stream(stream_id, fake_request, after_seq=0)

        async def _consume_one_and_disconnect() -> str:
            it = response.body_iterator
            try:
                first_chunk = await anext(it)
                assert not pump.finished
                return first_chunk if isinstance(first_chunk, str) else first_chunk.decode("utf-8")
            finally:
                await it.aclose()

        chunk = asyncio.run(_consume_one_and_disconnect())
        assert "event: run_started" in chunk
        assert stream_id in disconnect_calls
    finally:
        release_producer.set()
        pump.join(timeout=3.0)
        unregister_pump(pump)
        reset_dependency_caches()


def test_per_request_services_reuse_process_wide_pool_without_handle_growth(tmp_path):
    """Per-request MemoryService / ConceptService / UsageService instantiations reuse one pooled handle per DB and close when GC'd."""
    import gc

    from core.db import active_pooled_connection_count
    from service.concept_service import ConceptService
    from service.memory_service import MemoryService
    from service.usage_service import UsageService

    ws = tmp_path / "ws"
    home = tmp_path / "home"
    ws.mkdir()
    home.mkdir()

    close_all_connections(str(ws))
    close_all_connections(str(home))

    held = []
    for _ in range(15):
        mem = MemoryService(str(ws), home=str(home))
        mem.list_knowledge()
        cs = ConceptService(str(ws))
        cs.get_status()
        usage = UsageService(home=str(home))
        usage.list(days=1)
        held.append((mem, cs, usage))

    # Even with 15 simultaneous live service instances, only 1 pooled connection per DB file exists!
    assert active_pooled_connection_count(str(ws)) == 2
    assert active_pooled_connection_count(str(home)) == 2

    # Dropping all references automatically closes the pooled connections (0 WinError 32 on Windows).
    del mem, cs, usage
    held.clear()
    gc.collect()
    assert active_pooled_connection_count(str(ws)) == 0
    assert active_pooled_connection_count(str(home)) == 0
    shutil.rmtree(ws)
    shutil.rmtree(home)


def test_backup_restore_http_endpoint_returns_409_on_same_machine_conflict(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from service.backup_service import BackupService
    from service.library_service import LibraryService
    from web.backend.app import create_app
    from web.backend.deps import reset_dependency_caches

    home = tmp_path / "home"
    libs = tmp_path / "libs"
    libs.mkdir()
    lib_svc = LibraryService(home=str(home))
    lib = lib_svc.create("Physics", str(libs))
    root = Path(lib_svc.resolve(lib["library_id"])["path"])

    archive = tmp_path / "physics.zip"
    assert BackupService(home=str(home)).create_backup(str(root), str(archive), include_global=False)["ok"] is True

    monkeypatch.setenv("BOBODAN_HOME", str(home))
    monkeypatch.setenv("BOBODAN_WORKSPACE", str(root))
    reset_dependency_caches()
    try:
        client = TestClient(create_app())
        target = tmp_path / "restore-target"
        with archive.open("rb") as fh:
            resp = client.post(
                "/api/backup/restore",
                data={"target_dir": str(target), "new_library_id": "false"},
                files={"file": ("physics.zip", fh, "application/zip")},
            )
        assert resp.status_code == 409, resp.text
        assert resp.json()["error"]["code"] == "restore_library_id_conflict"
        assert not target.exists()
    finally:
        reset_dependency_caches()


def test_chat_runs_hydrates_attachments_across_turns_and_persists_lightweight_refs(
    tmp_path, monkeypatch, scripted_provider
):
    """End-to-end: POST /api/chat/runs hydrates stored image refs for LLM calls while keeping session JSON tiny."""
    from fastapi.testclient import TestClient
    from service.library_service import LibraryService
    from web.backend.app import create_app
    from web.backend.deps import reset_dependency_caches

    home = tmp_path / "home"
    libs = tmp_path / "libs"
    libs.mkdir()
    lib_svc = LibraryService(home=str(home))
    lib = lib_svc.create("VisionLib", str(libs))
    root = Path(lib_svc.resolve(lib["library_id"])["path"])

    png_bytes = b"\x89PNG\r\n\x1a\n" + b"vision-payload-bytes" * 4
    b64 = base64.b64encode(png_bytes).decode("ascii")
    data_url = f"data:image/png;base64,{b64}"
    expected_sha = hashlib.sha256(png_bytes).hexdigest()

    scripted_provider.model = "gpt-4o"
    scripted_provider.name = "openai"
    scripted_provider.queue("收到图片并已分析。", "右上角是一个节点。")

    monkeypatch.setenv("BOBODAN_HOME", str(home))
    monkeypatch.setenv("BOBODAN_WORKSPACE", str(root))
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-only")
    reset_dependency_caches()
    monkeypatch.setattr(
        "service.runtime_service.RuntimeContext.create_provider",
        lambda self, name, model=None: scripted_provider,
    )

    try:
        client = TestClient(create_app())
        headers = {"X-Bobodan-Library-ID": lib["library_id"]}

        # Turn 1: attach an inline PNG image
        resp1 = client.post(
            "/api/chat/runs",
            headers=headers,
            json={
                "message": "分析这张图",
                "provider": "openai",
                "model": "gpt-4o",
                "attachments": [
                    {"type": "image", "name": "fig1.png", "mime_type": "image/png", "data_url": data_url}
                ],
            },
        )
        assert resp1.status_code == 200, resp1.text
        chat_session_id = ""
        for line in resp1.text.splitlines():
            if line.startswith("data: ") and "chat_session_id" in line:
                payload = json.loads(line[6:])
                if payload.get("chat_session_id"):
                    chat_session_id = payload["chat_session_id"]
                    break
        assert chat_session_id

        # Session JSON on disk MUST hold lightweight attachment_id (NO inline base64 data_url!)
        session_file = root / ".session" / f"{chat_session_id}.json"
        assert session_file.is_file()
        raw_session = session_file.read_text(encoding="utf-8")
        assert b64 not in raw_session
        assert expected_sha in raw_session

        # Provider on Turn 1 MUST have received hydrated data_url
        turn1_user = [m for m in scripted_provider.requests[0]["messages"] if m.get("role") == "user"][-1]
        assert turn1_user["attachments"][0]["data_url"] == data_url

        # Turn 2: follow-up in the SAME session -> prior turn's attachment_id is hydrated before provider call!
        resp2 = client.post(
            "/api/chat/runs",
            headers=headers,
            json={
                "chat_session_id": chat_session_id,
                "message": "再仔细看看右上角",
                "provider": "openai",
                "model": "gpt-4o",
            },
        )
        assert resp2.status_code == 200, resp2.text
        turn2_users = [m for m in scripted_provider.requests[1]["messages"] if m.get("role") == "user"]
        assert turn2_users[0]["attachments"][0]["data_url"] == data_url

        # Session JSON after Turn 2 STILL contains NO inline base64!
        assert b64 not in session_file.read_text(encoding="utf-8")
    finally:
        reset_dependency_caches()
