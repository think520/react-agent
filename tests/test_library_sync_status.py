"""Tests for read-only lightweight external file change detection (GET /api/libraries/{id}/sync-status)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from service.library_service import LibraryService
from web.backend.app import create_app


def _make_library(tmp_path: Path) -> tuple[LibraryService, dict, Path]:
    home = tmp_path / "home"
    lib_parent = tmp_path / "libs"
    svc = LibraryService(home=str(home))
    lib = svc.create("机器学习", str(lib_parent))
    root = Path(svc.resolve(lib["library_id"])["path"])
    return svc, lib, root


def test_sync_status_detects_added_modified_removed_and_ignores_metadata(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("BOBODAN_HOME", str(home))
    svc, lib, root = _make_library(tmp_path)
    lib_id = lib["library_id"]

    # Empty freshly-created library: no knowledge.db yet, clean (no material files).
    status0 = svc.sync_status(lib_id)
    assert status0["ok"] is True
    assert status0["dirty"] is False
    assert status0["total_changes"] == 0
    assert not (root / ".knowledge" / "knowledge.db").exists()

    # Drop a material file + an ignored repo metadata file + an unsupported extension.
    (root / "01-notes.md").write_text("# 梯度下降\n\n初始内容。", encoding="utf-8")
    (root / "README.md").write_text("# ignored repo metadata", encoding="utf-8")
    (root / "scratch.tmp").write_text("ignored extension", encoding="utf-8")

    status1 = svc.sync_status(lib_id)
    assert status1["dirty"] is True
    assert status1["added_count"] == 1
    assert status1["modified_count"] == 0
    assert status1["removed_count"] == 0
    assert status1["sample_changes"] == ["01-notes.md"]
    # Must remain read-only: still no knowledge.db created by sync_status.
    assert not (root / ".knowledge" / "knowledge.db").exists()

    # Run official incremental sync -> becomes clean.
    svc.sync(lib_id, config={})
    status2 = svc.sync_status(lib_id)
    assert status2["dirty"] is False
    assert status2["total_changes"] == 0

    # Modify the indexed file (even within the same second!) -> detected as modified.
    (root / "01-notes.md").write_text("# 梯度下降\n\n更新后的推导公式 $x_{t+1} = x_t - \\eta \\nabla f(x_t)$。", encoding="utf-8")
    status3 = svc.sync_status(lib_id)
    assert status3["dirty"] is True
    assert status3["modified_count"] == 1
    assert status3["added_count"] == 0
    assert status3["removed_count"] == 0

    # Sync again, then delete the file externally -> detected as removed.
    svc.sync(lib_id, config={})
    (root / "01-notes.md").unlink()
    status4 = svc.sync_status(lib_id)
    assert status4["dirty"] is True
    assert status4["removed_count"] == 1
    assert status4["total_changes"] == 1


def test_sync_status_http_endpoint_and_404(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("BOBODAN_HOME", str(home))
    svc, lib, root = _make_library(tmp_path)
    (root / "chapter1.md").write_text("# Chapter 1\n\nLinear algebra.", encoding="utf-8")

    app = create_app()
    client = TestClient(app)

    resp = client.get(f"/api/libraries/{lib['library_id']}/sync-status")
    assert resp.status_code == 200
    data = resp.json()
    assert data["dirty"] is True
    assert data["added_count"] == 1
    assert all(not Path(item).is_absolute() for item in data["sample_changes"])

    missing = client.get("/api/libraries/does-not-exist/sync-status")
    assert missing.status_code == 404
