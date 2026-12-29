import json
import logging
import threading
import time
import weakref
from collections.abc import Iterator
from typing import List
from urllib.parse import urlparse

import httpx

from core.cancellation import CancelToken, RunCancelled

from .base import LLMProvider
from .errors import ProviderConnectionError, ProviderError, ProviderTimeout
from .retry import is_retryable_status, retry_delay
from .types import LLMResponse, LLMStreamChunk, ToolCall, ToolCallDelta

logger = logging.getLogger(__name__)


def _canonicalize_json(value):
    """Recursively sort dict keys so JSON serialization is byte-deterministic for KV cache."""
    if isinstance(value, dict):
        return {k: _canonicalize_json(value[k]) for k in sorted(value)}
    if isinstance(value, list):
        return [_canonicalize_json(item) for item in value]
    return value


def _retry_pause(attempt: int, cancel_token: CancelToken | None) -> None:
    """Pause before the next attempt, unless the turn was cancelled.

    A4 batch 3: cancellation must not be followed by another request - that is
    exactly the token burn the audit was about.
    """
    if cancel_token is not None and cancel_token.is_cancelled():
        raise RunCancelled(cancel_token.reason)
    time.sleep(retry_delay(attempt))


def _is_loopback_url(url: str) -> bool:
    """Return True when url points to a local loopback host (bypass system proxy for Ollama/LM Studio/vLLM)."""
    try:
        host = (urlparse((url or "").strip()).hostname or "").lower()
    except ValueError:
        return False
    return host in {"127.0.0.1", "localhost", "::1"}


def _safe_close_client(client) -> None:
    close = getattr(client, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            pass


class OpenAICompatibleProvider:
    """Base provider for OpenAI-compatible APIs (Deepseek, OpenAI, etc.)."""

    def __init__(self, api_key: str, model: str,
                 base_url: str, provider_name: str,
                 temperature: float = 0.7, timeout: int = 60,
                 max_retries: int = 3):
        self.name = provider_name
        self.api_key = api_key
        self.model = model
        self.base_url = base_url
        self.temperature = temperature
        self.timeout = timeout
        self.max_retries = max_retries
        self._client_lock = threading.Lock()
        self._client = None
        self._finalizer = None

    def _get_client(self):
        """Lazily create and reuse a pooled httpx.Client with system/SOCKS proxy support."""
        with self._client_lock:
            if self._client is not None and not getattr(self._client, "is_closed", False):
                return self._client
            trust_env = not _is_loopback_url(self.base_url)
            try:
                client = httpx.Client(
                    base_url=self.base_url,
                    timeout=self.timeout,
                    trust_env=trust_env,
                    limits=httpx.Limits(
                        max_connections=20,
                        max_keepalive_connections=10,
                        keepalive_expiry=30.0,
                    ),
                )
            except ImportError as exc:
                if "socksio" in str(exc).lower():
                    raise ProviderConnectionError(
                        "检测到系统设置了 SOCKS 代理（如 Clash / v2rayN），但缺少 socksio 依赖。"
                        "请运行 `pip install httpx[socks]` 或关闭 SOCKS 代理后重试。"
                    ) from exc
                raise
            self._client = client
            self._finalizer = weakref.finalize(self, _safe_close_client, client)
            return client

    def close(self) -> None:
        """Close the pooled httpx.Client and release underlying sockets."""
        with self._client_lock:
            client = self._client
            self._client = None
            if self._finalizer is not None:
                self._finalizer.detach()
                self._finalizer = None
        if client is not None:
            _safe_close_client(client)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
        return False

    @staticmethod
    def _format_user_content(
        content: str | list,
        attachments: list | None,
        *,
        allow_images: bool = True,
    ) -> str | list[dict]:
        """Format a user message with optional file/image attachments for OpenAI-compatible APIs."""
        if not attachments:
            return content
        if not isinstance(content, str):
            return content

        file_blocks: list[str] = []
        image_urls: list[str] = []
        omitted_image_notes: list[str] = []
        for att in attachments:
            if not isinstance(att, dict):
                continue
            att_type = att.get("type")
            if att_type == "file" and att.get("text"):
                name = str(att.get("name") or "attached_file")
                suffix = "\n[注：文件内容较长，已截断前段]" if att.get("truncated") else ""
                file_blocks.append(f'<attached_file name="{name}">\n{att["text"]}{suffix}\n</attached_file>')
            elif att_type == "image" and isinstance(att.get("data_url"), str) and att["data_url"].startswith("data:image/"):
                if allow_images:
                    image_urls.append(att["data_url"])
                else:
                    name = str(att.get("name") or "image")
                    omitted_image_notes.append(f"[已附图片：{name}（当前模型不支持直接看图，已省略图像数据）]")

        combined_text = content
        extra_blocks = [*file_blocks, *omitted_image_notes]
        if extra_blocks:
            prefix = f"{content}\n\n" if content.strip() else ""
            combined_text = prefix + "\n\n".join(extra_blocks)

        if not image_urls:
            return combined_text

        parts: list[dict] = []
        if combined_text.strip():
            parts.append({"type": "text", "text": combined_text})
        for url in image_urls:
            parts.append({"type": "image_url", "image_url": {"url": url}})
        return parts

    @staticmethod
    def _has_image_payload(payload: dict) -> bool:
        for msg in payload.get("messages") or []:
            content = msg.get("content")
            if isinstance(content, list) and any(
                isinstance(part, dict) and part.get("type") == "image_url"
                for part in content
            ):
                return True
        return False

    def _api_error(self, status_code: int, body_text: str, payload: dict) -> ProviderError:
        lowered = (body_text or "").lower()
        if (
            status_code in (400, 422)
            and self._has_image_payload(payload)
            and any(
                token in lowered
                for token in ("image_url", "multimodal", "vision", "unknown variant", "expected a string", "content must be")
            )
        ):
            return ProviderError(
                f"当前模型（{self.model}）不支持图片输入，请切换支持视觉（多模态）的模型后再试。",
                status_code=status_code,
            )
        return ProviderError(
            f"{self.name} API error: {status_code} - {body_text}",
            status_code=status_code,
        )

    def _convert_messages(self, messages: List[dict]) -> List[dict]:
        """Convert session messages to OpenAI API format."""
        from providers.catalog import classify_model_vision

        allow_images = classify_model_vision(self.model, provider_name=self.name) is not False
        raw = []
        for msg in messages:
            role = msg.get("role", "user")
            content = msg.get("content", "")

            if role == "system":
                raw.append({"role": "system", "content": content})
            elif role == "user":
                formatted = self._format_user_content(
                    content, msg.get("attachments"), allow_images=allow_images,
                )
                raw.append({"role": "user", "content": formatted})
            elif role == "assistant":
                tool_calls = msg.get("tool_calls")
                if tool_calls:
                    formatted = []
                    for tc in tool_calls:
                        tc_id, name, args_str = self._parse_tool_call(tc)
                        formatted.append({
                            "id": tc_id,
                            "type": "function",
                            "function": {"name": name, "arguments": args_str},
                        })
                    raw.append({
                        "role": "assistant",
                        "content": content or "",
                        "tool_calls": formatted,
                    })
                else:
                    raw.append({"role": "assistant", "content": content or ""})
            elif role == "tool":
                raw.append({
                    "role": "tool",
                    "tool_call_id": msg.get("tool_call_id", ""),
                    "content": str(content),
                })
        return raw

    @staticmethod
    def _parse_tool_call(tc) -> tuple[str, str, str]:
        """Parse a tool call dict/object into (id, name, arguments_json)."""
        if isinstance(tc, dict):
            if "function" in tc:
                func = tc.get("function", {})
                name = func.get("name", "")
                args_str = func.get("arguments", "{}")
            else:
                name = tc.get("name", "")
                args_str = tc.get("args", "{}")
            tc_id = tc.get("id") or f"call_{name}"
        else:
            name = getattr(tc, "name", "") or ""
            args_str = getattr(tc, "args", "{}")
            tc_id = getattr(tc, "id", None) or f"call_{name}"
        # Normalize non-string arguments to deterministic JSON string; keep
        # model-emitted raw strings verbatim for exact KV cache replay.
        if not isinstance(args_str, str):
            args_str = json.dumps(args_str, ensure_ascii=False, sort_keys=True)
        return tc_id, name, args_str

    @staticmethod
    def _normalize_usage(data: dict) -> dict | None:
        usage = data.get("usage")
        if not isinstance(usage, dict):
            return None
        prompt_details = usage.get("prompt_tokens_details") or {}
        cached = usage.get("prompt_cache_hit_tokens")
        if cached is None:
            cached = prompt_details.get("cached_tokens")
        missed = usage.get("prompt_cache_miss_tokens")
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        cached_tokens = int(cached or 0) if cached is not None else None
        missed_tokens = int(missed or 0) if missed is not None else (
            max(0, prompt_tokens - cached_tokens) if cached_tokens is not None else None
        )
        reasoning = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens")
        cost = usage.get("cost")
        if cost is None and isinstance(usage.get("cost_details"), dict):
            cost = usage["cost_details"].get("upstream_inference_cost")
        return {
            "input_tokens": prompt_tokens,
            "output_tokens": int(usage.get("completion_tokens") or 0),
            "total_tokens": int(usage.get("total_tokens") or 0),
            "cache_read_tokens": cached_tokens,
            "cache_miss_tokens": missed_tokens,
            "reasoning_tokens": int(reasoning or 0) if reasoning is not None else None,
            "cache_reported": cached is not None or missed is not None,
            "cost_usd": float(cost) if cost is not None else None,
        }

    def _parse_response(self, data: dict) -> LLMResponse:
        """Parse OpenAI-format response JSON into LLMResponse."""
        choice = data["choices"][0]
        msg = choice["message"]
        content = msg.get("content", "") or ""
        raw_calls = msg.get("tool_calls", []) or []
        tool_calls = []
        for tc in raw_calls:
            func = tc.get("function", {})
            tool_calls.append(ToolCall(
                id=tc.get("id", ""),
                name=func.get("name", ""),
                arguments=func.get("arguments", "{}"),
            ))
        return LLMResponse(
            content=content,
            tool_calls=tool_calls,
            finish_reason=str(choice.get("finish_reason") or ""),
            provider=self.name,
            model=self.model,
            request_id=str(data.get("id") or ""),
            usage=self._normalize_usage(data),
        )

    def _build_payload(self, messages: List[dict], tools: List[dict] = None, stream: bool = False) -> dict:
        payload = {
            "model": self.model,
            "messages": self._convert_messages(messages),
            "temperature": self.temperature,
        }
        if tools:
            payload["tools"] = sorted(
                tools,
                key=lambda t: str((t.get("function") or {}).get("name") or "") if isinstance(t, dict) else "",
            )
        if stream:
            payload["stream"] = True
            payload["stream_options"] = {"include_usage": True}
        return _canonicalize_json(payload)

    def _headers(self) -> dict:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    @staticmethod
    def _parse_stream_chunk(data: dict) -> LLMStreamChunk:
        choice = data.get("choices", [{}])[0]
        delta = choice.get("delta") or {}
        content_delta = delta.get("content") or ""
        tool_call_deltas = []

        for raw in delta.get("tool_calls") or []:
            function = raw.get("function") or {}
            tool_call_deltas.append(ToolCallDelta(
                index=raw.get("index", 0),
                id=raw.get("id") or "",
                name=function.get("name") or "",
                arguments=function.get("arguments") or "",
            ))

        return LLMStreamChunk(
            content_delta=content_delta,
            tool_call_deltas=tool_call_deltas,
            finish_reason=str(choice.get("finish_reason") or ""),
            usage=OpenAICompatibleProvider._normalize_usage(data),
            request_id=str(data.get("id") or ""),
        )

    def _fold_sse_body(self, raw_text: str) -> LLMResponse:
        """Fold an unexpected `text/event-stream` response to a non-streaming request (Alma PM-239)."""
        content_parts: list[str] = []
        tool_accum: dict[int, dict[str, str]] = {}
        usage = None
        finish_reason = ""
        request_id = ""
        for raw_line in raw_text.splitlines():
            line = raw_line.strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if not data or data == "[DONE]":
                continue
            try:
                parsed = json.loads(data)
            except json.JSONDecodeError:
                continue
            chunk = self._parse_stream_chunk(parsed)
            if chunk.content_delta:
                content_parts.append(chunk.content_delta)
            for tc_delta in chunk.tool_call_deltas:
                slot = tool_accum.setdefault(tc_delta.index, {"id": "", "name": "", "arguments": ""})
                if tc_delta.id:
                    slot["id"] = tc_delta.id
                if tc_delta.name:
                    slot["name"] += tc_delta.name
                if tc_delta.arguments:
                    slot["arguments"] += tc_delta.arguments
            if chunk.usage is not None:
                usage = chunk.usage
            if chunk.finish_reason:
                finish_reason = chunk.finish_reason
            if chunk.request_id:
                request_id = chunk.request_id
        tool_calls = [
            ToolCall(
                id=slot["id"] or f"call_{idx}",
                name=slot["name"],
                arguments=slot["arguments"],
            )
            for idx, slot in sorted(tool_accum.items())
            if slot["name"]
        ]
        return LLMResponse(
            content="".join(content_parts),
            tool_calls=tool_calls,
            usage=usage,
            model=self.model,
            provider=self.name,
            request_id=request_id,
            finish_reason=finish_reason,
        )

    def complete(
        self,
        messages: List[dict],
        tools: List[dict] = None,
        cancel_token: CancelToken | None = None,
    ) -> LLMResponse:
        payload = self._build_payload(messages, tools=tools)
        headers = self._headers()

        last_error = None
        # A4 batch 3: a non-streaming request cannot be interrupted mid-flight,
        # but a cancelled turn must not spend another request here.
        if cancel_token is not None and cancel_token.is_cancelled():
            raise RunCancelled(cancel_token.reason)
        for attempt in range(self.max_retries):
            if cancel_token is not None and cancel_token.is_cancelled():
                raise RunCancelled(cancel_token.reason)
            try:
                client = self._get_client()
                response = client.post("/chat/completions", headers=headers, json=payload)

                if response.status_code == 200:
                    content_type = str(response.headers.get("content-type") or "").lower()
                    raw_text = response.text
                    if "text/event-stream" in content_type or raw_text.lstrip().startswith("data:"):
                        return self._fold_sse_body(raw_text)
                    return self._parse_response(response.json())

                if is_retryable_status(response.status_code):
                    last_error = f"{self.name} API error: {response.status_code}"
                    logger.warning(f"[{self.name}] {last_error} — retry {attempt + 1}/{self.max_retries}")
                    _retry_pause(attempt, cancel_token)
                    continue

                raise self._api_error(response.status_code, response.text, payload)

            except httpx.TimeoutException:
                last_error = f"{self.name} API timeout"
                logger.warning(f"[{self.name}] {last_error} — retry {attempt + 1}/{self.max_retries}")
                _retry_pause(attempt, cancel_token)
            except httpx.ConnectError:
                last_error = f"{self.name} API connection error"
                logger.warning(f"[{self.name}] {last_error} — retry {attempt + 1}/{self.max_retries}")
                _retry_pause(attempt, cancel_token)

        if last_error and "timeout" in last_error:
            raise ProviderTimeout(last_error, retryable=True)
        if last_error and "connection" in last_error:
            raise ProviderConnectionError(last_error, retryable=True)
        raise ProviderError(f"{self.name} API failed after {self.max_retries} retries: {last_error}", retryable=True)

    def complete_stream(
        self,
        messages: List[dict],
        tools: List[dict] = None,
        cancel_token: CancelToken | None = None,
    ) -> Iterator[LLMStreamChunk]:
        payload = self._build_payload(messages, tools=tools, stream=True)
        headers = self._headers()

        last_error = None
        started = False  # once chunks were yielded, retrying would replay duplicate content
        if cancel_token is not None and cancel_token.is_cancelled():
            raise RunCancelled(cancel_token.reason)
        for attempt in range(self.max_retries):
            if cancel_token is not None and cancel_token.is_cancelled():
                raise RunCancelled(cancel_token.reason)
            try:
                client = self._get_client()
                with client.stream("POST", "/chat/completions", headers=headers, json=payload) as response:
                    if response.status_code == 200:
                        emitted_useful = False
                        for line in response.iter_lines():
                            # A4 batch 3: leaving the loop lets the `with`
                            # block close the streaming response immediately,
                            # so the provider really stops generating.
                            if cancel_token is not None and cancel_token.is_cancelled():
                                break
                            if isinstance(line, bytes):
                                line = line.decode("utf-8", errors="replace")
                            line = line.strip()
                            if not line.startswith("data:"):
                                continue
                            data = line[5:].strip()
                            if data == "[DONE]":
                                break
                            if not data:
                                continue
                            chunk = self._parse_stream_chunk(json.loads(data))
                            if chunk.content_delta or chunk.tool_call_deltas:
                                emitted_useful = True
                                started = True
                            yield chunk
                        if cancel_token is not None and cancel_token.is_cancelled():
                            return
                        if emitted_useful:
                            return
                        # Alma PM-004: HTTP 200 returning [DONE] with zero content/tool_calls
                        # must surface an error rather than finishing silently blank.
                        last_error = f"{self.name} 模型返回了空流响应，请重试或检查供应商状态。"
                        if not started and attempt + 1 < self.max_retries:
                            logger.warning(f"[{self.name}] empty stream - retry {attempt + 1}/{self.max_retries}")
                            _retry_pause(attempt, cancel_token)
                            continue
                        raise ProviderError(last_error, retryable=True)

                    if is_retryable_status(response.status_code):
                        response.read()
                        last_error = f"{self.name} API error: {response.status_code}"
                        logger.warning(f"[{self.name}] {last_error} - retry {attempt + 1}/{self.max_retries}")
                        _retry_pause(attempt, cancel_token)
                        continue

                    response.read()
                    raise self._api_error(response.status_code, response.text, payload)

            except httpx.TimeoutException:
                last_error = f"{self.name} API timeout"
                if started:
                    raise ProviderTimeout(f"{self.name} stream interrupted mid-response: {last_error}")
                logger.warning(f"[{self.name}] {last_error} - retry {attempt + 1}/{self.max_retries}")
                _retry_pause(attempt, cancel_token)
            except httpx.ConnectError:
                last_error = f"{self.name} API connection error"
                if started:
                    raise ProviderConnectionError(f"{self.name} stream interrupted mid-response: {last_error}")
                logger.warning(f"[{self.name}] {last_error} - retry {attempt + 1}/{self.max_retries}")
                _retry_pause(attempt, cancel_token)

        if last_error and "timeout" in last_error:
            raise ProviderTimeout(last_error, retryable=True)
        if last_error and "connection" in last_error:
            raise ProviderConnectionError(last_error, retryable=True)
        raise ProviderError(f"{self.name} API failed after {self.max_retries} retries: {last_error}", retryable=True)

    def get_name(self) -> str:
        return self.name
