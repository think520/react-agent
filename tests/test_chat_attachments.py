"""Tests for ad-hoc chat image & file attachments."""

from __future__ import annotations

from providers.openai_compat import OpenAICompatibleProvider
from service.chat_attachment_service import MAX_EXTRACTED_CHARS, extract_chat_file


def test_extract_chat_file_reads_code_and_markdown():
    res = extract_chat_file("notes.py", "def fib(n):\n    return n\n".encode("utf-8"), "text/x-python")
    assert res["ok"] is True
    att = res["attachment"]
    assert att["type"] == "file"
    assert att["name"] == "notes.py"
    assert "def fib(n):" in att["text"]
    assert att["truncated"] is False


def test_extract_chat_file_truncates_large_text_and_rejects_binary():
    big = ("a" * (MAX_EXTRACTED_CHARS + 500)).encode("utf-8")
    res = extract_chat_file("big.txt", big, "text/plain")
    assert res["ok"] is True
    assert res["attachment"]["truncated"] is True
    assert len(res["attachment"]["text"]) == MAX_EXTRACTED_CHARS

    bad = extract_chat_file("archive.bin", b"\x00\x01\x02\x03", "application/octet-stream")
    assert bad["ok"] is False
    assert bad["code"] == "unsupported_attachment_type"


def test_openai_compat_formats_image_and_file_attachments():
    provider = OpenAICompatibleProvider(
        api_key="test",
        model="gpt-4o",
        base_url="https://api.example.com/v1",
        provider_name="openai",
    )
    converted = provider._convert_messages([
        {
            "role": "user",
            "content": "看看这张图和代码",
            "attachments": [
                {"type": "file", "name": "a.py", "text": "x = 1", "truncated": False},
                {"type": "image", "name": "shot.png", "mime_type": "image/png", "data_url": "data:image/png;base64,AAAA"},
            ],
        },
        {"role": "user", "content": "普通文本消息"},
    ])

    first = converted[0]["content"]
    assert isinstance(first, list)
    assert first[0]["type"] == "text"
    assert '<attached_file name="a.py">' in first[0]["text"]
    assert first[1] == {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}
    assert converted[1]["content"] == "普通文本消息"


def test_openai_compat_explains_vision_unsupported_error():
    provider = OpenAICompatibleProvider(
        api_key="test",
        model="deepseek-chat",
        base_url="https://api.deepseek.com/v1",
        provider_name="deepseek",
    )
    payload = {
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "看图"},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
                ],
            }
        ]
    }
    err = provider._api_error(400, '{"error":{"message":"unknown variant `image_url`, expected `text`"}}', payload)
    assert "不支持图片输入" in str(err)
    assert "deepseek-chat" in str(err)


def test_non_vision_provider_strips_historical_images_without_poisoning():
    """Wave A2 回归：纯文本模型在读取含历史图片的会话时自动降级为文本占位，不再永久 400。"""
    provider = OpenAICompatibleProvider(
        api_key="test",
        model="deepseek-chat",
        base_url="https://api.deepseek.com/v1",
        provider_name="deepseek",
    )
    converted = provider._convert_messages([
        {
            "role": "user",
            "content": "看看这道题",
            "attachments": [
                {"type": "image", "name": "problem.png", "mime_type": "image/png", "data_url": "data:image/png;base64,AAAA"},
            ],
        },
        {"role": "assistant", "content": "好的"},
        {"role": "user", "content": "后续纯文本追问"},
    ])
    assert isinstance(converted[0]["content"], str)
    assert "problem.png" in converted[0]["content"]
    assert "image_url" not in converted[0]["content"]
    assert converted[2]["content"] == "后续纯文本追问"


def test_catalog_classifies_vision_models_and_list_providers_exposes_flag():
    from providers.catalog import classify_model_vision
    from service.agent_service import AgentService

    assert classify_model_vision("deepseek-chat", "deepseek") is False
    assert classify_model_vision("deepseek-reasoner", "deepseek") is False
    assert classify_model_vision("gpt-4o", "openai") is True
    assert classify_model_vision("gemini-2.0-flash", "gemini") is True
    assert classify_model_vision("qwen2.5-vl-72b", "dashscope") is True
    assert classify_model_vision("my-custom-local-model", "ollama") is None

    res = AgentService.list_providers({
        "llm": {
            "default_provider": "deepseek",
            "providers": {
                "deepseek": {
                    "type": "deepseek",
                    "model_default": "deepseek-chat",
                    "models": [{"id": "deepseek-chat", "name": "DeepSeek Chat"}],
                },
                "openai": {
                    "type": "openai",
                    "model_default": "gpt-4o-mini",
                    "models": [{"id": "gpt-4o-mini", "name": "GPT-4o mini"}],
                },
            },
        }
    })
    by_name = {item["name"]: item for item in res["providers"]}
    assert by_name["deepseek"]["supports_vision"] is False
    assert by_name["deepseek"]["models"][0]["supports_vision"] is False
    assert by_name["openai"]["supports_vision"] is True
    assert by_name["openai"]["models"][0]["supports_vision"] is True


def test_chat_run_rejects_image_on_non_vision_model_before_mutating_session(tmp_path, monkeypatch):
    """Wave A2 回归：非视觉模型发送图片返回 422 vision_not_supported，不污染会话历史。"""
    from fastapi.testclient import TestClient
    from web.backend.app import create_app
    from web.backend.deps import reset_dependency_caches

    monkeypatch.setenv("BOBODAN_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("BOBODAN_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-only")
    (tmp_path / "ws").mkdir(parents=True, exist_ok=True)
    reset_dependency_caches()
    try:
        client = TestClient(create_app())
        resp = client.post(
            "/api/chat/runs",
            json={
                "message": "帮我看看这张图",
                "provider": "deepseek",
                "model": "deepseek-chat",
                "attachments": [
                    {
                        "type": "image",
                        "name": "handwriting.png",
                        "mime_type": "image/png",
                        "data_url": "data:image/png;base64,iVBORw0KGgo=",
                    }
                ],
            },
        )
        assert resp.status_code == 422, resp.text
        payload = resp.json()
        assert payload["error"]["code"] == "vision_not_supported"
        assert "不支持图片输入" in payload["error"]["message"]
    finally:
        reset_dependency_caches()
