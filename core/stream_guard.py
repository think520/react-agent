"""Stream sanitization guard (AG-0.4).

Wraps a provider stream so that malformed tool-call protocol never leaks into
the agent loop or the user-visible text:

- Tool-call deltas are buffered by index (mirroring the loop) and, at the end
  of the stream, only tool calls with a non-empty name are re-emitted for
  execution.
- A buffered tool call with an empty name but real content is recovered as
  visible text instead of being executed as an unknown tool.
- Empty tool fragments (no id, no name, no arguments) are dropped outright and
  never written back as visible text.
- Stream-level errors are normalized to a typed ProviderError so the loop can
  emit a clean error event instead of a bare exception.
"""

from __future__ import annotations

import inspect
import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from core.cancellation import RunCancelled
from providers.errors import (
    ProviderConnectionError,
    ProviderError,
    ProviderTimeout,
)
from providers.types import LLMStreamChunk, ToolCall, ToolCallDelta

_MALFORMED_TOOL_PREFIX = "[尝试调用工具，但缺少工具名称"


@dataclass
class _ToolBuffer:
    id: str = ""
    name: str = ""
    arguments: list[str] = field(default_factory=list)


def _recover_as_text(buffer: _ToolBuffer) -> str:
    arguments = "".join(buffer.arguments).strip()
    if arguments:
        try:
            parsed = json.loads(arguments)
            arguments = json.dumps(parsed, ensure_ascii=False)
        except (json.JSONDecodeError, TypeError, ValueError):
            pass
        return f"\n\n{_MALFORMED_TOOL_PREFIX}：{arguments}]"
    return f"\n\n{_MALFORMED_TOOL_PREFIX}]"


def guard_stream(chunks: Iterator[LLMStreamChunk]) -> Iterator[LLMStreamChunk]:
    """Yield sanitized chunks from a provider stream.

    Content deltas and metadata (finish_reason, usage, request_id) pass through
    immediately. Tool-call deltas are buffered and only resolved when the stream
    ends, because a name may arrive in a later chunk and we must not execute a
    nameless tool call.
    """
    buffers: dict[int, _ToolBuffer] = {}
    for chunk in chunks:
        has_tool_deltas = bool(chunk.tool_call_deltas)
        for delta in chunk.tool_call_deltas:
            buffer = buffers.setdefault(delta.index, _ToolBuffer())
            if delta.id:
                buffer.id = delta.id
            if delta.name:
                buffer.name = delta.name
            if delta.arguments:
                buffer.arguments.append(delta.arguments)

        has_payload = bool(
            chunk.content_delta
            or chunk.finish_reason
            or chunk.usage is not None
            or chunk.request_id
        )
        if has_payload:
            if has_tool_deltas:
                yield LLMStreamChunk(
                    content_delta=chunk.content_delta,
                    finish_reason=chunk.finish_reason,
                    usage=chunk.usage,
                    request_id=chunk.request_id,
                )
            else:
                yield chunk

    for index in sorted(buffers):
        buffer = buffers[index]
        clean_name = (buffer.name or "").strip()
        if clean_name:
            yield LLMStreamChunk(
                tool_call_deltas=[
                    ToolCallDelta(
                        index=index,
                        id=buffer.id,
                        name=clean_name,
                        arguments="".join(buffer.arguments),
                    )
                ]
            )
        elif buffer.arguments or buffer.id:
            recovered = _recover_as_text(buffer)
            if recovered:
                yield LLMStreamChunk(content_delta=recovered)
        # else: empty fragment — drop it entirely.


def sanitize_tool_calls(
    tool_calls: list[ToolCall] | None,
    content: str = "",
) -> tuple[list[ToolCall], str]:
    """Sanitize a final (non-streaming) response's tool calls.

    Returns (valid_tool_calls, recovered_text). Tool calls with a non-empty
    name are kept; nameless ones are converted into visible text appended to
    content.
    """
    valid: list[ToolCall] = []
    recovered_parts: list[str] = []
    for call in tool_calls or []:
        name = (call.name or "").strip()
        if name:
            valid.append(call)
        else:
            buffer = _ToolBuffer(id=call.id, arguments=[call.arguments or ""])
            recovered = _recover_as_text(buffer)
            if recovered.strip():
                recovered_parts.append(recovered)
    merged = content or ""
    if recovered_parts:
        merged = (merged + "".join(recovered_parts)).rstrip()
    return valid, merged


class GuardedProvider:
    """Provider facade that sanitizes both streaming and complete responses.

    Exposes the same surface the agent loop expects (name/model/get_name/
    complete/complete_stream) so it can wrap any LLMProvider transparently.
    """

    def __init__(self, provider: Any) -> None:
        self._provider = provider
        if not callable(getattr(provider, "complete_stream", None)):
            # Shadow the guarded stream method so the loop's
            # getattr(provider, "complete_stream", None) probe returns None and
            # falls back to the (still guarded) complete() path.
            self.complete_stream = None  # type: ignore[assignment]

    @property
    def name(self) -> str:
        return str(getattr(self._provider, "name", "") or "")

    @property
    def model(self) -> str:
        return str(getattr(self._provider, "model", "") or "")

    def get_name(self) -> str:
        get_name = getattr(self._provider, "get_name", None)
        if callable(get_name):
            return str(get_name())
        return self.name

    def __getattr__(self, item: str):
        # Transparently forward anything else the loop may reach for.
        return getattr(self._provider, item)

    @staticmethod
    def _filter_kwargs(fn: Any, kwargs: dict[str, Any]) -> dict[str, Any]:
        if not kwargs:
            return {}
        try:
            sig = inspect.signature(fn)
        except (TypeError, ValueError):
            return kwargs
        if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
            return kwargs
        return {k: v for k, v in kwargs.items() if k in sig.parameters}

    def complete(self, messages: list[dict], tools: list[dict] | None = None, **kwargs: Any):
        call_kwargs = self._filter_kwargs(self._provider.complete, kwargs)
        response = self._provider.complete(messages, tools=tools, **call_kwargs)
        try:
            valid, recovered = sanitize_tool_calls(response.tool_calls, response.content)
            response.tool_calls = valid
            response.content = recovered
        except Exception:
            # Sanitization must never break the response path.
            pass
        return response

    def complete_stream(self, messages: list[dict], tools: list[dict] | None = None, **kwargs: Any):
        call_kwargs = self._filter_kwargs(self._provider.complete_stream, kwargs)
        try:
            yield from guard_stream(
                self._provider.complete_stream(messages, tools=tools, **call_kwargs)
            )
        except (RunCancelled, ProviderError, ProviderTimeout, ProviderConnectionError):
            raise
        except Exception as exc:
            raise ProviderError(f"Stream failed: {exc}") from exc
