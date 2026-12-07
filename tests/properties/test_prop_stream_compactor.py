"""Property-based tests for stream_guard, session_compactor, and tool pairing.

Covers historical fix cluster: f40afb0, 39acad5, 1ab0c7d, e1f4db4, f6b4a16.
"""

from __future__ import annotations

import copy

from hypothesis import given, settings, strategies as st

from core.session_compactor import Checkpoint, repair_tool_pairing, should_compact
from core.stream_guard import guard_stream
from providers.types import LLMStreamChunk, ToolCallDelta

_SINGLE_LINE = st.text(
    alphabet=st.characters(blacklist_categories=("Cc",), blacklist_characters="\r\n"),
    min_size=1,
    max_size=40,
).map(str.strip).filter(bool)


@settings(max_examples=60, deadline=None)
@given(
    parts=st.lists(st.text(min_size=0, max_size=12), min_size=0, max_size=6),
    tool_name=st.sampled_from(["", "   ", "rag_search", "  concept_map_query  "]),
    arg_parts=st.lists(st.text(alphabet='{}":abc123 ', min_size=0, max_size=8), min_size=0, max_size=4),
    finish_reason=st.sampled_from(["", "stop", "length", "tool_calls"]),
    tokens=st.integers(min_value=1, max_value=500),
)
def test_guard_stream_preserves_metadata_and_emits_valid_tools_once(
    parts: list[str],
    tool_name: str,
    arg_parts: list[str],
    finish_reason: str,
    tokens: int,
):
    chunks: list[LLMStreamChunk] = []
    if not parts and (tool_name or arg_parts):
        chunks.append(LLMStreamChunk(tool_call_deltas=[ToolCallDelta(index=0, id="call_0", name=tool_name)]))
    for i, text in enumerate(parts):
        deltas = []
        if i == 0 and (tool_name or arg_parts):
            deltas.append(ToolCallDelta(index=0, id="call_0", name=tool_name))
        if i < len(arg_parts):
            deltas.append(ToolCallDelta(index=0, arguments=arg_parts[i]))
        chunks.append(LLMStreamChunk(content_delta=text, tool_call_deltas=deltas))
    # Remaining argument fragments
    for extra in arg_parts[len(parts):]:
        chunks.append(LLMStreamChunk(tool_call_deltas=[ToolCallDelta(index=0, arguments=extra)]))
    # Standard OpenAI/DeepSeek empty-delta metadata tail chunk
    chunks.append(
        LLMStreamChunk(
            content_delta="",
            finish_reason=finish_reason,
            usage={"total_tokens": tokens},
            request_id="req-prop",
        )
    )

    out = list(guard_stream(iter(chunks)))
    # Metadata chunk must survive intact
    assert any(c.usage == {"total_tokens": tokens} and c.request_id == "req-prop" for c in out)
    if finish_reason:
        assert any(c.finish_reason == finish_reason for c in out)

    # All original content_deltas are preserved at the start
    expected_prefix = "".join(parts)
    actual_text = "".join(c.content_delta for c in out)
    assert actual_text.startswith(expected_prefix)

    # Tool call emission invariant: never duplicated, never nameless/whitespace
    emitted_deltas = [d for c in out for d in c.tool_call_deltas]
    if tool_name.strip():
        assert len(emitted_deltas) == 1
        assert emitted_deltas[0].name == tool_name.strip()
        assert emitted_deltas[0].arguments == "".join(arg_parts)
    else:
        assert emitted_deltas == []


@settings(max_examples=60, deadline=None)
@given(
    goal=_SINGLE_LINE,
    progress=_SINGLE_LINE,
    blockers=_SINGLE_LINE,
    next_steps=_SINGLE_LINE,
)
def test_checkpoint_round_trip_preserves_colons_and_urls(
    goal: str, progress: str, blockers: str, next_steps: str
):
    cp = Checkpoint(
        goal=f"访问 http://example.com/{goal}",
        progress=f"状态：{progress}:v2",
        blockers=blockers,
        next_steps=next_steps,
    )
    restored = Checkpoint.from_summary(cp.to_message()["content"])
    assert restored.goal == cp.goal
    assert restored.progress == cp.progress
    assert restored.blockers == cp.blockers
    assert restored.next_steps == cp.next_steps


@settings(max_examples=40, deadline=None)
@given(context_window=st.integers(min_value=1, max_value=200_000))
def test_should_compact_is_false_for_empty_messages(context_window: int):
    assert should_compact([], context_window=context_window) is False


def _random_transcript() -> st.SearchStrategy[list[dict]]:
    call_ids = st.sampled_from(["c1", "c2", "c3"])
    user_msg = st.just({"role": "user", "content": "hi"})
    asst_plain = st.just({"role": "assistant", "content": "ok"})
    asst_tools = st.lists(call_ids, min_size=1, max_size=2, unique=True).map(
        lambda ids: {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": cid, "type": "function", "function": {"name": "rag_search", "arguments": "{}"}}
                for cid in ids
            ],
        }
    )
    tool_msg = call_ids.map(lambda cid: {"role": "tool", "tool_call_id": cid, "content": "res"})
    return st.lists(st.one_of(user_msg, asst_plain, asst_tools, tool_msg), min_size=0, max_size=12)


@settings(max_examples=70, deadline=None)
@given(messages=_random_transcript())
def test_repair_tool_pairing_is_idempotent_non_mutating_and_strict(messages: list[dict]):
    snapshot = copy.deepcopy(messages)
    repaired = repair_tool_pairing(messages)
    assert messages == snapshot, "repair_tool_pairing must not mutate input"
    assert repair_tool_pairing(repaired) == repaired, "repair_tool_pairing must be idempotent"

    # Strict pairing invariant: every assistant tool_call is followed immediately by matching tool results,
    # and no orphan tool message exists.
    i = 0
    while i < len(repaired):
        msg = repaired[i]
        assert msg.get("role") != "tool", f"orphan tool message at index {i}"
        if msg.get("role") == "assistant" and msg.get("tool_calls"):
            expected_ids = {tc["id"] for tc in msg["tool_calls"]}
            found_ids: set[str] = set()
            j = i + 1
            while j < len(repaired) and repaired[j].get("role") == "tool":
                found_ids.add(repaired[j]["tool_call_id"])
                j += 1
            assert found_ids == expected_ids
            i = j
        else:
            i += 1
