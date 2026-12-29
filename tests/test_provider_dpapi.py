"""Regression tests for Windows DPAPI provider secret encryption and pooled OpenAICompatibleProvider HTTP client."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import pytest

from providers import catalog
from providers.errors import ProviderConnectionError
from providers.openai_compat import OpenAICompatibleProvider


def test_dpapi_encrypts_all_three_secret_fields_on_windows(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("BOBODAN_HOME", str(home))

    catalog.upsert_provider(
        "deepseek",
        {
            "type": "deepseek",
            "base_url": "https://api.deepseek.com/v1",
            "api_key": "sk-provider-secret-abc",
            "model_default": "deepseek-chat",
        },
    )
    catalog.save_embedding_config(
        {
            "mode": "custom",
            "preset": "siliconflow",
            "base_url": "https://api.siliconflow.cn/v1",
            "model": "BAAI/bge-m3",
            "api_key": "sk-embedding-secret-xyz",
            "dim": 1024,
        }
    )

    raw_text = Path(catalog.catalog_path()).read_text(encoding="utf-8")
    raw_json = json.loads(raw_text)

    if sys.platform == "win32":
        assert "sk-provider-secret-abc" not in raw_text
        assert "sk-embedding-secret-xyz" not in raw_text
        assert raw_json["providers"]["deepseek"]["api_key"].startswith("dpapi:")
        assert raw_json["embedding"]["api_key"].startswith("dpapi:")
        assert raw_json["embedding"]["saved_custom"]["api_key"].startswith("dpapi:")

    # Decryption is transparent on load.
    loaded = catalog.load_catalog()
    assert loaded["providers"]["deepseek"]["api_key"] == "sk-provider-secret-abc"
    assert loaded["embedding"]["api_key"] == "sk-embedding-secret-xyz"
    assert loaded["embedding"]["saved_custom"]["api_key"] == "sk-embedding-secret-xyz"
    assert catalog.resolve_api_key(loaded["providers"]["deepseek"]) == "sk-provider-secret-abc"


def test_plaintext_provider_json_is_readable_and_migrates_to_dpapi_on_save(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir(parents=True)
    monkeypatch.setenv("BOBODAN_HOME", str(home))

    legacy = {
        "version": 1,
        "providers": {
            "deepseek": {
                "auth_type": "api-key",
                "type": "deepseek",
                "provider_name": "deepseek",
                "preset": "deepseek",
                "base_url": "https://api.deepseek.com/v1",
                "api_key": "sk-legacy-plain",
                "api_key_env": "DEEPSEEK_API_KEY",
                "model_default": "deepseek-chat",
                "models": [{"id": "deepseek-chat", "name": "DeepSeek Chat"}],
            }
        },
        "embedding": {
            "mode": "custom",
            "provider_name": "",
            "preset": "siliconflow",
            "base_url": "https://api.siliconflow.cn/v1",
            "model": "BAAI/bge-m3",
            "api_key": "sk-legacy-embed",
            "dim": 1024,
            "ollama_url": "http://localhost:11434",
            "ollama_model": "qwen3-embedding:0.6b",
            "saved_custom": {
                "preset": "siliconflow",
                "base_url": "https://api.siliconflow.cn/v1",
                "model": "BAAI/bge-m3",
                "api_key": "sk-legacy-saved-custom",
                "dim": 1024,
            },
        },
    }
    Path(catalog.catalog_path()).write_text(json.dumps(legacy), encoding="utf-8")

    # Reading legacy plaintext works seamlessly.
    loaded = catalog.load_catalog()
    assert loaded["providers"]["deepseek"]["api_key"] == "sk-legacy-plain"
    assert loaded["embedding"]["api_key"] == "sk-legacy-embed"
    assert loaded["embedding"]["saved_custom"]["api_key"] == "sk-legacy-saved-custom"

    # Any subsequent save transparently migrates ALL secrets to DPAPI on Windows.
    catalog.upsert_provider("kimi", {"preset": "kimi", "api_key": "sk-kimi-new"})
    raw_text = Path(catalog.catalog_path()).read_text(encoding="utf-8")
    if sys.platform == "win32":
        for plain in ("sk-legacy-plain", "sk-legacy-embed", "sk-legacy-saved-custom", "sk-kimi-new"):
            assert plain not in raw_text
    after = catalog.load_catalog()
    assert after["providers"]["deepseek"]["api_key"] == "sk-legacy-plain"
    assert after["embedding"]["api_key"] == "sk-legacy-embed"
    assert after["embedding"]["saved_custom"]["api_key"] == "sk-legacy-saved-custom"
    assert after["providers"]["kimi"]["api_key"] == "sk-kimi-new"


def test_dpapi_graceful_fallback_on_non_windows_and_corrupted_blob(tmp_path, monkeypatch):
    monkeypatch.setattr(catalog, "_dpapi_available", lambda: False)
    assert catalog.encrypt_secret("sk-plain") == "sk-plain"
    assert catalog.decrypt_secret("sk-plain") == "sk-plain"
    # Corrupted or foreign DPAPI ciphertext never leaks raw "dpapi:..." as an API key.
    assert catalog.decrypt_secret("dpapi:not-valid-base64!!!") == ""

    # Never persist literal "********" sentinel as a new key.
    home = tmp_path / "home"
    monkeypatch.setenv("BOBODAN_HOME", str(home))
    catalog.upsert_provider("brand-new", {"base_url": "https://example.com/v1", "api_key": "********"})
    assert catalog.load_catalog()["providers"]["brand-new"]["api_key"] == ""


def test_openai_compat_reuses_pooled_httpx_client_and_closes_cleanly(monkeypatch):
    created: list[dict] = []

    class RecordingClient:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.closed = False
            self.calls = 0
            created.append(kwargs)

        @property
        def is_closed(self) -> bool:
            return self.closed

        def post(self, url, headers=None, json=None):
            self.calls += 1
            return httpx.Response(
                200,
                json={
                    "id": f"req-{self.calls}",
                    "choices": [{"message": {"content": f"ok-{self.calls}"}, "finish_reason": "stop"}],
                },
                request=httpx.Request("POST", f"https://api.example.com/v1{url}"),
            )

        def close(self):
            self.closed = True

    monkeypatch.setattr("providers.openai_compat.httpx.Client", RecordingClient)
    provider = OpenAICompatibleProvider(
        api_key="sk-test",
        model="gpt-4o",
        base_url="https://api.example.com/v1",
        provider_name="test",
    )

    r1 = provider.complete([{"role": "user", "content": "1"}])
    r2 = provider.complete([{"role": "user", "content": "2"}])
    assert r1.content == "ok-1"
    assert r2.content == "ok-2"
    # Same pooled client reused across both requests!
    assert len(created) == 1
    assert created[0].get("trust_env") is True

    client_ref = provider._client
    provider.close()
    assert client_ref.closed is True

    # Loopback local server disables env proxy so Clash/v2rayN won't intercept local Ollama.
    local_provider = OpenAICompatibleProvider(
        api_key="",
        model="qwen2.5:7b",
        base_url="http://127.0.0.1:11434/v1",
        provider_name="ollama",
    )
    local_provider.complete([{"role": "user", "content": "hi"}])
    assert len(created) == 2
    assert created[1].get("trust_env") is False
    local_provider.close()


def test_openai_compat_surfaces_actionable_error_when_socksio_missing(monkeypatch):
    def boom(**kwargs):
        raise ImportError("Using SOCKS proxy, but the 'socksio' package is not installed.")

    monkeypatch.setattr("providers.openai_compat.httpx.Client", boom)
    provider = OpenAICompatibleProvider(
        api_key="sk-test",
        model="gpt-4o",
        base_url="https://api.example.com/v1",
        provider_name="test",
    )
    with pytest.raises(ProviderConnectionError, match="socksio"):
        provider.complete([{"role": "user", "content": "hi"}])
