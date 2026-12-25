"""Regression tests for Alma Batch 1 backend pitfall fixes (PM-239, PM-004, PM-288)."""

from __future__ import annotations

import json
import httpx
import pytest

from providers.errors import ProviderError
from providers.openai_compat import OpenAICompatibleProvider
from service.library_service import LibraryService


def _make_provider(_handler=None, *, max_retries: int = 2) -> OpenAICompatibleProvider:
    return OpenAICompatibleProvider(
        provider_name="gateway-test",
        api_key="sk-test",
        base_url="https://mock.invalid/v1",
        model="gpt-4o",
        max_retries=max_retries,
    )


def test_complete_folds_forced_sse_response_from_gateway(monkeypatch):
    """Alma PM-239: proxies that ignore stream=false and return text/event-stream must not fail."""
    sse_body = "\n".join([
        'data: {"choices":[{"delta":{"content":"拉格朗日"}}]}',
        'data: {"choices":[{"delta":{"content":"中值定理"}}]}',
        'data: {"choices":[{"delta":{},"finish_reason":"stop"}],"usage":{"prompt_tokens":10,"completion_tokens":4,"total_tokens":14}}',
        "data: [DONE]",
    ])

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, headers=None, json=None):
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream; charset=utf-8"},
                text=sse_body,
            )

    monkeypatch.setattr("providers.openai_compat.httpx.Client", FakeClient)
    provider = _make_provider(None)
    result = provider.complete([{"role": "user", "content": "hi"}])
    assert result.content == "拉格朗日中值定理"
    assert result.finish_reason == "stop"
    assert result.usage is not None
    assert result.usage.get("total_tokens") == 14


def test_complete_stream_raises_explicit_error_on_empty_200_done_stream(monkeypatch):
    """Alma PM-004: HTTP 200 with zero content/tool_calls must raise ProviderError instead of finishing blank."""
    calls = {"count": 0}

    class EmptyStreamResponse:
        status_code = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def iter_lines(self):
            yield "data: [DONE]"

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def stream(self, method, url, headers=None, json=None):
            calls["count"] += 1
            return EmptyStreamResponse()

    monkeypatch.setattr("providers.openai_compat.httpx.Client", FakeClient)
    monkeypatch.setattr("providers.openai_compat._retry_pause", lambda *a, **k: None)
    provider = _make_provider(None, max_retries=2)

    with pytest.raises(ProviderError, match="空流响应"):
        list(provider.complete_stream([{"role": "user", "content": "hi"}]))
    # Retried once because nothing had been yielded yet (started == False)
    assert calls["count"] == 2


def test_complete_stream_yields_normal_text_without_false_empty_error(monkeypatch):
    class NormalStreamResponse:
        status_code = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def iter_lines(self):
            yield f'data: {json.dumps({"choices": [{"delta": {"content": "你好"}}]})}'
            yield "data: [DONE]"

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def stream(self, method, url, headers=None, json=None):
            return NormalStreamResponse()

    monkeypatch.setattr("providers.openai_compat.httpx.Client", FakeClient)
    provider = _make_provider(None, max_retries=1)
    chunks = list(provider.complete_stream([{"role": "user", "content": "hi"}]))
    assert "".join(c.content_delta for c in chunks) == "你好"


def test_library_preview_migration_skips_node_modules_and_venv(tmp_path):
    """Alma PM-288: preview_migration must prune heavy dependency directories instead of recursing."""
    lib_dir = tmp_path / "repo_folder"
    (lib_dir / "notes").mkdir(parents=True)
    (lib_dir / "notes" / "ch1.md").write_text("# Chapter 1", encoding="utf-8")
    (lib_dir / "node_modules" / "pkg").mkdir(parents=True)
    (lib_dir / "node_modules" / "pkg" / "README.md").write_text("# ignored", encoding="utf-8")
    (lib_dir / ".venv" / "lib").mkdir(parents=True)
    (lib_dir / ".venv" / "lib" / "doc.md").write_text("# ignored", encoding="utf-8")

    svc = LibraryService(home=str(tmp_path / "home"))
    preview = svc.preview_migration(str(lib_dir))
    assert preview["material_count"] == 1
    assert preview["legacy_source_count"] == 1
    assert preview["scan_truncated"] is False
