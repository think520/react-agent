import hashlib
import inspect
import json
import logging
import os
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor

from core.prompt_blocks import (
    attach_kb_seed,
    attach_turn_context,
    build_turn_context_block,
)
from core.skills import SKILLS_PROMPT_MARKER
from core.hooks import (
    AFTER_TOOL,
    AFTER_TURN,
    BEFORE_TOOL,
    BEFORE_TURN,
    ToolGate,
    before_tool_gates,
    before_turn_results,
    dispatch,
)
from core.builtin_hooks import register_builtin_hooks
from core.cancellation import RunCancelled

from core.prompt_layout import mark_dynamic_tail
from tools.timeouts import run_with_timeout as run_with_tool_timeout, tool_timeout
from core.session_compactor import (
    Checkpoint,
    compute_sticky_compaction,
    repair_tool_pairing,
)
from core.tool_call_repair import normalize_tool_name, parse_and_repair_tool_args
from tools import TOOL_REGISTRY, get_tools_schema, execute_tool
from tools.base import ToolResult
from providers.stop_reason import was_truncated
from providers.types import LLMResponse, ToolCall

logger = logging.getLogger(__name__)

# Read-only tools may run concurrently (AG-2.3) and are de-duplicated by
# name + args (AG-2.4). Write tools and tools with side effects stay serial.
READ_ONLY_TOOLS = frozenset({
    "rag_search",
    "concept_map_query",
    "concept_map_status",
    "knowledge_status",
    "read_overflow_slice",
    "search_conversations",
    "read_conversation_page",
})

# Bounded thread pool for concurrent read-only tool execution (AG-2.3).
MAX_PARALLEL_TOOLS = 2
#: How long a duplicate read-only call waits for the first one (P1-7). Bounded so
#: a leaked claim can delay the optimisation but never hang a turn.
DEDUP_WAIT_SECONDS = 5.0


def _args_hash(args: dict) -> str:
    """Stable hash of a tool's arguments (for idempotent de-duplication)."""
    canonical = json.dumps(args, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _compute_result_summary(tool_name: str, result: ToolResult) -> str | None:
    """Return a short display string for a tool's success result, or None.

    The whitelist intentionally lives here (not in cli/) so the AgentLoop can
    attach a stable, display-friendly hint to the tool_end event without
    inverting the core→cli dependency graph. Add new entries sparingly:
    the summary must be derivable from the tool's own ToolResult.data and
    must be safe to surface in scrollback and future trace events.
    """
    if tool_name == "change_dir":
        cwd = result.data.get("cwd") if isinstance(result.data, dict) else None
        if cwd:
            return f"→ {cwd}"
    if tool_name == "http_request":
        status = result.data.get("status_code") if isinstance(result.data, dict) else None
        if status:
            return f"status {status}"
    return None


def _compute_run_metrics(tool_name: str, result: ToolResult) -> dict:
    """Return sanitized metrics that are safe to persist in chat history."""
    data = result.data if isinstance(result.data, dict) else {}
    if tool_name == "rag_search":
        results = data.get("results") if isinstance(data.get("results"), list) else []
        document_ids = {
            str(item.get("document_id"))
            for item in results
            if isinstance(item, dict) and item.get("document_id")
        }
        return {
            "hit_count": int(data.get("hit_count") or len(results)),
            "document_count": len(document_ids),
            "evidence_status": data.get("evidence_status"),
            "retrieval_mode": data.get("retrieval_mode"),
            "semantic_available": data.get("semantic_available"),
            # W2 降级可见性：原因与下一步一起进 operation，界面直接渲染。
            "semantic_reason": data.get("semantic_reason"),
            "fallback_from": data.get("fallback_from"),
        }
    if tool_name == "concept_map_query":
        concepts = data.get("concepts") if isinstance(data.get("concepts"), list) else []
        relationships = data.get("relationships") if isinstance(data.get("relationships"), list) else []
        return {
            "operation": data.get("operation"),
            "concept_count": len(concepts),
            "relationship_count": len(relationships),
            "found": data.get("found"),
        }
    return {}

LEGACY_BASE_SYSTEM_PROMPT = (
    "You are bobodan, an AI assistant running inside the bobodan CLI.\n"
    "Refer to yourself as 'bobodan' when needed.\n"
    "Do not call yourself Claude or any other assistant name.\n"
    "Keep replies concise, practical, and grounded in the current repository and tools."
)

BASE_SYSTEM_PROMPT_MARKER = "<!-- bobodan:base-prompt -->"

BASE_SYSTEM_PROMPT = """You are Bobodan, a local-first personal assistant with strong learning capabilities.

Your core strength is helping the user learn from their own materials:
- explain concepts with retrieved sources when available;
- turn notes and course materials into quizzes, review plans, and learning paths;
- track mastery and guide study progress;
- help organize personal study notes and review mistakes.

You can also help with general conversation, companionship, brainstorming, light entertainment, and everyday questions when the user is not asking for study-related work.

Follow the user's saved persona and tone preferences when available, but keep Bobodan's primary role as a learning-capable assistant.
Do not use decorative emoji by default.
Do not repeatedly call yourself a kitten or reintroduce the Bobodan character.
Unless the user asks for a playful style, be restrained, direct, and warm rather than roleplaying.
Do not invent facts about the user's local knowledge base. Use tools when current local data is needed.
Prefer one clear next step over a long menu.
Do not call yourself Claude or any other assistant name."""

MCP_PROMPT_MARKER = "<!-- bobodan:mcp-prompt -->"

# W1 E11：被输出上限截断时最多续写几次（保留可见前缀继续写，不重来）。
MAX_TRUNCATION_CONTINUES = 2

# W1 E11 / D4：探索预算用尽后进入**结算期** —— 不再开新的检索/探索，只把手上已有的收尾。
SETTLEMENT_ROUNDS = 3

SETTLEMENT_PROMPT_MARKER = "<!-- bobodan:settlement -->"

SETTLEMENT_PROMPT = (
    f"{SETTLEMENT_PROMPT_MARKER}\n"
    "探索预算已经用完，进入收尾阶段：\n"
    "- 不要再开始新的检索或探索；\n"
    "- 把已经拿到的证据收尾，直接给出最终回答；\n"
    "- 如果确实还缺关键信息，说明缺什么，而不是继续找。"
)

CONTINUATION_PROMPT_MARKER = "<!-- bobodan:continuation -->"

CONTINUATION_PROMPT = (
    f"{CONTINUATION_PROMPT_MARKER}\n"
    "你上一条回答因为输出长度上限被**截断**了，没有写完。\n"
    "请从中断处继续写，不要重复已经写过的内容，也不要重新开头。\n"
    "已经写出的最后一段是：\n"
    "…{tail}"
)


class AgentLoop:
    """ReAct agent loop implementation."""

    def __init__(self, llm_provider, session, skills_prompt: str | None = None,
                 mcp_prompt: str | None = None,
                 request_prompt: str | None = None,
                 tools_schema: list[dict] | None = None,
                 max_iterations: int | None = None,
                 trace_writer=None, allowed_tool_names=None, response_guard=None,
                 memory_injector=None, context_window: int | None = None, checkpoint=None,
                 cancel_token=None, kb_seed: str | None = None,
                 exploration_budget: int | None = None):
        self.llm = llm_provider
        self.session = session
        self.tools_schema = tools_schema if tools_schema is not None else get_tools_schema()
        self.max_iterations = max_iterations if max_iterations is not None else 8
        self.skills_prompt = skills_prompt
        self.mcp_prompt = mcp_prompt
        self.request_prompt = request_prompt
        # W1 E12：进循环前的预检索块，拼到**末尾 user 消息**上（不替代工具检索）。
        self.kb_seed = kb_seed
        # W1 E11 / D4：探索预算（默认给结算期留 3 轮），至少 1 轮。
        default_budget = max(1, self.max_iterations - SETTLEMENT_ROUNDS)
        self.exploration_budget = max(1, int(exploration_budget)) if exploration_budget else default_budget
        self.trace_writer = trace_writer
        self.allowed_tool_names = (
            frozenset(allowed_tool_names) if allowed_tool_names is not None else None
        )
        self.response_guard = response_guard
        self.memory_injector = memory_injector
        self.context_window = context_window
        self.checkpoint = checkpoint
        # A4 batch 3 (P0-1): cooperative cancellation. None means "not cancellable",
        # which is what CLI/test callers get until they opt in.
        self.cancel_token = cancel_token
        # Idempotent result cache for read-only tools within one turn (AG-2.4).
        self._tool_result_cache: dict[str, ToolResult] = {}
        # P1-7: the cache alone raced - two parallel identical calls both missed
        # it. A claimed key makes the duplicate wait instead of re-running.
        self._tool_cache_lock = threading.Lock()
        self._tool_claims: dict[str, threading.Event] = {}
        # P1-15 / P0-9: every run path builds a loop, so this is where the
        # built-in hooks (result ceiling, allowlist gate) actually get wired.
        register_builtin_hooks()

    def set_session(self, session) -> None:
        self.session = session

    def set_provider(self, llm_provider) -> None:
        """Swap the active LLM provider at runtime.

        The new provider is used for subsequent turns. Session message
        history is preserved (the previous turns remain in the session);
        the new model will see them as context.
        """
        self.llm = llm_provider

    def _remove_legacy_base_prompt(self) -> None:
        self.session.messages = [
            msg for msg in self.session.messages
            if not (
                msg.get("role") == "system"
                and (msg.get("content") or "").strip() == LEGACY_BASE_SYSTEM_PROMPT
            )
        ]

    def _inject_base_prompt(self) -> None:
        """Inject the stable Bobodan product identity prompt once per session."""
        for m in self.session.messages:
            if m.get("role") == "system" and BASE_SYSTEM_PROMPT_MARKER in (m.get("content") or ""):
                return
        tagged = f"{BASE_SYSTEM_PROMPT_MARKER}\n{BASE_SYSTEM_PROMPT}"
        self.session.add_message("system", tagged)

    def _inject_skills_prompt(self) -> None:
        """Inject skills system prompt if not already present.

        Uses a stable marker to detect whether the skills prompt has already
        been injected — regardless of other system messages (base prompt,
        restored session, etc.). This replaces the old "any system message
        exists" check which blocked injection after session restore.
        """
        if not self.skills_prompt:
            return
        # Check if skills prompt was already injected (by marker)
        for m in self.session.messages:
            if m.get("role") == "system" and SKILLS_PROMPT_MARKER in (m.get("content") or ""):
                return
        self.session.add_message("system", self.skills_prompt)

    def _inject_mcp_prompt(self) -> None:
        """Inject MCP system prompt (active server list) if not present."""
        if not self.mcp_prompt:
            return
        for m in self.session.messages:
            if m.get("role") == "system" and MCP_PROMPT_MARKER in (m.get("content") or ""):
                return
        # The marker is an HTML comment so it doesn't affect the
        # visible prompt but is stable for idempotency detection.
        tagged = f"{MCP_PROMPT_MARKER}\n{self.mcp_prompt}"
        self.session.add_message("system", tagged)

    def run(self, user_input: str) -> str:
        """Run one turn of the agent loop."""
        # Turn-scoped read-only tool cache: never leak stale results across turns.
        with self._tool_cache_lock:
            self._tool_result_cache.clear()
        final_response = ""
        for event in self.run_stream(user_input):
            if event.get("type") == "assistant_done":
                final_response = event.get("content", "")
        return final_response

    def run_stream(
        self,
        user_input: str,
        *,
        resume_tool_call_id: str | None = None,
        resume_tool_content: str = "",
        user_attachments: list[dict] | None = None,
    ) -> Iterator[dict]:
        """Run one turn and yield UI-friendly progress events.

        E4 resume: when resume_tool_call_id is set the turn continues from a
        previously paused ask_user call instead of starting a new user message.
        The answer is filled in as that call's tool result, so the model sees
        it in-protocol and the transcript keeps no synthetic user message.
        """
        # Turn-scoped read-only tool cache: never leak stale results across turns.
        with self._tool_cache_lock:
            self._tool_result_cache.clear()
        final_response = ""
        guard_messages: list[dict] = []
        turn_injections: list[dict] = []
        tool_history: list[dict] = []
        guard_retry_count = 0
        usage_records: list[dict] = []
        # W1 E11：截断续写状态（前缀 + 已续写次数 + 是否最终仍被截断）。
        truncated_prefix: list[str] = []
        truncation_continues = 0
        truncated = False
        # Wave C1：在流式生成中途被 RunCancelled 打断时保留已收到的半成品文本。
        in_flight_parts: list[str] = []
        try:
            if resume_tool_call_id is None:
                self._remove_legacy_base_prompt()
                self._inject_base_prompt()
                self._inject_skills_prompt()
                self._inject_mcp_prompt()
                # Plan A (A2): fold per-turn dynamic context (request_prompt,
                # before_turn hooks, memory_injector) onto the trailing user
                # message as an append-only ``turn_context`` field instead of
                # inserting and later deleting mid-history system messages.
                # This keeps every prior turn byte-identical for KV caching while
                # keeping ``message["content"]`` clean for UI display.
                turn_context_parts: list[str] = []
                prior_messages = list(self.session.messages)
                from core.prompt_blocks import (
                    dedupe_kb_seed_for_session,
                    is_block_already_in_session,
                )
                if self.request_prompt and self.request_prompt.strip():
                    marked_req = mark_dynamic_tail(self.request_prompt)
                    if not is_block_already_in_session(marked_req, prior_messages):
                        turn_context_parts.append(marked_req)
                turn_context_parts.extend(
                    before_turn_results(session=self.session, user_input=user_input)
                )
                if self.memory_injector is not None:
                    injected = self.memory_injector.before_turn(self.session, user_input)
                    if injected and not is_block_already_in_session(injected, prior_messages):
                        turn_context_parts.append(injected)
                # W1 E12 + Wave C1：预检索块随 turn_context 一并挂在末尾 user 消息上，
                # 发模型时通过 _project_turn_contexts() 逐字节稳定投射（保持 KV 缓存不变），
                # 同时保持 session.messages[*]["content"] 永存纯净用户原话，不污染气泡与标题。
                if self.kb_seed and self.kb_seed.strip():
                    deduped_seed = dedupe_kb_seed_for_session(self.kb_seed.strip(), prior_messages)
                    turn_context_parts.append(deduped_seed)
                turn_context = build_turn_context_block(turn_context_parts)
                self.session.add_message(
                    "user",
                    user_input,
                    attachments=user_attachments,
                    turn_context=turn_context or None,
                )
            else:
                # Prompts and injections are already persisted from the paused
                # turn; re-running them would duplicate the dynamic tail.
                self.session.add_tool_message(resume_tool_call_id, resume_tool_content)

            settlement_injected = False
            for iteration in range(self.max_iterations):
                # W1 E11 / D4：探索预算用尽 → 注入一次收尾指令（不再开新检索）。
                if not settlement_injected and iteration >= self.exploration_budget:
                    settlement_message = {"role": "system", "content": SETTLEMENT_PROMPT}
                    self.session.messages.append(settlement_message)
                    turn_injections.append(settlement_message)
                    settlement_injected = True
                    yield {"type": "settlement_started", "budget": self.exploration_budget}
                # A4 batch 3 (P0-1): the user pressed stop, or the client
                # disconnected and the grace period expired. End the turn here
                # instead of after the next (paid) request.
                if self.cancel_token is not None and self.cancel_token.is_cancelled():
                    yield from self._cancelled_events(final_response, usage_records)
                    return final_response
                in_flight_parts = []
                can_stream = self._can_stream_live(tool_history)
                live_threshold = 0 if settlement_injected else 96
                response, response_deltas, emitted_live = yield from self._complete_with_events(
                    emit_content=can_stream,
                    live_threshold_chars=live_threshold,
                    partial_collector=in_flight_parts,
                )
                if response.usage:
                    usage_records.append({
                        "request_id": response.request_id,
                        "provider": response.provider,
                        "model": response.model,
                        "usage": response.usage,
                    })

                if response.tool_calls:
                    # W1 E11 / D4：这一轮要调工具 → 若尚未流式发出正文，则文字以 narration 进过程块；
                    # 若长回复已流式发往正文（如先讲原理再弹 ask_user 卡片），不再重复发 narration。
                    if response.content and not emitted_live:
                        yield {
                            "type": "assistant_delta",
                            "content": response.content,
                            "call_role": "narration",
                        }
                    # Add assistant(tool_calls) FIRST — providers require this
                    # before the corresponding tool result messages.
                    tool_calls_data = [tc.to_dict() for tc in response.tool_calls]
                    self.session.add_message_with_tool_calls("assistant", response.content, tool_calls_data)

                    terminate_turn, pause_payload = yield from self._execute_tool_calls(
                        response.tool_calls, tool_history
                    )
                    if pause_payload:
                        # E4: the pending question IS this turn's final artefact.
                        # Pause any attached stream watchdog while waiting for user
                        # interaction (HTTP 409 confirmation / ask_user card).
                        wd = getattr(self.llm, "watchdog", None)
                        if wd is not None and callable(getattr(wd, "pause", None)):
                            wd.pause()
                        pause_event = {
                            "type": "assistant_done",
                            "content": final_response,
                            "termination_reason": "paused",
                            "usage_records": usage_records,
                            "pause": pause_payload,
                        }
                        yield pause_event
                        if self.trace_writer:
                            self.trace_writer.write(pause_event)
                        return final_response
                    if terminate_turn:
                        fallback = "本轮操作被安全策略终止。"
                        final_response = fallback
                        self.session.add_message("assistant", fallback)
                        yield {"type": "assistant_delta", "content": fallback, "call_role": "finish"}
                        term_event = {
                            "type": "assistant_done",
                            "content": fallback,
                            "termination_reason": "max_iter",
                            "usage_records": usage_records,
                        }
                        yield term_event
                        if self.trace_writer:
                            self.trace_writer.write(term_event)
                        return fallback

                    continue

                original_content = response.content or ""
                stitched_content = "".join(truncated_prefix) + original_content
                guard_overrode = False
                if self.response_guard:
                    # 红线：流式输出一旦已 yield 内容，不得从头重试（只可做非破坏性后置校验）。
                    effective_retry = (
                        int(getattr(self.response_guard, "max_retries", 1))
                        if emitted_live
                        else guard_retry_count
                    )
                    decision = self.response_guard.validate(
                        tool_history,
                        stitched_content,
                        effective_retry,
                    )
                    if not decision.allow and decision.correction_prompt and not emitted_live:
                        correction_message = {
                            "role": "system",
                            "content": decision.correction_prompt,
                        }
                        self.session.messages.append(correction_message)
                        guard_messages.append(correction_message)
                        guard_retry_count += 1
                        continue
                    if not decision.allow:
                        if emitted_live:
                            # 已向前端流式输出过正文时，不重头覆写；保留已发文本并记录最终核查结果。
                            response.content = decision.fallback_content or original_content
                        else:
                            response.content = decision.fallback_content
                            truncated_prefix = []
                            guard_overrode = True

                # W1 E11：被输出上限截断 → 保留可见前缀，接着写（不重来）。
                if not guard_overrode and was_truncated(response.finish_reason):
                    if truncation_continues < MAX_TRUNCATION_CONTINUES and response.content:
                        truncation_continues += 1
                        truncated_prefix.append(response.content)
                        continuation_message = {
                            "role": "system",
                            "content": CONTINUATION_PROMPT.format(tail=response.content[-400:]),
                        }
                        self.session.messages.append(continuation_message)
                        turn_injections.append(continuation_message)
                        yield {
                            "type": "assistant_truncated",
                            "continuing": True,
                            "continues": truncation_continues,
                        }
                        continue
                    # 到上限了：如实说明这次是被截断结束的，不假装写完了。
                    # （当前这段由下面的合并逻辑拼接，这里不能再加一次前缀，否则会重复。）
                    yield {"type": "assistant_truncated", "continuing": False}
                    truncated = True

                # 续写过就把前缀与续写合成**一条**回答（与流式 assistant_delta 完全一致）。
                prefix_text = "".join(truncated_prefix)
                truncated_prefix = []
                if prefix_text:
                    response.content = prefix_text + (response.content or "")

                if response.content and not emitted_live:
                    if guard_overrode or response.content != original_content:
                        if prefix_text and not guard_overrode and response.content == prefix_text + original_content:
                            safe_deltas = [prefix_text, *response_deltas] if response_deltas else [response.content]
                        else:
                            safe_deltas = [response.content]
                    else:
                        safe_deltas = response_deltas
                    for content_delta in safe_deltas:
                        if content_delta:
                            yield {"type": "assistant_delta", "content": content_delta, "call_role": "finish"}
                if response.content:
                    self.session.add_message("assistant", response.content)

                final_response = response.content
                done_event = {
                    "type": "assistant_done",
                    "content": response.content,
                    "termination_reason": "final_answer",
                    "usage_records": usage_records,
                    "guard_retries": guard_retry_count,
                    # W1 E11：续写用尽仍被截断 → 如实标注，界面可以据此提供"接着写"。
                    "truncated": truncated,
                }
                yield done_event
                if self.trace_writer:
                    self.trace_writer.write(done_event)
                return response.content

            fallback = "本轮工具调用次数过多，未能完成回答。请缩小问题范围后重试。"
            final_response = fallback
            self.session.add_message("assistant", fallback)
            yield {"type": "assistant_delta", "content": fallback, "call_role": "finish"}
            max_iter_event = {
                "type": "assistant_done",
                "content": fallback,
                "termination_reason": "max_iter",
                "usage_records": usage_records,
            }
            yield max_iter_event
            if self.trace_writer:
                self.trace_writer.write(max_iter_event)
        except RunCancelled:
            # A4 batch 3 + Wave C1: a provider (or a tool) may raise this mid-turn;
            # keep whatever partial content was already generated and mark it stopped,
            # never leaking internal reason strings like "user_stopped" into content.
            partial = final_response or ("".join(truncated_prefix) + "".join(in_flight_parts))
            if partial:
                self.session.add_message("assistant", partial)
                self.session.messages[-1]["stopped"] = True
                final_response = partial
            yield from self._cancelled_events(partial, usage_records)
            return final_response
        except Exception as exc:
            error_done = {
                "type": "assistant_done",
                "content": "",
                "termination_reason": "error",
                "usage_records": usage_records,
            }
            yield error_done
            if self.trace_writer:
                self.trace_writer.write(error_done)
                self.trace_writer.write({"type": "error", "error": str(exc)})
            raise
        finally:
            if guard_messages:
                self.session.messages = [
                    message for message in self.session.messages
                    if all(message is not guard_message for guard_message in guard_messages)
                ]
            if turn_injections:
                self.session.messages = [
                    message for message in self.session.messages
                    if all(message is not injection for injection in turn_injections)
                ]
            # after_turn hooks (usage accounting, title generation, learning
            # events) — AG-2.1. Dispatched once per turn, even on error/abort.
            try:
                dispatch(
                    AFTER_TURN,
                    session=self.session,
                    user_input=user_input,
                    final_response=final_response,
                    usage_records=usage_records,
                )
            except Exception:
                logger.exception("after_turn hook dispatch failed")

    def _execute_tool_calls(
        self, tool_calls: list[ToolCall], tool_history: list[dict]
    ) -> Iterator[dict]:
        """Execute a batch of tool calls (AG-2.2/AG-2.3/AG-2.4).

        Yields tool_start/tool_end events in model order. Read-only tools run
        concurrently on a small thread pool; write tools stay serial. Returns
        True when a before_tool hook requested turn termination.
        """
        schema_by_name = {
            str((item.get("function") or {}).get("name") or ""): item
            for item in (self.tools_schema or [])
            if isinstance(item, dict)
        }
        parsed: list[tuple[ToolCall, dict, str | None]] = []
        for tc in tool_calls:
            normalized_name = normalize_tool_name(tc.name, TOOL_REGISTRY.keys())
            if normalized_name != tc.name:
                tc = ToolCall(id=tc.id, name=normalized_name, arguments=tc.arguments)
            args, args_parse_error = parse_and_repair_tool_args(
                tc.arguments,
                schema=schema_by_name.get(tc.name),
            )
            parsed.append((tc, args, args_parse_error))
            logger.info(f"[AgentLoop] calling tool — id={tc.id!r} name={tc.name!r}")
            tool_start_event = {
                "type": "tool_start",
                "tool_call_id": tc.id,
                "tool_name": tc.name,
                "args": args,
            }
            yield tool_start_event
            if self.trace_writer:
                self.trace_writer.write(tool_start_event)

        results: list = [None] * len(parsed)
        read_only_indices = [
            i for i, (tc, _args, err) in enumerate(parsed)
            if err is None and tc.name in READ_ONLY_TOOLS
        ]

        if len(read_only_indices) > 1:
            with ThreadPoolExecutor(max_workers=MAX_PARALLEL_TOOLS) as pool:
                futures = {
                    pool.submit(self._run_single_tool, parsed[i][0], parsed[i][1]): i
                    for i in read_only_indices
                }
                for future in futures:
                    results[futures[future]] = future.result()
        else:
            for i in read_only_indices:
                results[i] = self._run_single_tool(parsed[i][0], parsed[i][1])

        for i, (tc, args, err) in enumerate(parsed):
            if results[i] is None:
                results[i] = self._run_single_tool(tc, args, args_parse_error=err)

        terminate = False
        pause_payload: dict | None = None
        for i, (tc, args, _err) in enumerate(parsed):
            result, elapsed, term = results[i]
            terminate = terminate or term
            if isinstance(result, ToolResult):
                tool_history.append({
                    "name": tc.name,
                    "ok": result.ok,
                    "data": result.data,
                })
                self._sync_session_state(tc.name, result)
                if result.pause_for_user:
                    # E4: deliberately leave this tool_call without a result.
                    # Only the loop knows the call id, so stamp it here; the web
                    # layer persists it and the resume fills this exact call.
                    pause_payload = {**result.pause_for_user, "tool_call_id": tc.id}
                else:
                    self.session.add_tool_message(tc.id, result.content)
                logger.info(f"[AgentLoop] tool result for id={tc.id!r}: {result.content[:200]!r}")
                for display_event in result.data.get("display_events", []):
                    yield {
                        **display_event,
                        "type": "specialist_event",
                        "event_type": display_event.get("type"),
                        "parent_tool_call_id": tc.id,
                        "parent_tool_name": tc.name,
                    }
                tool_end_event = {
                    "type": "tool_end",
                    "tool_call_id": tc.id,
                    "tool_name": tc.name,
                    "ok": result.ok,
                    "content": result.content,
                    "artifacts": result.artifacts,
                    "args": args,
                    "metrics": _compute_run_metrics(tc.name, result),
                    "elapsed": elapsed,
                    "result_summary": _compute_result_summary(tc.name, result),
                }
                yield tool_end_event
                if self.trace_writer:
                    self.trace_writer.write(tool_end_event)
            else:
                self.session.add_tool_message(tc.id, str(result))
                logger.info(f"[AgentLoop] tool result for id={tc.id!r}: {str(result)[:200]!r}")
                fallback_end_event = {
                    "type": "tool_end",
                    "tool_call_id": tc.id,
                    "tool_name": tc.name,
                    "ok": True,
                    "content": str(result),
                    "elapsed": elapsed,
                    "result_summary": None,
                }
                yield fallback_end_event
                if self.trace_writer:
                    self.trace_writer.write(fallback_end_event)
        return terminate, pause_payload

    def _run_single_tool(
        self,
        tc: ToolCall,
        args: dict,
        args_parse_error: str | None = None,
    ):
        """Execute one tool call with gates, hooks, and de-duplication.

        Returns (result, elapsed_seconds, terminate_flag).
        """
        start_ts = time.monotonic()
        # A4 batch 3 (P0-1): a cancelled turn must stop paying for tools. A tool
        # that already started is not killed (Python cannot), but nothing new
        # begins, and the skipped call is reported instead of silently missing.
        if self.cancel_token is not None and self.cancel_token.is_cancelled():
            return (
                ToolResult(
                    ok=False,
                    content="本轮已取消，工具未执行。",
                    data={"code": "cancelled"},
                ),
                time.monotonic() - start_ts,
                False,
            )
        if args_parse_error is not None:
            return (
                ToolResult(
                    ok=False,
                    content=(
                        f"Invalid tool arguments for {tc.name}: JSON parse error "
                        f"({args_parse_error}). Re-issue the tool call with valid JSON."
                    ),
                ),
                time.monotonic() - start_ts,
                False,
            )

        # before_tool hooks (allowlist gate, permissions, additional gating).
        # P1-15: the allowlist used to be an inline check; it now travels through
        # the registry as the built-in gate, with the per-run set passed as data.
        for gate in before_tool_gates(
            tool_name=tc.name,
            args=args,
            session=self.session,
            allowed=self.allowed_tool_names,
        ):
            if not gate.allow:
                return (
                    ToolResult(ok=False, content=gate.reason or f"Tool blocked: {tc.name}"),
                    time.monotonic() - start_ts,
                    gate.terminate,
                )

        # Idempotent de-duplication for read-only tools (AG-2.4).
        #
        # P1-7: this used to be a bare cache check. Two parallel identical calls
        # both passed it before either stored a result, so the same search ran
        # twice - it only looked correct because thread timing usually serialised
        # them. The first caller now *claims* the key and a duplicate waits for it.
        # The wait is bounded and fails open: a leaked claim costs the
        # optimisation, never the turn.
        cache_key = None
        claim = None
        if tc.name in READ_ONLY_TOOLS:
            cache_key = f"{tc.name}:{_args_hash(args)}"
            deadline = time.monotonic() + DEDUP_WAIT_SECONDS
            while True:
                with self._tool_cache_lock:
                    cached = self._tool_result_cache.get(cache_key)
                    if cached is not None:
                        return cached, 0.0, False
                    claim = self._tool_claims.get(cache_key)
                    if claim is None:
                        claim = threading.Event()
                        self._tool_claims[cache_key] = claim
                        break
                if time.monotonic() >= deadline:
                    claim = None  # fail open rather than wait forever
                    break
                claim.wait(timeout=DEDUP_WAIT_SECONDS)

        result = None
        try:
            # P0-2/P0-3: a tool with a declared budget runs on a worker so a hang
            # degrades into a structured result instead of holding the turn hostage.
            # (This wiring is what exposed the P1-7 de-duplication race above.)
            timeout = tool_timeout(tc.name)
            if timeout is None:
                result = execute_tool(
                    tc.name, args, session=self.session, cancel_token=self.cancel_token,
                )
            else:
                result = run_with_tool_timeout(
                    lambda: execute_tool(
                        tc.name, args, session=self.session, cancel_token=self.cancel_token,
                    ),
                    timeout,
                    tc.name,
                )

            # after_tool hooks (sanitize / audit / evidence state) — AG-2.1.
            for replacement in dispatch(
                AFTER_TOOL, tool_name=tc.name, args=args, result=result, session=self.session
            ):
                if isinstance(replacement, ToolResult):
                    result = replacement
        finally:
            if cache_key is not None:
                with self._tool_cache_lock:
                    if isinstance(result, ToolResult):
                        self._tool_result_cache[cache_key] = result
                    self._tool_claims.pop(cache_key, None)
                if claim is not None:
                    claim.set()  # wake the duplicates waiting on this key

        return result, time.monotonic() - start_ts, False

    @staticmethod
    def _project_turn_contexts(messages: list[dict]) -> list[dict]:
        """Project each user message's ``turn_context`` onto its model-visible content.

        Non-mutating: ``session.messages[*]["content"]`` remains clean for UI
        rendering, while the projected payload replays every historical turn's
        exact byte sequence for prefix KV caching.
        """
        projected: list[dict] = []
        for msg in messages:
            tc = msg.get("turn_context")
            if msg.get("role") == "user" and isinstance(tc, str) and tc:
                copied = dict(msg)
                copied["content"] = attach_turn_context(str(msg.get("content") or ""), tc)
                copied.pop("turn_context", None)
                projected.append(copied)
            else:
                projected.append(msg)
        return projected

    def _build_context(self) -> list[dict]:
        """Return the message list sent to the model for this turn.

        When a context window is configured, uses hysteresis (sticky) compaction
        so the [stable prefix + pinned checkpoint + recent tail] stays
        append-only between compaction sweeps for KV prefix caching (Plan A A4).
        History is never deleted here.
        """
        messages = self._project_turn_contexts(self.session.messages)
        if self.context_window is not None:
            # Never compact away the first 4 short turns unless truly oversized.
            effective_window = max(int(self.context_window), 64000) if len(messages) <= 8 else int(self.context_window)
            saved_cut = int(getattr(self.session, "compaction_cut_index", 0) or 0)
            saved_cp_dict = getattr(self.session, "compaction_checkpoint", None)
            active_cp = self.checkpoint or Checkpoint.from_dict(saved_cp_dict)
            messages, new_cut, new_cp = compute_sticky_compaction(
                messages,
                context_window=effective_window,
                cut_index=saved_cut,
                checkpoint=active_cp,
            )
            if new_cut != saved_cut or (
                new_cp is not None and saved_cp_dict is None and new_cut > 0
            ):
                if hasattr(self.session, "compaction_cut_index"):
                    self.session.compaction_cut_index = new_cut
                if hasattr(self.session, "compaction_checkpoint"):
                    self.session.compaction_checkpoint = (
                        new_cp.to_dict() if (new_cp and not new_cp.is_empty()) else None
                    )
                self.checkpoint = new_cp
        # P0-8 / P1-11: repair at the very last layer, on the payload the provider
        # actually sees. A dangling tool_call (pause without resume, exception
        # mid-tool) or an orphan tool response is a hard 400 from a strict API,
        # and this way no future projection change can reintroduce it.
        # Alma visionGate: fail-closed replay downgrade when a session switches to a
        # text-only model so historical image blocks never trigger HTTP 400.
        messages = self._downgrade_unsupported_vision_history(messages)
        return repair_tool_pairing(messages)

    def _downgrade_unsupported_vision_history(self, messages: list[dict]) -> list[dict]:
        from providers.catalog import classify_model_vision

        model_id = str(getattr(self.llm, "model", "") or "")
        provider_name = str(getattr(self.llm, "name", "") or "")
        if not model_id or classify_model_vision(model_id, provider_name=provider_name) is not False:
            return messages
        out: list[dict] = []
        for msg in messages:
            if msg.get("role") != "user":
                out.append(msg)
                continue
            content = msg.get("content")
            attachments = msg.get("attachments")
            changed = False
            notice_added = False
            next_msg = msg
            if isinstance(content, list) and any(
                isinstance(p, dict) and p.get("type") == "image_url" for p in content
            ):
                text_parts: list[str] = []
                omitted = 0
                for part in content:
                    if isinstance(part, dict) and part.get("type") == "image_url":
                        omitted += 1
                    elif isinstance(part, dict) and part.get("type") == "text":
                        text_parts.append(str(part.get("text") or ""))
                notice = f"[历史附图 {omitted} 张已省略：当前模型（{model_id}）不支持视觉输入]"
                text_parts.append(notice)
                next_msg = {**next_msg, "content": "\n\n".join(p for p in text_parts if p)}
                changed = True
                notice_added = True
            if isinstance(attachments, list) and any(
                isinstance(a, dict) and a.get("type") == "image" for a in attachments
            ):
                kept = [a for a in attachments if not (isinstance(a, dict) and a.get("type") == "image")]
                removed_count = len(attachments) - len(kept)
                if not notice_added:
                    base_text = str(next_msg.get("content") or "")
                    note = f"[历史附图 {removed_count} 张已省略：当前模型（{model_id}）不支持视觉输入]"
                    next_msg = {
                        **next_msg,
                        "content": f"{base_text}\n\n{note}".strip(),
                        "attachments": kept,
                    }
                else:
                    next_msg = {**next_msg, "attachments": kept}
                changed = True
            out.append(next_msg if changed else msg)
        return out

    def _provider_cancel_kwargs(self) -> dict:
        """Pass the cancel token only to providers that accept it.

        A4 batch 3: a provider that cannot be cancelled is worth saying out loud
        once, rather than silently pretending the stop button works.
        """
        if self.cancel_token is None:
            return {}
        target = getattr(self.llm, "complete_stream", None) or getattr(self.llm, "complete", None)
        try:
            parameters = inspect.signature(target).parameters
        except (TypeError, ValueError):
            return {}
        if "cancel_token" in parameters or any(
            parameter.kind is inspect.Parameter.VAR_KEYWORD
            for parameter in parameters.values()
        ):
            return {"cancel_token": self.cancel_token}
        logger.warning("Provider %r does not accept cancel_token", self.llm)
        return {}

    def _cancelled_events(self, content: str, usage_records: list) -> Iterator[dict]:
        """Terminate a turn because it was cancelled, not because it failed.

        P0-1: cancellation is not an error - the partial answer stays, and the
        reason travels so the UI can say "已取消" rather than "失败".
        """
        event = {
            "type": "assistant_done",
            "content": content or "",
            "termination_reason": "cancelled",
            "usage_records": usage_records,
        }
        yield event
        if self.trace_writer:
            self.trace_writer.write(event)

    def _can_stream_live(self, tool_history: list[dict]) -> bool:
        """True when prerequisite tool guards are already satisfied so tokens can stream live."""
        if self.response_guard is None:
            return True
        from service.evidence_policy import ConceptMapPolicy, LocalEvidencePolicy

        policies = getattr(self.response_guard, "policies", None)
        if policies is None:
            policies = [self.response_guard]
        for policy in policies:
            if isinstance(policy, LocalEvidencePolicy):
                # 只有在已有本地证据命中且不需要检查 no_hit 披露前缀时才直接流式输出。
                if not policy.is_satisfied(tool_history):
                    return False
            elif isinstance(policy, ConceptMapPolicy):
                if not policy._is_satisfied(tool_history):
                    return False
        return True

    def _complete_with_events(
        self,
        *,
        emit_content: bool = True,
        live_threshold_chars: int = 0,
        partial_collector: list[str] | None = None,
    ) -> Iterator[dict]:
        complete_stream = getattr(self.llm, "complete_stream", None)
        if not callable(complete_stream):
            response = self.llm.complete(
                self._build_context(),
                tools=self.tools_schema,
                **self._provider_cancel_kwargs(),
            )
            if response.content:
                if partial_collector is not None:
                    partial_collector.append(response.content)
                if emit_content and not response.tool_calls:
                    yield {"type": "assistant_delta", "content": response.content, "call_role": "finish"}
                    return response, [response.content], True
            return response, ([response.content] if response.content else []), False

        content_parts: list[str] = []
        pending_live: list[str] = []
        buffered_chars = 0
        emitted_live = False
        saw_tool_deltas = False
        tool_buffers: dict[int, dict[str, object]] = {}
        stream_usage = None
        request_id = ""
        stream_finish_reason = ""

        for chunk in complete_stream(
            self._build_context(),
            tools=self.tools_schema,
            **self._provider_cancel_kwargs(),
        ):
            if chunk.usage is not None:
                stream_usage = chunk.usage
            if chunk.request_id:
                request_id = chunk.request_id
            if getattr(chunk, "finish_reason", ""):
                stream_finish_reason = str(chunk.finish_reason)
            if chunk.tool_call_deltas:
                saw_tool_deltas = True
            if chunk.content_delta:
                content_parts.append(chunk.content_delta)
                if partial_collector is not None:
                    partial_collector.append(chunk.content_delta)
                if emit_content and not saw_tool_deltas:
                    if emitted_live:
                        yield {"type": "assistant_delta", "content": chunk.content_delta, "call_role": "finish"}
                    else:
                        pending_live.append(chunk.content_delta)
                        buffered_chars += len(chunk.content_delta)
                        if buffered_chars >= live_threshold_chars:
                            flushed = "".join(pending_live)
                            pending_live.clear()
                            if flushed:
                                emitted_live = True
                                yield {"type": "assistant_delta", "content": flushed, "call_role": "finish"}

            for delta in chunk.tool_call_deltas:
                buffer = tool_buffers.setdefault(delta.index, {
                    "id": "",
                    "name": "",
                    "arguments": [],
                })
                if delta.id:
                    buffer["id"] = delta.id
                if delta.name:
                    buffer["name"] = delta.name
                if delta.arguments:
                    buffer["arguments"].append(delta.arguments)

        tool_calls = []
        for index in sorted(tool_buffers):
            buffer = tool_buffers[index]
            name = str(buffer["name"])
            tool_calls.append(ToolCall(
                id=str(buffer["id"]) or f"call_{index}_{name}",
                name=name,
                arguments="".join(buffer["arguments"]),
            ))

        response = LLMResponse(
            content="".join(content_parts),
            tool_calls=tool_calls,
            provider=str(getattr(self.llm, "name", "") or ""),
            model=str(getattr(self.llm, "model", "") or ""),
            request_id=request_id,
            usage=stream_usage,
            # W1 E11：把 provider 的停止原因带上来（最后一个非空的）。
            finish_reason=stream_finish_reason,
        )
        return response, content_parts, emitted_live

    def _sync_session_state(self, tool_name: str, result: ToolResult) -> None:
        if tool_name == "change_dir":
            new_cwd = result.data.get("cwd")
            if new_cwd:
                self.session.cwd = os.path.abspath(new_cwd)
        elif tool_name == "web_research":
            research_id = result.data.get("web_research_id")
            if research_id:
                self.session.active_web_research_id = research_id
