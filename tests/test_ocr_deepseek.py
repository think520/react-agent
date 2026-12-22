"""Zero-cost tests for M3 Capability-Aware DeepSeek OCR (adapter, KBService, chat attachments, HTTP API)."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

import httpx
import pytest

from core.cancellation import CancelToken, RunCancelled
from rag.ocr_deepseek import (
    MAX_OCR_FILE_BYTES,
    OCRError,
    clean_deepseek_ocr_text,
    ocr_capability_status,
    recognize_bytes_with_deepseek_ocr,
    resolve_deepseek_ocr_config,
)
from rag.retriever import clear_retrieval_cache
from service.chat_attachment_service import ocr_chat_attachment
from service.kb_service import KBService


class _FakeResponse:
    def __init__(self, status_code: int = 200, text: str = "", json_data: Any = None):
        self.status_code = status_code
        self._text = text
        self._json_data = json_data

    def json(self) -> Any:
        if self._json_data is not None:
            return self._json_data
        import json as _json

        return _json.loads(self._text)


def _install_fake_httpx(monkeypatch, handler):
    calls: list[dict[str, Any]] = []

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            self.timeout = kwargs.get("timeout")

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def post(self, url, *, headers=None, data=None, files=None):
            call = {"url": url, "headers": headers or {}, "data": data or {}, "files": files or {}}
            calls.append(call)
            return handler(call)

    monkeypatch.setattr(httpx, "Client", _FakeClient)
    return calls


def _minimal_blank_pdf_bytes() -> bytes:
    """Valid 1-page blank PDF bytes (produces zero native text in pypdf/pdfplumber)."""
    return (
        b"%PDF-1.4\n"
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >> endobj\n"
        b"xref\n0 4\n0000000000 65535 f \n"
        b"0000000009 00000 n \n0000000058 00000 n \n0000000115 00000 n \n"
        b"trailer << /Size 4 /Root 1 0 R >>\nstartxref\n184\n%%EOF\n"
    )


def _deepseek_config(api_key: str = "sk-test-secret-ocr-key", base_url: str = "https://api.deepseek.com/v1") -> dict:
    return {
        "llm": {
            "default_provider": "deepseek",
            "providers": {
                "deepseek": {
                    "type": "deepseek",
                    "api_key": api_key,
                    "base_url": base_url,
                    "model": "deepseek-chat",
                }
            },
        }
    }


def _seed_pdf_document(
    workspace: Path,
    filename: str = "scanned_lecture.pdf",
    *,
    extraction_status: str = "empty",
    chunks: list[dict[str, Any]] | None = None,
) -> tuple[str, Path]:
    from rag.sqlite_store import KBSQLiteStore, make_chunk_row

    pdf_path = workspace / filename
    pdf_bytes = _minimal_blank_pdf_bytes()
    pdf_path.write_bytes(pdf_bytes)
    content_hash = hashlib.sha256(pdf_bytes).hexdigest()
    source = f"course/{filename}"
    doc_id = hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]

    store = KBSQLiteStore(str(workspace))
    store.init_db()
    try:
        store.upsert_document(
            document_id=doc_id,
            source=source,
            content_hash=content_hash,
            path=str(pdf_path),
            kind="course_document",
            title=Path(filename).stem,
            course="Probability",
            extraction={
                "file_type": "pdf",
                "parser": "pypdf",
                "status": extraction_status,
                "total_units": 2,
                "extracted_units": 1 if chunks else 0,
                "empty_units": 1 if chunks else 2,
                "extracted_characters": sum(len(c["text"]) for c in (chunks or [])),
                "image_count": 0,
                "warnings": ["no_searchable_text"] if not chunks else ["scanned_or_empty_pages"],
            },
        )
        if chunks:
            rows = [
                make_chunk_row(
                    chunk_id=c["id"],
                    document_id=doc_id,
                    source=source,
                    chunk_index=idx,
                    text=c["text"],
                    title=Path(filename).stem,
                    course="Probability",
                    page_start=c.get("page_start"),
                    page_end=c.get("page_end", c.get("page_start")),
                )
                for idx, c in enumerate(chunks)
            ]
            store.insert_chunks(rows)
    finally:
        store.close()
    return doc_id, pdf_path


# ── Adapter & config tests ─────────────────────────────────────────────────


def test_ocr_capability_status_configured_and_missing(monkeypatch, tmp_path):
    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / ".home"))
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)

    missing = ocr_capability_status({"llm": {"providers": {}}})
    assert missing["available"] is False
    assert missing["reason_code"] == "ocr_not_configured"
    assert "设置" in missing["action"]

    secret = "sk-super-secret-do-not-leak-999"
    ready = ocr_capability_status(_deepseek_config(api_key=secret, base_url="https://api.deepseek.com"))
    assert ready["available"] is True
    assert ready["reason_code"] == "ready"
    assert ready["endpoint_host"] == "api.deepseek.com"
    assert secret not in str(ready)

    key, endpoint = resolve_deepseek_ocr_config(_deepseek_config(api_key=secret, base_url="https://api.deepseek.com"))
    assert key == secret
    assert endpoint == "https://api.deepseek.com/v1/tools/ocr"


def test_recognize_bytes_success_keepalive_and_length_warning(monkeypatch, tmp_path):
    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / ".home"))
    raw_json = (
        "\n   \n"
        '{"id":"ocr-123","object":"ocr.result","purpose":"rich_layout_recognition",'
        '"page_count":2,'
        '"pages":['
        '{"index":1,"text":"# 第二页\\n公式内容","finish_reason":"length"},'
        '{"index":0,"text":"# 第一页\\n引言内容","finish_reason":"stop"}'
        '],'
        '"usage":{"input_tokens":120,"output_tokens":340}}'
    )
    calls = _install_fake_httpx(monkeypatch, lambda _call: _FakeResponse(200, text=raw_json))

    result = recognize_bytes_with_deepseek_ocr(
        "lecture.pdf",
        _minimal_blank_pdf_bytes(),
        config=_deepseek_config(),
    )

    assert len(calls) == 1
    assert calls[0]["url"] == "https://api.deepseek.com/v1/tools/ocr"
    assert calls[0]["headers"]["Authorization"] == "Bearer sk-test-secret-ocr-key"
    assert calls[0]["data"]["purpose"] == "rich_layout_recognition"
    assert result.ocr_id == "ocr-123"
    assert result.page_count == 2
    assert [p.index for p in result.pages] == [0, 1]
    assert result.pages[0].text.startswith("# 第一页")
    assert "ocr_page_truncated" in result.warnings
    assert result.usage == {"input_tokens": 120, "output_tokens": 340}


def test_clean_deepseek_ocr_text_strips_fullwidth_and_ascii_grounding_tags():
    raw = (
        "<｜ref｜>title<｜/ref｜><｜box｜>[[75,65,754,93]]<｜/box｜> 机器学习讲义：梯度下降法\n"
        "<｜ref｜>list<｜/ref｜><｜box｜>[[75,158,937,244]]<｜/box｜>\n"
        "<｜ref｜>text<｜/ref｜><｜box｜>[[74,158,933,212]]<｜/box｜> 学习率过小会导致收敛极慢。\n"
        "<|ref|>equation<|/ref|><|box|>[[100,222,381,244]]<|/box|> θ_{t+1} = θ_t - η∇L(θ_t)\n"
    )
    cleaned = clean_deepseek_ocr_text(raw)
    assert "<｜ref｜>" not in cleaned
    assert "<｜box｜>" not in cleaned
    assert "<|ref|>" not in cleaned
    assert cleaned.startswith("## 机器学习讲义：梯度下降法")
    assert "学习率过小会导致收敛极慢。" in cleaned
    assert "θ_{t+1} = θ_t - η∇L(θ_t)" in cleaned


def test_recognize_bytes_local_validation_and_cancel_without_network(monkeypatch, tmp_path):
    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / ".home"))
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    calls = _install_fake_httpx(monkeypatch, lambda _call: _FakeResponse(200, json_data={"pages": []}))

    # Unsupported format
    with pytest.raises(OCRError) as exc:
        recognize_bytes_with_deepseek_ocr("archive.zip", b"PK\x03\x04", config=_deepseek_config())
    assert exc.value.code == "ocr_unsupported_format"

    # Oversized (>100 MiB)
    with pytest.raises(OCRError) as exc:
        recognize_bytes_with_deepseek_ocr(
            "huge.pdf",
            b"0" * (MAX_OCR_FILE_BYTES + 1),
            config=_deepseek_config(),
        )
    assert exc.value.code == "ocr_file_too_large"

    # Missing API key
    with pytest.raises(OCRError) as exc:
        recognize_bytes_with_deepseek_ocr("scan.pdf", _minimal_blank_pdf_bytes(), config={"llm": {"providers": {}}})
    assert exc.value.code == "ocr_not_configured"

    # Pre-cancelled token
    token = CancelToken()
    token.cancel("user_cancelled")
    with pytest.raises(RunCancelled):
        recognize_bytes_with_deepseek_ocr(
            "scan.pdf",
            _minimal_blank_pdf_bytes(),
            config=_deepseek_config(),
            cancel_token=token,
        )

    assert calls == []


@pytest.mark.parametrize(
    ("outcome", "expected_code"),
    [
        (_FakeResponse(401, text="unauthorized"), "ocr_auth_failed"),
        (_FakeResponse(413, text="too large"), "ocr_file_too_large"),
        (_FakeResponse(429, text="rate limit"), "ocr_rate_limited"),
        (_FakeResponse(500, text="server error"), "ocr_provider_error"),
        (httpx.ReadTimeout("timed out"), "ocr_timeout"),
        (httpx.ConnectError("connection refused"), "ocr_provider_error"),
    ],
)
def test_recognize_bytes_maps_http_and_transport_errors(monkeypatch, tmp_path, outcome, expected_code):
    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / ".home"))
    secret = "sk-never-in-error-message-777"

    def _handler(_call):
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    _install_fake_httpx(monkeypatch, _handler)

    with pytest.raises(OCRError) as exc:
        recognize_bytes_with_deepseek_ocr(
            "scan.pdf",
            _minimal_blank_pdf_bytes(),
            config=_deepseek_config(api_key=secret),
        )
    assert exc.value.code == expected_code
    assert secret not in exc.value.message


# ── KBService on-demand OCR tests ──────────────────────────────────────────


def test_kb_service_ocr_requires_explicit_confirmation(monkeypatch, tmp_path):
    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / ".home"))
    doc_id, _ = _seed_pdf_document(tmp_path)
    calls = _install_fake_httpx(monkeypatch, lambda _call: _FakeResponse(200, json_data={"pages": []}))

    try:
        res = KBService(str(tmp_path)).run_document_ocr(
            doc_id,
            confirmed=False,
            config=_deepseek_config(),
        )
        assert res["ok"] is False
        assert res["code"] == "ocr_confirmation_required"
        assert calls == []
    finally:
        clear_retrieval_cache(str(tmp_path))


def test_kb_service_ocr_indexes_scanned_pdf_and_survives_incremental_sync(monkeypatch, tmp_path):
    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / ".home"))
    (tmp_path / "BOBODAN_LIBRARY.yaml").write_text("name: TestLib\nversion: 1\n", encoding="utf-8")
    pdf_path = tmp_path / "scanned_bayes.pdf"
    original_bytes = _minimal_blank_pdf_bytes()
    pdf_path.write_bytes(original_bytes)

    svc = KBService(str(tmp_path))
    try:
        # Initial sync registers scanned PDF with zero chunks and extraction_status="empty"
        sync_res = svc.sync(vault_path=str(tmp_path), course_dir=str(tmp_path), mode="incremental", config={})
        assert sync_res["ok"] is True

        docs = svc.list_documents(collection="material")["documents"]
        scanned_doc = next(d for d in docs if d["source"].endswith("scanned_bayes.pdf"))
        assert scanned_doc["chunk_count"] == 0
        assert scanned_doc["extraction_status"] == "empty"
        assert scanned_doc["ocr_supported"] is True

        calls = _install_fake_httpx(
            monkeypatch,
            lambda _call: _FakeResponse(
                200,
                json_data={
                    "id": "ocr-bayes-1",
                    "object": "ocr.result",
                    "purpose": "rich_layout_recognition",
                    "page_count": 2,
                    "pages": [
                        {"index": 0, "text": "# 贝叶斯定理\n\n后验概率等于先验概率与似然函数的归一化乘积。", "finish_reason": "stop"},
                        {"index": 1, "text": "# 全概率公式\n\n样本空间的完备事件组可将复杂事件拆解求和。", "finish_reason": "stop"},
                    ],
                    "usage": {"input_tokens": 200, "output_tokens": 180},
                },
            ),
        )

        ocr_res = svc.run_document_ocr(
            scanned_doc["document_id"],
            confirmed=True,
            config=_deepseek_config(),
        )
        assert len(calls) == 1
        assert ocr_res["ok"] is True
        assert ocr_res["document"]["extraction_parser"] == "deepseek_ocr"
        assert ocr_res["document"]["extraction_status"] == "complete"
        assert ocr_res["document"]["chunk_count"] >= 2
        assert ocr_res["ocr"]["page_count"] == 2
        assert len(ocr_res["sections"]) >= 2
        assert ocr_res["sections"][0]["page_start"] == 1

        # Original PDF file on disk must remain strictly unmodified
        assert pdf_path.read_bytes() == original_bytes

        # Immediately searchable via KBService.search()
        search_res = svc.search("贝叶斯定理", config={})
        assert search_res["ok"] is True
        assert any("后验概率" in item["text"] for item in search_res["results"])

        # Subsequent incremental sync preserves OCR chunks (does NOT wipe back to 0)
        sync_after = svc.sync(vault_path=str(tmp_path), course_dir=str(tmp_path), mode="incremental", config={})
        assert sync_after["ok"] is True
        detail_after = svc.get_document(scanned_doc["document_id"])
        assert detail_after["ok"] is True
        assert detail_after["document"]["extraction_parser"] == "deepseek_ocr"
        assert len(detail_after["sections"]) >= 2
    finally:
        clear_retrieval_cache(str(tmp_path))


def test_kb_service_ocr_preserves_native_text_on_partial_pdf(monkeypatch, tmp_path):
    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / ".home"))
    doc_id, _ = _seed_pdf_document(
        tmp_path,
        filename="mixed.pdf",
        extraction_status="partial",
        chunks=[{"id": "native-p1", "page_start": 1, "text": "第一页原生可选文字：线性代数矩阵秩。"}],
    )
    _install_fake_httpx(
        monkeypatch,
        lambda _call: _FakeResponse(
            200,
            json_data={
                "id": "ocr-mixed-1",
                "page_count": 2,
                "pages": [
                    {"index": 0, "text": "", "finish_reason": "stop"},
                    {"index": 1, "text": "第二页扫描图公式：奇异值分解 SVD。", "finish_reason": "stop"},
                ],
            },
        ),
    )

    try:
        res = KBService(str(tmp_path)).run_document_ocr(
            doc_id,
            confirmed=True,
            config=_deepseek_config(),
        )
        assert res["ok"] is True
        combined = "\n".join(sec["text"] for sec in res["sections"])
        assert "线性代数矩阵秩" in combined
        assert "奇异值分解 SVD" in combined
        assert res["document"]["extraction_status"] == "complete"
    finally:
        clear_retrieval_cache(str(tmp_path))


def test_kb_service_ocr_rollback_safe_on_error_empty_and_cancel(monkeypatch, tmp_path):
    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / ".home"))
    doc_id, _ = _seed_pdf_document(
        tmp_path,
        filename="keep_existing.pdf",
        extraction_status="partial",
        chunks=[{"id": "orig-p1", "page_start": 1, "text": "原有第一页内容不可丢失。"}],
    )
    svc = KBService(str(tmp_path))
    try:
        # 1. Timeout failure leaves existing index intact
        def _timeout(_call):
            raise httpx.ReadTimeout("timeout")

        _install_fake_httpx(monkeypatch, _timeout)
        err_res = svc.run_document_ocr(doc_id, confirmed=True, config=_deepseek_config())
        assert err_res["ok"] is False
        assert err_res["code"] == "ocr_timeout"

        # 2. Empty OCR result on a doc with no fallback pages leaves existing index intact
        doc_empty_id, _ = _seed_pdf_document(tmp_path, filename="all_blank.pdf", extraction_status="empty")
        _install_fake_httpx(
            monkeypatch,
            lambda _call: _FakeResponse(
                200,
                json_data={"id": "ocr-empty", "page_count": 1, "pages": [{"index": 0, "text": "   "}]},
            ),
        )
        empty_res = svc.run_document_ocr(doc_empty_id, confirmed=True, config=_deepseek_config())
        assert empty_res["ok"] is False
        assert empty_res["code"] == "ocr_empty_result"

        # 3. Cancelled token leaves existing index intact
        token = CancelToken()
        token.cancel("user")
        cancel_res = svc.run_document_ocr(doc_id, confirmed=True, config=_deepseek_config(), cancel_token=token)
        assert cancel_res["ok"] is False
        assert cancel_res["code"] == "ocr_cancelled"

        detail = svc.get_document(doc_id)
        assert detail["ok"] is True
        assert detail["document"]["extraction_status"] == "partial"
        assert len(detail["sections"]) == 1
        assert "原有第一页内容不可丢失" in detail["sections"][0]["text"]
    finally:
        clear_retrieval_cache(str(tmp_path))


# ── Chat attachment OCR & FastAPI route tests ──────────────────────────────


def test_chat_attachment_ocr_requires_confirmation_and_extracts_image(monkeypatch, tmp_path):
    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / ".home"))
    calls = _install_fake_httpx(
        monkeypatch,
        lambda _call: _FakeResponse(
            200,
            json_data={
                "id": "ocr-img-1",
                "page_count": 1,
                "pages": [{"index": 0, "text": "黑板板书：∫ e^x dx = e^x + C", "finish_reason": "stop"}],
            },
        ),
    )

    denied = ocr_chat_attachment("board.png", b"\x89PNG\r\n\x1a\nfake", "image/png", confirmed=False, config=_deepseek_config())
    assert denied["ok"] is False
    assert denied["code"] == "ocr_confirmation_required"
    assert calls == []

    allowed = ocr_chat_attachment("board.png", b"\x89PNG\r\n\x1a\nfake", "image/png", confirmed=True, config=_deepseek_config())
    assert allowed["ok"] is True
    assert len(calls) == 1
    att = allowed["attachment"]
    assert att["ocr_method"] == "deepseek_ocr"
    assert "e^x + C" in att["text"]


def test_web_ocr_routes_confirmation_gate_and_success(monkeypatch, tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from web.backend.app import create_app
    from web.backend.deps import reset_dependency_caches

    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        """
llm:
  default_provider: deepseek
  providers:
    deepseek:
      type: deepseek
      api_key_env: DEEPSEEK_API_KEY
      base_url: https://api.deepseek.com/v1
      model: deepseek-chat
mcp:
  enabled: false
""".strip(),
        encoding="utf-8",
    )
    monkeypatch.setenv("BOBODAN_CONFIG", str(config_path))
    monkeypatch.setenv("BOBODAN_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / ".bobodan-home"))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-route-secret-123")
    reset_dependency_caches()

    doc_id, _ = _seed_pdf_document(tmp_path, filename="route_scan.pdf", extraction_status="empty")
    _install_fake_httpx(
        monkeypatch,
        lambda _call: _FakeResponse(
            200,
            json_data={
                "id": "ocr-route-1",
                "page_count": 1,
                "pages": [{"index": 0, "text": "# 梯度下降\n\n沿负梯度方向迭代更新参数。", "finish_reason": "stop"}],
                "usage": {"input_tokens": 50, "output_tokens": 60},
            },
        ),
    )

    try:
        client = TestClient(create_app())

        # 1. Status endpoint reports available=True and never leaks secret
        status_resp = client.get("/api/kb/ocr/status")
        assert status_resp.status_code == 200
        status_body = status_resp.json()
        assert status_body["available"] is True
        assert status_body["endpoint_host"] == "api.deepseek.com"
        assert "sk-route-secret-123" not in status_resp.text

        # 2. Unconfirmed document OCR is rejected with 409
        unconfirmed = client.post(f"/api/kb/documents/{doc_id}/ocr", json={"confirmed": False})
        assert unconfirmed.status_code == 409
        assert unconfirmed.json()["error"]["code"] == "ocr_confirmation_required"

        # 3. Confirmed document OCR succeeds and returns updated document & sections
        confirmed = client.post(f"/api/kb/documents/{doc_id}/ocr", json={"confirmed": True})
        assert confirmed.status_code == 200
        payload = confirmed.json()
        assert payload["document"]["extraction_parser"] == "deepseek_ocr"
        assert payload["document"]["extraction_status"] == "complete"
        assert any("负梯度方向" in s["text"] for s in payload["sections"])

        # 4. Chat attachment OCR enforces confirmation gate too
        att_denied = client.post(
            "/api/chat/attachments/ocr",
            data={"confirmed": "false"},
            files={"file": ("formula.png", b"\x89PNG\r\n\x1a\nfake", "image/png")},
        )
        assert att_denied.status_code == 409
        assert att_denied.json()["error"]["code"] == "ocr_confirmation_required"

        att_ok = client.post(
            "/api/chat/attachments/ocr",
            data={"confirmed": "true"},
            files={"file": ("formula.png", b"\x89PNG\r\n\x1a\nfake", "image/png")},
        )
        assert att_ok.status_code == 200
        assert "负梯度方向" in att_ok.json()["attachment"]["text"]
    finally:
        clear_retrieval_cache(str(tmp_path))
        reset_dependency_caches()
