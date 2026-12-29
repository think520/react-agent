"""Tests for Wave B+ handwritten note import: dual-engine routing, assets, visual polish, and .md export."""

from __future__ import annotations

import io
from types import SimpleNamespace

import pytest
from PIL import Image

from memory.personal_store import PersonalKnowledgeStore
from service.memory_service import MemoryService
from service.note_import_service import (
    assess_transcription_quality,
    count_unclear_markers,
    normalize_unclear_markers,
    polish_note_with_optional_vision,
    transcribe_note_files,
)
from tests.llm_fake import ScriptedProvider


@pytest.fixture
def note_api_client(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from web.backend.app import create_app
    from web.backend.deps import reset_dependency_caches

    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        """
llm:
  default_provider: dummy
  providers:
    dummy:
      type: deepseek
      api_key_env: DUMMY_API_KEY
      model: deepseek-chat
    vision_demo:
      type: openai_compatible
      api_key_env: VISION_DEMO_KEY
      base_url: https://example.invalid/v1
      model: gpt-4o
      models:
        - id: gpt-4o
          name: GPT-4o
          supports_vision: true
agent:
  timeout: 30
  max_retries: 0
session:
  save_dir: .session
  max_messages: 20
mcp:
  enabled: false
""".strip(),
        encoding="utf-8",
    )
    monkeypatch.setenv("BOBODAN_CONFIG", str(config_path))
    monkeypatch.setenv("BOBODAN_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / ".bobodan-home"))
    monkeypatch.setenv("DUMMY_API_KEY", "test-key")
    monkeypatch.setenv("VISION_DEMO_KEY", "vision-key")
    reset_dependency_caches()
    try:
        client = TestClient(create_app())
        client.workspace = tmp_path
        yield client
    finally:
        reset_dependency_caches()


def _make_png(width: int = 1000, height: int = 800, color: tuple[int, int, int] = (245, 240, 230)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buf, format="PNG")
    return buf.getvalue()


def test_quality_assessment_uses_objective_tiers_and_normalizes_markers():
    assert normalize_unclear_markers("这里有 【模糊】 和 [ 模糊 ]") == "这里有 [模糊] 和 [模糊]"
    assert count_unclear_markers("第一处 [模糊] 第二处 【模糊】") == 2

    high = assess_transcription_quality("# 梯度下降\n\n对于光滑凸函数，步长满足 $0 < \\eta \\le 1/L$。")
    assert high["level"] == "high"
    assert high["unclear_count"] == 0

    review = assess_transcription_quality(
        "# 梯度下降\n\n此处推导得出 $f(x_k) - [模糊] \\ge 0$，需要确认符号。",
        low_res_files=["top_half.png"],
    )
    assert review["level"] == "review"
    assert review["unclear_count"] == 1
    assert any("分辨率偏低" in w for w in review["warnings"])

    low = assess_transcription_quality("太短")
    assert low["level"] == "low"

    many_unclear = assess_transcription_quality(
        "这是一页非常潦草的笔记：" + " [模糊]" * 5 + "，请重拍。"
    )
    assert many_unclear["level"] == "low"
    assert many_unclear["unclear_count"] == 5


def test_personal_store_note_assets_lifecycle_and_single_markdown_export(tmp_path):
    workspace = tmp_path / "lib"
    home = tmp_path / "home"
    workspace.mkdir()
    home.mkdir()
    store = PersonalKnowledgeStore(str(workspace), home=str(home))
    try:
        png_bytes = _make_png(1200, 900)
        asset = store.save_note_asset(
            scope="library",
            filename="page1.png",
            content=png_bytes,
            mime_type="image/png",
        )
        assert asset["width"] == 1200
        assert asset["height"] == 900
        assert store.read_note_asset(asset["asset_id"], scope="library") == (png_bytes, "image/png")
        # Path traversal must always be rejected
        assert store.read_note_asset("../escape", scope="library") is None

        item = store.create_item(
            scope="library",
            kind="course_insight",
            title="拉格朗日中值定理 / 笔迹",
            content="如果 $f$ 在 $[a,b]$ 连续，则在 $(a,b)$ 可导处存在 $\\xi$。",
            references=[{"document_id": "doc-1", "title": "高数上册", "page": 18}],
            assets=[asset],
        )
        assert len(item["assets"]) == 1
        assert item["assets"][0]["asset_id"] == asset["asset_id"]

        # Referenced asset must not be deleted prematurely
        assert store.delete_note_asset(asset["asset_id"], scope="library") is False
        assert store.read_note_asset(asset["asset_id"], scope="library") is not None

        # Single-note Markdown export is clean text with linked references (no base64)
        exported = store.export_item_markdown(item["id"])
        assert exported is not None
        filename, md = exported
        assert filename.endswith(".md")
        assert "/" not in filename
        assert "# 拉格朗日中值定理 / 笔迹" in md
        assert "## 关联资料" in md
        assert "高数上册（第 18 页）" in md
        assert "data:image" not in md

        # Deleting the note cleans up its unreferenced asset on disk
        assert store.delete_item(item["id"]) is True
        assert store.read_note_asset(asset["asset_id"], scope="library") is None
    finally:
        store.close()


def test_transcribe_note_files_merges_multi_image_via_vision_with_anti_hallucination_prompt(tmp_path, monkeypatch):
    workspace = tmp_path / "lib"
    home = tmp_path / "home"
    workspace.mkdir()
    home.mkdir()
    mem = MemoryService(str(workspace), home=str(home))

    provider = ScriptedProvider(
        turns=[
            "```markdown\n# 泰勒展开\n\n上半页：$e^x = 1 + x + [模糊]$\n```",
            "下半页：余项 $R_n(x) = \\frac{f^{(n+1)}(\\xi)}{(n+1)!} x^{n+1}$",
        ],
        name="dashscope",
        model="qwen-vl-max",
    )

    fake_runtime = SimpleNamespace(create_provider=lambda _p, model=None: provider)
    monkeypatch.setattr(
        "service.note_import_service.list_note_import_capabilities",
        lambda _cfg, _pref: {
            "vision_available": True,
            "vision_models": [{"ref": "dashscope::qwen-vl-max", "provider": "dashscope", "model": "qwen-vl-max", "label": "dashscope · qwen-vl-max", "is_default": False}],
            "recommended_image_engine": "vision",
            "recommended_pdf_engine": "unavailable",
            "ocr": {"available": False},
        },
    )

    # Without explicit confirmation, must refuse
    unconfirmed = transcribe_note_files(
        [("top.png", _make_png(1200, 900), "image/png")],
        confirmed=False,
        runtime=fake_runtime,
        memory_service=mem,
    )
    assert unconfirmed["ok"] is False
    assert unconfirmed["code"] == "note_import_confirmation_required"

    # With confirmation, 2 split photos (one low-res) merge into a single note in order
    res = transcribe_note_files(
        [
            ("top.png", _make_png(1200, 900), "image/png"),
            ("bottom.png", _make_png(600, 500), "image/png"),
        ],
        engine="auto",
        scope="library",
        confirmed=True,
        runtime=fake_runtime,
        memory_service=mem,
    )
    assert res["ok"] is True
    assert res["engine_used"] == "vision"
    assert res["model_label"] == "dashscope · qwen-vl-max"
    assert len(res["assets"]) == 2
    assert provider.call_count == 2
    first_messages = provider.requests[0]["messages"]
    assert "[模糊]" in first_messages[0]["content"]
    assert first_messages[1]["content"][1]["type"] == "image_url"
    assert "上半页" in res["markdown"]
    assert "下半页" in res["markdown"]
    assert res["markdown"].index("上半页") < res["markdown"].index("下半页")
    assert res["quality"]["level"] == "review"
    assert res["quality"]["unclear_count"] == 1
    assert any("bottom.png" in w for w in res["quality"]["warnings"])


def test_transcribe_auto_transparently_falls_back_to_ocr_and_explicit_vision_never_silently_downgrades(tmp_path, monkeypatch):
    workspace = tmp_path / "lib"
    home = tmp_path / "home"
    workspace.mkdir()
    home.mkdir()
    mem = MemoryService(str(workspace), home=str(home))

    monkeypatch.setattr(
        "service.note_import_service.list_note_import_capabilities",
        lambda _cfg, _pref: {
            "vision_available": False,
            "vision_models": [],
            "recommended_image_engine": "deepseek_ocr",
            "recommended_pdf_engine": "deepseek_ocr",
            "ocr": {"available": True},
        },
    )
    monkeypatch.setattr(
        "rag.ocr_deepseek.recognize_bytes_with_deepseek_ocr",
        lambda name, content, **kw: SimpleNamespace(
            pages=[SimpleNamespace(index=0, text="矩阵特征值满足 $Ax = \\lambda x$，求特征多项式。")],
            warnings=[],
        ),
    )

    # Explicit engine="vision" must NOT silently downgrade to OCR
    explicit = transcribe_note_files(
        [("note.png", _make_png(1000, 800), "image/png")],
        engine="vision",
        confirmed=True,
        memory_service=mem,
    )
    assert explicit["ok"] is False
    assert explicit["code"] == "vision_not_configured"

    # engine="auto" transparently falls back to DeepSeek OCR with fallback_reason
    auto_res = transcribe_note_files(
        [("note.png", _make_png(1000, 800), "image/png")],
        engine="auto",
        confirmed=True,
        memory_service=mem,
    )
    assert auto_res["ok"] is True
    assert auto_res["engine_used"] == "deepseek_ocr"
    assert "DeepSeek OCR" in auto_res["fallback_reason"]
    assert len(auto_res["assets"]) == 1


def test_polish_note_with_optional_vision_uses_original_photo_when_available(tmp_path, monkeypatch):
    workspace = tmp_path / "lib"
    home = tmp_path / "home"
    workspace.mkdir()
    home.mkdir()
    mem = MemoryService(str(workspace), home=str(home))
    saved = mem.save_note_asset(scope="library", filename="hw.png", content=_make_png(1000, 800), mime_type="image/png")
    asset_id = saved["asset"]["asset_id"]

    vlm = ScriptedProvider(
        turns=["# 微积分\n\n$\\int_0^1 x^2 dx = \\frac{1}{3}$"],
        name="openai",
        model="gpt-4o",
    )

    monkeypatch.setattr(
        "service.note_import_service.list_note_import_capabilities",
        lambda _cfg, _pref: {
            "vision_available": True,
            "vision_models": [{"ref": "openai::gpt-4o", "provider": "openai", "model": "gpt-4o", "label": "openai · gpt-4o", "is_default": True}],
            "ocr": {"available": False},
        },
    )
    res = polish_note_with_optional_vision(
        "# 微积分\n\nint_0^1 x^2 dx = 1/3",
        asset_ids=[asset_id],
        scope="library",
        runtime=SimpleNamespace(create_provider=lambda _p, model=None: vlm),
        memory_service=mem,
    )
    assert res["ok"] is True
    assert res["used_vision"] is True
    sent_messages = vlm.last_messages()
    assert sent_messages is not None
    assert any(
        isinstance(part, dict) and part.get("type") == "image_url"
        for part in sent_messages[1]["content"]
    )
    assert "$\\int_0^1 x^2 dx = \\frac{1}{3}$" in res["markdown"]


def test_memory_router_note_transcribe_assets_long_note_and_export_roundtrip(note_api_client, monkeypatch):
    vlm = ScriptedProvider(
        turns=["# 线代笔记\n\n特征向量 [模糊] 正交。"],
        name="vision_demo",
        model="gpt-4o",
    )
    monkeypatch.setattr(
        "web.backend.routers.memory.get_runtime_context",
        lambda: SimpleNamespace(create_provider=lambda _p, model=None: vlm),
    )

    cap_resp = note_api_client.get("/api/memory/notes/import-capabilities")
    assert cap_resp.status_code == 200
    caps = cap_resp.json()
    assert caps["vision_available"] is True
    assert caps["recommended_image_engine"] == "vision"
    assert any(m["model"] == "gpt-4o" for m in caps["vision_models"])

    png = _make_png(1000, 800)
    transcribe_resp = note_api_client.post(
        "/api/memory/notes/transcribe",
        data={"engine": "auto", "scope": "library", "confirmed": "true"},
        files=[("files", ("part1.png", png, "image/png"))],
    )
    assert transcribe_resp.status_code == 200
    payload = transcribe_resp.json()
    assert payload["engine_used"] == "vision"
    assert payload["quality"]["unclear_count"] == 1
    asset = payload["assets"][0]

    # Fetch persisted handwriting photo via /raw endpoint
    raw_resp = note_api_client.get(f"/api/memory/note-assets/{asset['asset_id']}/raw?scope=library")
    assert raw_resp.status_code == 200
    assert raw_resp.headers["content-type"] == "image/png"
    assert raw_resp.content == png

    # Create note with >5000 chars (verifies raised 20,000 limit) and attached asset
    long_content = "线性代数推导内容。" * 700  # 6,300 chars
    create_resp = note_api_client.post(
        "/api/memory/knowledge",
        json={
            "scope": "library",
            "kind": "course_insight",
            "title": "线代笔记",
            "content": long_content,
            "assets": [asset],
        },
    )
    assert create_resp.status_code == 200
    created_item = create_resp.json()["item"]
    assert len(created_item["assets"]) == 1

    # Single-note .md export
    export_resp = note_api_client.get(f"/api/memory/knowledge/{created_item['id']}/export")
    assert export_resp.status_code == 200
    assert "text/markdown" in export_resp.headers["content-type"]
    assert "attachment;" in export_resp.headers["content-disposition"]
    assert "# 线代笔记" in export_resp.text

    # Deleting note cascades disk cleanup for its handwriting photo
    del_resp = note_api_client.delete(f"/api/memory/knowledge/{created_item['id']}")
    assert del_resp.status_code == 200
    after_del = note_api_client.get(f"/api/memory/note-assets/{asset['asset_id']}/raw?scope=library")
    assert after_del.status_code == 404


def test_backup_and_restore_preserves_handwritten_note_assets(tmp_path):
    from service.backup_service import BackupService
    from service.library_service import LibraryService

    home = tmp_path / "home"
    src_lib = tmp_path / "src-library"
    dst_lib = tmp_path / "dst-library"
    home.mkdir()
    src_lib.mkdir()
    LibraryService(home=str(home)).initialize(str(src_lib), name="原图备份库")

    store = PersonalKnowledgeStore(str(src_lib), home=str(home))
    try:
        png = _make_png(1100, 850)
        asset = store.save_note_asset(scope="library", filename="hw.png", content=png, mime_type="image/png")
        store.create_item(
            scope="library",
            kind="course_insight",
            title="备份手写笔记",
            content="含原图附件。",
            assets=[asset],
        )
    finally:
        store.close()

    backup_svc = BackupService(home=str(home))
    created = backup_svc.create_backup(str(src_lib), include_global=False)
    assert created["ok"] is True

    restored = backup_svc.restore_backup(
        created["archive_path"], str(dst_lib), restore_global=False, new_library_id=True
    )
    assert restored["ok"] is True

    restored_store = PersonalKnowledgeStore(str(dst_lib), home=str(home))
    try:
        loaded = restored_store.read_note_asset(asset["asset_id"], scope="library")
        assert loaded == (png, "image/png")
    finally:
        restored_store.close()
