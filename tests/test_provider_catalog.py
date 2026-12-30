"""P5G.4: provider catalog — migration, key fallback, presets, CRUD, model fetch."""

import json
import os
import sys

import pytest

from providers import catalog
from providers.factory import ProviderFactory
from service.agent_service import AgentService


def _write_config(tmp_path, text):
    path = tmp_path / "config.yaml"
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_migrates_legacy_config_once(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("BOBODAN_HOME", str(home))
    config_path = _write_config(
        tmp_path,
        """
llm:
  default_provider: deepseek
  providers:
    deepseek:
      type: deepseek
      api_key_env: TEST_KEY
      model: test-model
""",
    )
    os.environ["TEST_KEY"] = "test-key"

    config = ProviderFactory.load_config(config_path)
    assert config["llm"]["default_provider"] == "deepseek"
    assert "deepseek" in config["llm"]["providers"]

    # 文件已写盘，且后续加载不再重复迁移
    assert (home / "provider.json").is_file()
    mtime = (home / "provider.json").stat().st_mtime
    ProviderFactory.load_config(config_path)
    assert (home / "provider.json").stat().st_mtime == mtime


def test_key_falls_back_to_env(monkeypatch, tmp_path):
    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FALLBACK_KEY", "env-value")
    assert catalog.resolve_api_key({"api_key": "", "api_key_env": "FALLBACK_KEY"}) == "env-value"
    assert catalog.resolve_api_key({"api_key": "direct", "api_key_env": "FALLBACK_KEY"}) == "direct"
    assert catalog.resolve_api_key({"api_key": "", "api_key_env": ""}) == ""


def test_presets_fill_fresh_install(tmp_path, monkeypatch):
    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / "home"))
    config = ProviderFactory.load_config(_write_config(tmp_path, "llm: {}\n"))
    providers = config["llm"]["providers"]
    assert "deepseek" in providers and "ollama" in providers
    # 全新安装不写文件（模板只在内存）
    assert not (tmp_path / "home" / "provider.json").exists()


def test_upsert_creates_file_and_delete_hides_preset(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("BOBODAN_HOME", str(home))
    ProviderFactory.load_config(_write_config(tmp_path, "llm: {}\n"))

    catalog.upsert_provider("ollama", {
        "type": "openai_compatible",
        "provider_name": "ollama",
        "base_url": "http://localhost:11434/v1",
        "api_key": "",
        "model_default": "qwen2.5",
        "models": [{"id": "qwen2.5", "name": "Qwen 2.5"}],
    })
    assert (home / "provider.json").is_file()

    # 文件存在后以文件为准：删除模板不复活
    assert catalog.delete_provider("ollama") is True
    assert catalog.delete_provider("unknown") is False
    config = ProviderFactory.load_config(_write_config(tmp_path, "llm: {}\n"))
    assert "ollama" not in config["llm"]["providers"]


def test_upsert_keeps_existing_key_when_blank(tmp_path, monkeypatch):
    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / "home"))
    ProviderFactory.load_config(_write_config(tmp_path, "llm: {}\n"))
    catalog.upsert_provider("deepseek", {
        "type": "deepseek",
        "base_url": "https://api.deepseek.com/v1",
        "api_key": "sk-secret",
        "models": [{"id": "deepseek-chat", "name": "DeepSeek Chat"}],
        "model_default": "deepseek-chat",
    })
    # 编辑时 api_key 为空 → 保留原 key
    catalog.upsert_provider("deepseek", {
        "type": "deepseek",
        "base_url": "https://api.deepseek.com/v1",
        "api_key": "",
        "models": [{"id": "deepseek-chat", "name": "DeepSeek Chat"}],
        "model_default": "deepseek-chat",
    })
    saved_raw = json.loads((tmp_path / "home" / "provider.json").read_text(encoding="utf-8"))
    if sys.platform == "win32":
        assert saved_raw["providers"]["deepseek"]["api_key"].startswith("dpapi:")
    assert catalog.load_catalog()["providers"]["deepseek"]["api_key"] == "sk-secret"


def test_list_providers_exposes_models_and_default(monkeypatch, tmp_path):
    home = tmp_path / "home"
    monkeypatch.setenv("BOBODAN_HOME", str(home))
    catalog.upsert_provider("mine", {
        "type": "openai_compatible",
        "provider_name": "mine",
        "base_url": "https://example.com/v1",
        "api_key": "sk-abc",
        "model_default": "m1",
        "models": [{"id": "m1", "name": "M1"}, {"id": "m2", "name": "M2"}],
    })
    config = ProviderFactory.load_config(_write_config(tmp_path, "llm:\n  default_provider: mine\n"))
    result = AgentService.list_providers(config)
    entry = next(item for item in result["providers"] if item["name"] == "mine")
    assert entry["model"] == "m1"
    assert entry["models"] == [{"id": "m1", "name": "M1"}, {"id": "m2", "name": "M2"}]
    assert entry["configured"] is True
    assert entry["is_default"] is True


def test_factory_create_overrides_model(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    provider = ProviderFactory.create(
        {"type": "openai", "api_key_env": "OPENAI_API_KEY", "model": "gpt-4", "base_url": "https://api.openai.com/v1"},
        {},
        model="gpt-4o",
    )
    assert provider.model == "gpt-4o"


def test_fetch_models_parses_openai_payload(monkeypatch, tmp_path):
    import httpx

    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / "home"))

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"object": "list", "data": [{"id": "b-model"}, {"id": "a-model"}]}

    monkeypatch.setattr(httpx, "get", lambda url, headers=None, timeout=10: FakeResponse())
    from web.backend.routers import settings

    result = settings.fetch_provider_models.__wrapped__ if hasattr(settings.fetch_provider_models, "__wrapped__") else settings.fetch_provider_models
    # 直接调用路由函数（绕过 FastAPI 层）
    from web.backend.routers.settings import ProviderFetchModelsRequest

    response = settings.fetch_provider_models(ProviderFetchModelsRequest(base_url="https://example.com/v1", api_key="k"))
    assert response["ok"] is True
    assert [m["id"] for m in response["models"]] == ["a-model", "b-model"]


def test_fetch_models_ollama_payload(monkeypatch, tmp_path):
    import httpx

    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / "home"))

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"models": [{"name": "qwen2.5:7b"}]}

    monkeypatch.setattr(httpx, "get", lambda url, headers=None, timeout=10: FakeResponse())
    from web.backend.routers.settings import ProviderFetchModelsRequest, fetch_provider_models

    response = fetch_provider_models(ProviderFetchModelsRequest(base_url="http://localhost:11434/v1"))
    assert [m["id"] for m in response["models"]] == ["qwen2.5:7b"]


def test_fetch_models_parses_common_model_id_fields_and_deduplicates(monkeypatch, tmp_path):
    import httpx

    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / "home"))

    def get(url, headers=None, timeout=10):
        assert url == "https://example.com/v1/models"
        return httpx.Response(200, json={"data": [
            {"model": "model-b"},
            {"model_id": "model-a"},
            {"id": "model-b", "name": "Model B"},
        ]}, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", get)
    from web.backend.routers.settings import ProviderFetchModelsRequest, fetch_provider_models

    response = fetch_provider_models(ProviderFetchModelsRequest(base_url="https://example.com/v1/", api_key="k"))
    assert response["models"] == [
        {"id": "model-a", "name": "model-a"},
        {"id": "model-b", "name": "Model B"},
    ]


@pytest.mark.parametrize(
    ("payload", "expected_code"),
    [
        ({"object": "list", "data": []}, "fetch_models_empty"),
        ({"items": [{"label": "unknown shape"}]}, "fetch_models_unsupported_format"),
        ({"data": [{"label": "missing model id"}]}, "fetch_models_unsupported_format"),
    ],
)
def test_fetch_models_rejects_empty_or_unrecognized_payload(monkeypatch, tmp_path, payload, expected_code):
    import httpx

    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(httpx, "get", lambda url, headers=None, timeout=10: httpx.Response(
        200, json=payload, request=httpx.Request("GET", url),
    ))
    from web.backend.errors import APIError
    from web.backend.routers.settings import ProviderFetchModelsRequest, fetch_provider_models

    with pytest.raises(APIError) as exc_info:
        fetch_provider_models(ProviderFetchModelsRequest(base_url="https://example.com/v1"))
    assert exc_info.value.code == expected_code


@pytest.mark.parametrize(
    ("status_code", "expected_code"),
    [(404, "fetch_models_endpoint_unsupported"), (405, "fetch_models_endpoint_unsupported"), (429, "fetch_models_rate_limited")],
)
def test_fetch_models_explains_endpoint_and_rate_limit_failures(monkeypatch, tmp_path, status_code, expected_code):
    import httpx

    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / "home"))

    def get(url, headers=None, timeout=10):
        request = httpx.Request("GET", url)
        response = httpx.Response(status_code, request=request)
        response.raise_for_status()
        return response

    monkeypatch.setattr(httpx, "get", get)
    from web.backend.errors import APIError
    from web.backend.routers.settings import ProviderFetchModelsRequest, fetch_provider_models

    with pytest.raises(APIError) as exc_info:
        fetch_provider_models(ProviderFetchModelsRequest(base_url="https://example.com/v1"))
    assert exc_info.value.code == expected_code


def test_fetch_models_classifies_non_json_response_as_unsupported_format(monkeypatch, tmp_path):
    import httpx

    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(httpx, "get", lambda url, headers=None, timeout=10: httpx.Response(
        200, text="<html><body>Not an API endpoint</body></html>", request=httpx.Request("GET", url),
    ))
    from web.backend.errors import APIError
    from web.backend.routers.settings import ProviderFetchModelsRequest, fetch_provider_models

    with pytest.raises(APIError) as exc_info:
        fetch_provider_models(ProviderFetchModelsRequest(base_url="https://example.com"))
    assert exc_info.value.code == "fetch_models_unsupported_format"


def test_fetch_models_reuses_stored_api_key_only_for_same_origin(monkeypatch, tmp_path):
    import httpx
    from providers.catalog import upsert_provider
    from web.backend.routers.settings import ProviderFetchModelsRequest, fetch_provider_models

    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / "home"))
    upsert_provider("custom-keyed", {
        "base_url": "https://api.example.com/v1",
        "api_key": "sk-stored-secret-key",
        "model_default": "m1",
    })

    seen_headers: list[dict] = []

    def fake_get(url, headers=None, timeout=10):
        seen_headers.append(dict(headers or {}))
        return httpx.Response(200, json={"data": [{"id": "m1"}]}, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", fake_get)

    # Same origin with blank api_key -> reuses stored key
    res = fetch_provider_models(ProviderFetchModelsRequest(
        base_url="https://api.example.com/v1", api_key=None, provider_name="custom-keyed",
    ))
    assert [m["id"] for m in res["models"]] == ["m1"]
    assert seen_headers[-1].get("Authorization") == "Bearer sk-stored-secret-key"

    # Different host -> MUST NOT forward stored key
    fetch_provider_models(ProviderFetchModelsRequest(
        base_url="https://evil.other.example/v1", api_key=None, provider_name="custom-keyed",
    ))
    assert "Authorization" not in seen_headers[-1]


def test_parse_provider_ref():
    from web.backend.deps import parse_provider_ref

    assert parse_provider_ref("deepseek::deepseek-chat") == ("deepseek", "deepseek-chat")
    assert parse_provider_ref("deepseek") == ("deepseek", None)
    assert parse_provider_ref("") == (None, None)
    assert parse_provider_ref(None) == (None, None)


def test_preference_validates_provider_ref(monkeypatch, tmp_path):
    home = tmp_path / "home"
    monkeypatch.setenv("BOBODAN_HOME", str(home))
    catalog.upsert_provider("mine", {
        "type": "openai_compatible",
        "provider_name": "mine",
        "base_url": "https://example.com/v1",
        "api_key": "sk-abc",
        "model_default": "m1",
        "models": [{"id": "m1", "name": "M1"}],
    })
    config = ProviderFactory.load_config(_write_config(tmp_path, "llm:\n  default_provider: mine\n"))
    from service.preference_service import PreferenceService

    service = PreferenceService("mine", [])
    # 合法 `provider::model` 引用通过
    result = service.patch(0, {"ai": {"default_provider": "mine::m1"}}, {"mine"}, set())
    assert result["ai"]["default_provider"] == "mine::m1"
    # 未知供应商被拒绝
    with pytest.raises(ValueError):
        service.patch(1, {"ai": {"default_provider": "nope::m1"}}, {"mine"}, set())


def test_list_providers_keyless_ollama_configured(monkeypatch, tmp_path):
    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / "home"))
    config_path = _write_config(tmp_path, "llm: {}\n")
    # 0-model keyless placeholder preset is NOT treated as configured.
    config = ProviderFactory.load_config(config_path)
    result = AgentService.list_providers(config)
    ollama = next(item for item in result["providers"] if item["name"] == "ollama")
    assert ollama["configured"] is False

    # Once at least one local model is configured, keyless Ollama IS configured without an API key.
    catalog.upsert_provider("ollama", {
        "type": "openai_compatible",
        "provider_name": "ollama",
        "preset": "ollama",
        "base_url": "http://localhost:11434/v1",
        "model_default": "qwen2.5:7b",
        "models": [{"id": "qwen2.5:7b", "name": "Qwen 2.5 7B"}],
        "auth_type": "none",
        "keyless": True,
    })
    configured_result = AgentService.list_providers(ProviderFactory.load_config(config_path))
    configured_ollama = next(item for item in configured_result["providers"] if item["name"] == "ollama")
    assert configured_ollama["configured"] is True


def test_session_model_name_roundtrip(tmp_path):
    from core.session import Session

    session = Session.new(str(tmp_path), max_messages=None)
    session.provider_name = "deepseek"
    session.model_name = "deepseek-chat"
    from service.agent_service import AgentService

    AgentService.save_session(session, str(tmp_path))
    loaded = AgentService.load_session(session.session_id, str(tmp_path))
    assert loaded["session"].provider_name == "deepseek"
    assert loaded["session"].model_name == "deepseek-chat"


def test_fetch_models_unauthorized(monkeypatch, tmp_path):
    import httpx

    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / "home"))
    from web.backend.errors import APIError
    from web.backend.routers.settings import ProviderFetchModelsRequest, fetch_provider_models

    class FakeResponse:
        status_code = 401

        def raise_for_status(self):
            raise httpx.HTTPStatusError("401", request=None, response=self)

    monkeypatch.setattr(httpx, "get", lambda url, headers=None, timeout=10: FakeResponse())
    with pytest.raises(APIError) as exc_info:
        fetch_provider_models(ProviderFetchModelsRequest(base_url="https://example.com/v1", api_key="bad"))
    assert exc_info.value.code == "fetch_models_unauthorized"


# --- 2026-10-17: 供应商目录扩容（参照 openhanako 的 provider 目录 + auth_type 语义）---


def test_builtin_presets_cover_cloud_and_local_providers():
    presets = catalog.BUILTIN_PRESETS
    assert len(presets) == 26
    for name in (
        "deepseek", "minimax", "openai", "anthropic", "gemini", "dashscope", "zhipu",
        "kimi", "kimi-coding", "volcengine", "mimo", "siliconflow", "openrouter", "xai",
        "fireworks", "mistral", "groq", "together", "nvidia", "stepfun", "hunyuan",
        "baichuan", "modelscope", "ollama", "lmstudio", "vllm",
    ):
        assert name in presets, name
    for name, preset in presets.items():
        assert preset["base_url"], name
        assert preset["provider_name"], name
        assert isinstance(preset.get("models"), list), name
        for model in preset["models"]:
            assert isinstance(model.get("context_window"), int) and model["context_window"] > 0, (name, model)


def test_builtin_presets_declare_openhanako_auth_types():
    presets = catalog.BUILTIN_PRESETS
    assert {preset["auth_type"] for preset in presets.values()} <= {"api-key", "optional", "none"}
    for name in ("ollama", "lmstudio", "vllm"):
        assert presets[name]["auth_type"] == "none", name
        assert presets[name].get("keyless") is True, name
    assert presets["deepseek"]["auth_type"] == "api-key"


def test_normalize_provider_infers_auth_type():
    assert catalog._normalize_provider("local", {"keyless": True})["auth_type"] == "none"
    assert catalog._normalize_provider("cloud", {"base_url": "https://x"})["auth_type"] == "api-key"
    assert catalog._normalize_provider("weird", {"auth_type": "magic"})["auth_type"] == "api-key"
    assert catalog._normalize_provider("opt", {"auth_type": "optional"})["auth_type"] == "optional"


def test_upsert_preset_inherits_keyless_and_auth_type(monkeypatch, tmp_path):
    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / "home"))
    catalog.upsert_provider("lmstudio", {"preset": "lmstudio", "base_url": "http://localhost:1234/v1"})
    saved = catalog.load_catalog()["providers"]["lmstudio"]
    assert saved["auth_type"] == "none"
    assert saved.get("keyless") is True


def test_upsert_explicit_api_key_overrides_preset_auth(monkeypatch, tmp_path):
    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / "home"))
    catalog.upsert_provider("kimi", {"preset": "kimi", "api_key": "sk-test"})
    saved = catalog.load_catalog()["providers"]["kimi"]
    assert saved["auth_type"] == "api-key"
    assert saved["api_key"] == "sk-test"


def test_provider_presets_endpoint_exposes_auth_metadata(monkeypatch, tmp_path):
    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / "home"))
    from web.backend.routers.settings import provider_presets

    payload = provider_presets()
    assert payload["ok"] is True
    by_name = {item["name"]: item for item in payload["presets"]}
    assert by_name["ollama"]["keyless"] is True
    assert by_name["ollama"]["auth_type"] == "none"
    assert by_name["kimi"]["model_default"] == "kimi-k2.6"
    assert by_name["deepseek"]["model_default"] == "deepseek-v4-flash"
    assert by_name["anthropic"]["model_default"] == "claude-sonnet-5"
    assert by_name["kimi-coding"]["model_default"] == "k3"
    assert by_name["siliconflow"]["supports_embedding"] is True
    assert by_name["deepseek"]["supports_embedding"] is False
    ds_models = {m["id"]: m for m in by_name["deepseek"]["models"]}
    assert ds_models["deepseek-v4-flash"]["context_window"] == 1_000_000


def test_classify_model_kind_covers_chat_embedding_and_rerank():
    assert catalog.classify_model_kind("BAAI/bge-m3") == "embedding"
    assert catalog.classify_model_kind("text-embedding-v4") == "embedding"
    assert catalog.classify_model_kind("qwen3-embedding:0.6b") == "embedding"
    assert catalog.classify_model_kind("nomic-embed-text") == "embedding"
    assert catalog.classify_model_kind("BAAI/bge-reranker-v2-m3") == "rerank"
    assert catalog.classify_model_kind("deepseek-chat") == "chat"
    assert catalog.classify_model_kind("glm-4-flash") == "chat"


def test_fetch_models_tags_embedding_and_rerank_while_preserving_chat_shape(monkeypatch, tmp_path):
    import httpx
    from web.backend.routers.settings import ProviderFetchModelsRequest, fetch_provider_models

    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(
        httpx,
        "get",
        lambda url, headers=None, timeout=10: httpx.Response(
            200,
            json={
                "data": [
                    {"id": "deepseek-ai/DeepSeek-V3"},
                    {"id": "BAAI/bge-m3"},
                    {"id": "BAAI/bge-reranker-v2-m3"},
                ]
            },
            request=httpx.Request("GET", url),
        ),
    )
    res = fetch_provider_models(ProviderFetchModelsRequest(base_url="https://api.siliconflow.cn/v1", api_key="k"))
    by_id = {item["id"]: item for item in res["models"]}
    assert by_id["deepseek-ai/DeepSeek-V3"] == {"id": "deepseek-ai/DeepSeek-V3", "name": "deepseek-ai/DeepSeek-V3"}
    assert by_id["BAAI/bge-m3"]["kind"] == "embedding"
    assert by_id["BAAI/bge-reranker-v2-m3"]["kind"] == "rerank"


def test_embedding_config_persists_across_provider_crud_and_guards_key_origin(monkeypatch, tmp_path):
    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / "home"))
    catalog.save_embedding_config({
        "mode": "custom",
        "preset": "siliconflow",
        "base_url": "https://api.siliconflow.cn/v1",
        "model": "BAAI/bge-m3",
        "api_key": "sk-emb-secret",
        "dim": 1024,
    })

    # Provider upsert / delete must preserve catalog["embedding"]
    catalog.upsert_provider("kimi", {"preset": "kimi", "api_key": "sk-kimi"})
    catalog.delete_provider("kimi")
    saved = catalog.get_embedding_config()
    assert saved["api_key"] == "sk-emb-secret"

    # Same origin edit with blank api_key preserves saved secret
    catalog.save_embedding_config({
        "mode": "custom",
        "preset": "siliconflow",
        "base_url": "https://api.siliconflow.cn/v1",
        "model": "Qwen/Qwen3-Embedding-8B",
        "api_key": "",
    })
    assert catalog.get_embedding_config()["api_key"] == "sk-emb-secret"

    # Origin change with blank api_key MUST NOT carry previous secret to new host
    catalog.save_embedding_config({
        "mode": "custom",
        "preset": "",
        "base_url": "https://other.invalid/v1",
        "model": "custom-embed",
        "api_key": "",
    })
    assert catalog.get_embedding_config()["api_key"] == ""


def test_apply_to_config_merges_embedding_modes_and_reuses_provider_keys(monkeypatch, tmp_path):
    home = tmp_path / "home"
    monkeypatch.setenv("BOBODAN_HOME", str(home))
    for env_key in ("ZHIPU_API_KEY", "ZHIPUAI_API_KEY", "SILICONFLOW_API_KEY"):
        monkeypatch.delenv(env_key, raising=False)
    cfg_path = _write_config(tmp_path, "llm: {}\nrag:\n  embedding_backend: auto\n  embedding_preset: zhipu\n")

    # 1. Auto mode reuses configured matching preset key (including ZHIPUAI_API_KEY env compat)
    catalog.upsert_provider("zhipu", {"preset": "zhipu", "api_key": "sk-zhipu-from-ui"})
    loaded = ProviderFactory.load_config(cfg_path)
    assert loaded["rag"]["embedding_api_key"] == "sk-zhipu-from-ui"

    # 2. Provider mode reusing ollama strips /v1 suffix cleanly
    catalog.save_embedding_config({
        "mode": "provider",
        "provider_name": "ollama",
        "model": "nomic-embed-text",
    })
    loaded = ProviderFactory.load_config(cfg_path)
    assert loaded["rag"]["embedding_backend"] == "ollama"
    assert loaded["rag"]["ollama_url"] == "http://localhost:11434"
    assert loaded["rag"]["ollama_model"] == "nomic-embed-text"

    # 3. Disabled mode forces explicit disabled backend
    catalog.save_embedding_config({"mode": "disabled"})
    loaded = ProviderFactory.load_config(cfg_path)
    assert loaded["rag"]["embedding_backend"] == "disabled"


def test_normalize_openai_base_url_and_provider_key_reuse_by_origin(monkeypatch, tmp_path):
    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / "home"))
    cleaned, changed = catalog.normalize_openai_base_url("https://api.siliconflow.cn/v1/embeddings/")
    assert cleaned == "https://api.siliconflow.cn/v1"
    assert changed is True
    untouched, not_changed = catalog.normalize_openai_base_url("https://api.siliconflow.cn/v1")
    assert untouched == "https://api.siliconflow.cn/v1"
    assert not_changed is False

    catalog.upsert_provider("my-sf", {
        "preset": "custom",
        "base_url": "https://api.siliconflow.cn/v1/chat/completions",
        "api_key": "sk-alias-sf",
    })
    saved_provider = catalog.load_catalog()["providers"]["my-sf"]
    assert saved_provider["base_url"] == "https://api.siliconflow.cn/v1"

    cfg_path = _write_config(tmp_path, "llm: {}\nrag:\n  embedding_backend: auto\n")
    catalog.save_embedding_config({
        "mode": "custom",
        "preset": "siliconflow",
        "base_url": "https://api.siliconflow.cn/v1/embeddings",
        "model": "BAAI/bge-m3",
        "api_key": "",
    })
    assert catalog.get_embedding_config()["base_url"] == "https://api.siliconflow.cn/v1"
    loaded = ProviderFactory.load_config(cfg_path)
    assert loaded["rag"]["embedding_api_key"] == "sk-alias-sf"


def test_saved_custom_key_survives_mode_switches_until_cleared(monkeypatch, tmp_path):
    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / "home"))
    catalog.save_embedding_config({
        "mode": "custom",
        "preset": "siliconflow",
        "base_url": "https://api.siliconflow.cn/v1",
        "model": "BAAI/bge-m3",
        "api_key": "sk-emb-keep",
        "dim": 1024,
    })

    disabled = catalog.save_embedding_config({"mode": "disabled"})
    assert disabled["api_key"] == ""
    assert disabled["saved_custom"]["api_key"] == "sk-emb-keep"

    ollama = catalog.save_embedding_config({"mode": "ollama", "ollama_url": "http://localhost:11434", "ollama_model": "bge-m3"})
    assert ollama["saved_custom"]["api_key"] == "sk-emb-keep"

    restored = catalog.save_embedding_config({
        "mode": "custom",
        "preset": "siliconflow",
        "base_url": "https://api.siliconflow.cn/v1",
        "model": "BAAI/bge-m3",
        "api_key": "",
    })
    assert restored["api_key"] == "sk-emb-keep"

    cleared = catalog.save_embedding_config({
        "mode": "custom",
        "preset": "siliconflow",
        "base_url": "https://api.siliconflow.cn/v1",
        "model": "BAAI/bge-m3",
        "api_key": "",
    }, clear_api_key=True)
    assert cleared["api_key"] == ""
    assert "saved_custom" not in cleared


def test_infer_2026_context_windows_and_vision():
    assert catalog.infer_model_context_window("qwen-long") == 10_000_000
    assert catalog.infer_model_context_window("grok-4.20-reasoning") == 2_000_000
    assert catalog.infer_model_context_window("gpt-5.6") == 1_050_000
    assert catalog.infer_model_context_window("openai/gpt-5.6-sol") == 1_050_000
    assert catalog.infer_model_context_window("gemini-3.1-pro-preview") == 1_048_576
    assert catalog.infer_model_context_window("k3") == 1_048_576
    assert catalog.infer_model_context_window("k3-256k") == 262_144
    assert catalog.infer_model_context_window("mimo-v2.5-pro") == 1_048_576
    assert catalog.infer_model_context_window("mimo-v2-flash") == 262_144
    assert catalog.infer_model_context_window("gpt-4.1") == 1_047_576
    assert catalog.infer_model_context_window("deepseek-v4-flash") == 1_000_000
    assert catalog.infer_model_context_window("claude-sonnet-5") == 1_000_000
    assert catalog.infer_model_context_window("claude-opus-5") == 1_000_000
    assert catalog.infer_model_context_window("claude-opus-4-7") == 1_000_000
    assert catalog.infer_model_context_window("claude-sonnet-4-6") == 200_000
    assert catalog.infer_model_context_window("qwen3.6-plus") == 1_000_000
    assert catalog.infer_model_context_window("qwen3.6-flash") == 131_072
    assert catalog.infer_model_context_window("glm-5.2") == 1_000_000
    assert catalog.infer_model_context_window("glm-5-turbo") == 205_000
    assert catalog.infer_model_context_window("glm-5.1") == 200_000
    assert catalog.infer_model_context_window("MiniMax-M3") == 500_000
    assert catalog.infer_model_context_window("MiniMax-M2.7") == 204_800
    assert catalog.infer_model_context_window("gpt-5.4-mini") == 400_000
    assert catalog.infer_model_context_window("gpt-5.4") == 272_000
    assert catalog.infer_model_context_window("kimi-k2.6") == 262_144
    assert catalog.infer_model_context_window("kimi-k2") == 131_072
    assert catalog.infer_model_context_window("doubao-seed-2-0-pro-260215") == 262_144
    assert catalog.infer_model_context_window("doubao-seed-2-0-mini-260215") == 131_072
    assert catalog.infer_model_context_window("deepseek-ai/DeepSeek-V3.2") == 163_840
    assert catalog.infer_model_context_window("deepseek-ai/DeepSeek-R1-0528") == 160_000
    assert catalog.infer_model_context_window("step-2-mini") == 32_768
    assert catalog.infer_model_context_window("hunyuan-t1-latest") == 65_536
    assert catalog.infer_model_context_window("Baichuan4-Turbo") == 32_768

    for vision_model in (
        "deepseek-v4-flash-vision-exp",
        "MiniMax-M3",
        "qwen3.5-plus",
        "qwen3.6-plus",
        "glm-5v-turbo",
        "kimi-k2.6",
        "doubao-seed-2-0-pro-260215",
        "mimo-v2.5",
        "mimo-v2-omni",
        "grok-4.20-reasoning",
    ):
        assert catalog.classify_model_vision(vision_model) is True, vision_model


def test_list_providers_enriches_context_window_for_user_models(monkeypatch, tmp_path):
    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / "home"))
    catalog.upsert_provider("openai", {
        "preset": "openai",
        "api_key": "sk-test",
        "model_default": "gpt-5.6",
        "models": [
            {"id": "gpt-5.6", "name": "GPT-5.6"},
            {"id": "grok-4.20-reasoning", "name": "Grok 4.20"},
            {"id": "custom-cw-model", "name": "Custom CW", "context_window": 99_999},
        ],
    })
    config = ProviderFactory.load_config(_write_config(tmp_path, "llm:\n  default_provider: openai\n"))
    result = AgentService.list_providers(config)
    entry = next(item for item in result["providers"] if item["name"] == "openai")
    by_id = {m["id"]: m for m in entry["models"]}
    assert by_id["gpt-5.6"]["context_window"] == 1_050_000
    assert by_id["grok-4.20-reasoning"]["context_window"] == 2_000_000
    assert by_id["custom-cw-model"]["context_window"] == 99_999


def test_zhipu_api_key_fallback_env(monkeypatch):
    monkeypatch.delenv("ZHIPUAI_API_KEY", raising=False)
    monkeypatch.setenv("ZHIPU_API_KEY", "sk-zhipu-alt")
    assert catalog.resolve_api_key({"api_key": "", "api_key_env": "ZHIPUAI_API_KEY"}) == "sk-zhipu-alt"
