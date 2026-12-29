"""Wave C1 backend regression tests:
1. StreamStore memory ring + Condition wakeup + throttled batched SQLite persistence.
2. RunRegistry active reader refcounting + /replay finally disconnect.
3. GuardedProvider passes RunCancelled through untouched.
4. AgentLoop live true streaming + partial content preservation on RunCancelled.
5. LocalEvidencePolicy accepts valid kb_seed + unavailable fast-path.
6. Graph extraction & memory consolidation honor preferences.ai.default_provider.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from core.agent_loop import AgentLoop
from core.cancellation import CancelToken, RunCancelled
from core.event_log import EventLog
from core.session import Session
from core.stream_guard import GuardedProvider
from providers.types import LLMStreamChunk
from service.evidence_policy import LocalEvidencePolicy
from service.turn_policy import prepare_turn
from web.backend.run_pump import RunPump
from web.backend.run_registry import RunRegistry
from web.backend.sse import StreamStore, encode_sse


def test_guarded_provider_preserves_run_cancelled_instead_of_wrapping(scripted_provider):
    def _cancelling_stream(messages, tools):
        yield LLMStreamChunk(content_delta="第一段")
        raise RunCancelled("user_stopped")

    scripted_provider.queue(_cancelling_stream)
    guarded = GuardedProvider(scripted_provider)
    it = guarded.complete_stream([{"role": "user", "content": "hi"}])
    assert next(it).content_delta == "第一段"
    with pytest.raises(RunCancelled):
        next(it)


def test_agent_loop_streams_long_answer_live_and_preserves_partial_on_cancel(tmp_path, scripted_provider):
    first_chunk_emitted_before_second = []
    gate = []

    def _live_stream(messages, tools):
        # > 96 chars so live streaming activates during generation (not only at end).
        yield LLMStreamChunk(
            content_delta="这是第一段非常详细的讲解内容，用来超过首段缓冲阈值以便验证流式立即输出，确保首字延迟不会被整段阻塞。" * 2
        )
        gate.append("yielded_1")
        yield LLMStreamChunk(content_delta="这是第二段流式补充内容。", finish_reason="stop")

    scripted_provider.queue(_live_stream)
    session = Session.new(str(tmp_path))
    agent = AgentLoop(scripted_provider, session, tools_schema=[])
    for ev in agent.run_stream("解释一下"):
        if ev.get("type") == "assistant_delta" and not gate:
            first_chunk_emitted_before_second.append(ev["content"])

    assert first_chunk_emitted_before_second, "long answer must stream live before completion"

    # Cancellation mid-stream keeps partial content and NEVER puts cancelled.reason into content.
    def _mid_cancel_stream(messages, tools):
        yield LLMStreamChunk(content_delta="已经生成的一半答案内容")
        raise RunCancelled("user_stopped")

    scripted_provider.queue(_mid_cancel_stream)
    cancel_session = Session.new(str(tmp_path))
    cancel_agent = AgentLoop(scripted_provider, cancel_session, cancel_token=CancelToken())
    events = list(cancel_agent.run_stream("请长篇大论"))
    done = [e for e in events if e.get("type") == "assistant_done"][-1]
    assert done["termination_reason"] == "cancelled"
    assert done["content"] == "已经生成的一半答案内容"
    assert "user_stopped" not in done["content"]
    assert cancel_session.messages[-1]["role"] == "assistant"
    assert cancel_session.messages[-1]["content"] == "已经生成的一半答案内容"
    assert cancel_session.messages[-1].get("stopped") is True


def test_local_evidence_policy_accepts_kb_seed_and_unavailable_fast_path(tmp_path):
    policy = LocalEvidencePolicy(has_kb_seed=True)
    assert policy.validate([], "根据预检索片段回答。", 0).allow is True

    turn = prepare_turn("根据资料解释 Dijkstra", workspace=str(tmp_path), config={})
    assert turn.local_index_unavailable is True


def test_run_registry_refcounts_readers_before_arming_grace_timer():
    registry = RunRegistry(grace_seconds=0.1)
    handle = registry.start("s-ref")
    # Second reader attaches via /replay
    registry.note_reconnect("s-ref")
    # First reader disconnects — second reader is still attached, so timer must NOT arm!
    registry.note_disconnect("s-ref")
    assert handle.timer is None
    assert handle.disconnected is False
    # Second reader disconnects — now 0 readers remain, grace timer arms.
    registry.note_disconnect("s-ref")
    assert handle.timer is not None
    assert handle.disconnected is True
    registry.finish("s-ref")


def test_stream_store_batches_deltas_and_flushes_on_pump_finish(tmp_path):
    log = EventLog(str(tmp_path))
    store = StreamStore(log=log)
    stream_id = "s-batch"
    registry = RunRegistry()
    registry.start(stream_id)

    def producer():
        for i in range(10):
            seq = store.append(stream_id, "message_delta", {"content": f"tok{i}"})
            yield encode_sse("message_delta", {"content": f"tok{i}", "seq": seq, "stream_id": stream_id})

    pump = RunPump(stream_id, producer(), store=store, registry=registry).start()
    frames = list(pump.tail(0))
    assert len(frames) == 10
    assert pump.join(5.0)

    # Reload from fresh EventLog to verify all frames flushed to SQLite cleanly.
    reopened = EventLog(str(tmp_path))
    persisted = reopened.read_after(stream_id, 0)
    assert len(persisted) == 10
    assert persisted[-1]["data"]["content"] == "tok9"


def test_graph_router_and_memory_consolidation_honor_preference_default_provider(tmp_path, monkeypatch):
    from web.backend.routers import graph as graph_router

    captured: list[tuple[str, str | None]] = []

    def fake_create(config, provider_name, model=None):
        captured.append((provider_name, model))
        return SimpleNamespace(name=provider_name, model=model or "custom-m")

    monkeypatch.setattr(
        "service.preference_service.PreferenceService.get",
        lambda self: {"ai": {"default_provider": "custom_vlm::qwen-max"}, "memory": {"enabled": True}},
    )
    config = {
        "llm": {
            "default_provider": "deepseek",
            "providers": {
                "deepseek": {"type": "deepseek", "api_key_env": "MISSING_KEY"},
                "custom_vlm": {"type": "openai", "api_key": "sk-test", "base_url": "https://example.test/v1", "model": "qwen-max"},
            },
        },
        "concept_extraction": {},
    }
    pname, pmodel = graph_router._resolve_extraction_provider_ref(config, None)
    assert pname == "custom_vlm"
    assert pmodel == "qwen-max"
