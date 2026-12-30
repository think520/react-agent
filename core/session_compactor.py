"""Checkpoint compaction for long sessions (AG-3.3).

Compaction is a pure context projection: history is never deleted. When a
session's estimated token count exceeds (context_window - output reserve), the
context is projected to [stable prefix + checkpoint + recent tail]. The
checkpoint is a structured summary (goal / progress / blockers / next steps)
that can be incrementally merged across compactions.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from core.token_budget import estimate_tokens  # P0-7: one shared estimator

DEFAULT_OUTPUT_RESERVE = 8192
#: Safe default window when a run does not configure one. Raised from 32k/16k
#: reserve so 3-4 short Chinese turns with RAG seed do not prematurely compact.
DEFAULT_CONTEXT_WINDOW = 64000
DEFAULT_TAIL_MESSAGES = 12

CHECKPOINT_MARKER = "<!-- bobodan:checkpoint -->"

# Skeleton the summarizer is asked to fill (deterministic structure).
SUMMARIZER_PROMPT = "\n".join([
    "Summarize the conversation so far into a compact checkpoint with exactly four fields:",
    "目标: <the user's current goal>",
    "进展: <what has been established so far>",
    "阻塞: <any open blockers, or 无>",
    "下一步: <the concrete next step>",
    "Keep it under 400 tokens and do not invent facts.",
])


def resolve_context_window(
    config: dict | None,
    *,
    model: str | None = None,
    provider_name: str | None = None,
    catalog: dict | None = None,
) -> int:
    """Compaction window for a run: explicit integer config, else active model's limit, else safe default."""
    agent_config = (config or {}).get("agent") or {}
    raw = agent_config.get("context_window")
    if raw is not None and not (isinstance(raw, str) and raw.strip().lower() in ("", "auto")):
        try:
            window = int(raw)
            if window > 0:
                return window
        except (TypeError, ValueError):
            pass

    if model or provider_name:
        try:
            from providers.catalog import resolve_model_context_window

            inferred = resolve_model_context_window(
                model or "",
                provider_name=provider_name or "",
                catalog=catalog,
            )
            if inferred is not None and inferred > 0:
                return inferred
        except Exception:
            pass

    return DEFAULT_CONTEXT_WINDOW

def estimate_messages_tokens(messages: Sequence[dict]) -> int:
    total = 0
    for message in messages:
        content = message.get("content")
        if isinstance(content, str):
            total += estimate_tokens(content)
    return total


def should_compact(
    messages: Sequence[dict],
    context_window: int,
    output_reserve: int = DEFAULT_OUTPUT_RESERVE,
) -> bool:
    """True when the context should be compacted to leave room for output."""
    budget = context_window - output_reserve
    if budget <= 0:
        budget = max(1, context_window // 2)
    return estimate_messages_tokens(messages) > budget


@dataclass
class Checkpoint:
    goal: str = ""
    progress: str = ""
    blockers: str = ""
    next_steps: str = ""
    summary: str = ""

    @staticmethod
    def from_summary(text: str) -> "Checkpoint":
        fields = {"目标": "", "进展": "", "阻塞": "", "下一步": ""}
        for line in (text or "").splitlines():
            line = line.strip()
            for key in fields:
                if line.startswith(key + ":") or line.startswith(key + "："):
                    fields[key] = line[len(key) + 1:].strip()
                    break
        checkpoint = Checkpoint(
            goal=fields["目标"],
            progress=fields["进展"],
            blockers=fields["阻塞"],
            next_steps=fields["下一步"],
        )
        if not any((checkpoint.goal, checkpoint.progress, checkpoint.blockers, checkpoint.next_steps)):
            checkpoint.summary = (text or "").strip()
        return checkpoint

    def merge(self, newer: "Checkpoint") -> "Checkpoint":
        """Incrementally merge a newer summary into this checkpoint."""
        progress_parts = [part for part in (self.progress, newer.progress) if part]
        return Checkpoint(
            goal=self.goal or newer.goal,
            progress="；".join(progress_parts),
            blockers=newer.blockers or self.blockers,
            next_steps=newer.next_steps or self.next_steps,
            summary=newer.summary or self.summary,
        )

    def to_message(self) -> dict:
        parts = []
        if self.goal:
            parts.append(f"目标: {self.goal}")
        if self.progress:
            parts.append(f"进展: {self.progress}")
        if self.blockers:
            parts.append(f"阻塞: {self.blockers}")
        if self.next_steps:
            parts.append(f"下一步: {self.next_steps}")
        if not parts and self.summary:
            parts.append(self.summary)
        return {"role": "system", "content": CHECKPOINT_MARKER + "\n" + "\n".join(parts)}

    def is_empty(self) -> bool:
        return not any((self.goal, self.progress, self.blockers, self.next_steps, self.summary))

    def to_dict(self) -> dict[str, str]:
        return {
            "goal": self.goal,
            "progress": self.progress,
            "blockers": self.blockers,
            "next_steps": self.next_steps,
            "summary": self.summary,
        }

    @staticmethod
    def from_dict(data: dict | None) -> "Checkpoint | None":
        if not isinstance(data, dict):
            return None
        cp = Checkpoint(
            goal=str(data.get("goal") or ""),
            progress=str(data.get("progress") or ""),
            blockers=str(data.get("blockers") or ""),
            next_steps=str(data.get("next_steps") or ""),
            summary=str(data.get("summary") or ""),
        )
        return None if cp.is_empty() else cp


#: Inserted for a tool call whose response never arrived (pause without resume,
#: or an exception mid-tool). A strict provider rejects the transcript without
#: it, so the loop backfills this instead of dropping the pair (P1-11).
INTERRUPTED_TOOL_RESULT = "[工具结果缺失：本轮被打断]"


def repair_tool_pairing(messages: Sequence[dict]) -> list[dict]:
    """Return a transcript a strict provider will accept (P0-8, P1-11).

    Two shapes are illegal and both used to reach the provider: a role=tool
    message whose parent assistant(tool_calls) is gone, and an
    assistant(tool_calls) whose responses never arrived. Orphans are dropped,
    missing responses are backfilled. Applied to the final payload, so it also
    protects against any future projection change.
    """
    repaired: list[dict] = []
    pending: list[str] = []

    def _flush() -> None:
        for call_id in pending:
            repaired.append({
                "role": "tool",
                "tool_call_id": call_id,
                "content": INTERRUPTED_TOOL_RESULT,
            })
        pending.clear()

    for message in messages:
        role = message.get("role")
        if role == "assistant":
            _flush()
            for call in message.get("tool_calls") or []:
                call_id = call.get("id")
                if call_id:
                    pending.append(call_id)
            repaired.append(message)
        elif role == "tool":
            call_id = message.get("tool_call_id")
            if call_id in pending:
                pending.remove(call_id)
                repaired.append(message)
            # else: an orphan response - dropped
        else:
            _flush()
            repaired.append(message)
    _flush()
    return repaired


def _tail_start(messages: Sequence[dict], tail: int) -> int:
    """Index where the kept tail starts, pulled back off a tool response.

    Slicing with rest[-tail:] could land on a tool response, keeping the
    response while dropping its parent assistant(tool_calls). The boundary
    therefore moves *earlier* until it is no longer a tool response.
    """
    if tail <= 0:
        return len(messages)
    start = max(0, len(messages) - tail)
    while start > 0 and messages[start].get("role") == "tool":
        start -= 1
    return start


def structural_checkpoint(dropped: Sequence[dict]) -> Checkpoint:
    """Extract a rich fact-preserving checkpoint from dropped messages by rule.

    Preserves stated goals, established assistant conclusions/facts (concise
    key lines and cited ``[Sxxxxxx]`` tags), tools used, and tool errors so
    important decisions never evaporate during compaction.
    """
    import re

    goal = ""
    next_steps = ""
    tools: list[str] = []
    facts: list[str] = []
    failures = 0
    for message in dropped:
        role = message.get("role")
        content = message.get("content")
        if role == "user" and isinstance(content, str) and content.strip():
            first_line = content.strip().splitlines()[0][:160]
            goal = first_line
        if role == "assistant":
            for call in message.get("tool_calls") or []:
                name = (call.get("function") or {}).get("name") or call.get("name")
                if name and name not in tools:
                    tools.append(str(name))
            if isinstance(content, str) and content.strip():
                # Preserve concise conclusion lines (prefer sentences with facts/citations/conclusions).
                lines = [ln.strip() for ln in content.splitlines() if ln.strip()]
                candidate = ""
                for ln in lines:
                    if ln.startswith(("#", "```", "|")):
                        continue
                    if any(marker in ln for marker in ("结论", "因此", "总结", "要点", "答案", "定义", "[S")):
                        candidate = ln[:140]
                        break
                if not candidate:
                    for ln in lines:
                        if not ln.startswith(("#", "```", "|")) and len(ln) >= 8:
                            candidate = ln[:140]
                            break
                if candidate:
                    # Strip heavy markdown markers to keep checkpoint compact.
                    candidate = re.sub(r"[*_`]+", "", candidate).strip()
                    if candidate and candidate not in facts:
                        facts.append(candidate)
        if role == "tool" and isinstance(content, str):
            head = content[:200].casefold()
            tail = content[-300:].casefold() if len(content) > 200 else ""
            if (
                head.startswith("[")
                or "error" in head
                or "失败" in head
                or "traceback" in tail
                or "error:" in tail
                or "失败" in tail
            ):
                failures += 1

    progress_parts: list[str] = []
    if facts:
        progress_parts.append("已确认结论：" + "；".join(facts[-4:]))
    if tools:
        progress_parts.append("已使用工具：" + "、".join(tools))
    progress = " | ".join(progress_parts)
    blockers = f"{failures} 条工具结果异常" if failures else ""
    if goal:
        next_steps = "继续当前目标；已保留关键结论供参考"
    return Checkpoint(goal=goal, progress=progress, blockers=blockers, next_steps=next_steps)


def summarize_checkpoint(dropped: Sequence[dict], llm=None) -> Checkpoint:
    """Summarize dropped messages with ``SUMMARIZER_PROMPT`` when an LLM is available,
    falling back deterministically to ``structural_checkpoint``."""
    if not dropped:
        return Checkpoint()
    if llm is None:
        return structural_checkpoint(dropped)
    lines: list[str] = []
    for msg in dropped[-16:]:
        role = str(msg.get("role") or "")
        content = msg.get("content")
        if role in ("user", "assistant") and isinstance(content, str) and content.strip():
            lines.append(f"{role}: {content.strip()[:500]}")
    if not lines:
        return structural_checkpoint(dropped)
    prompt = SUMMARIZER_PROMPT + "\n\n---\n" + "\n".join(lines)
    try:
        resp = llm.complete([{"role": "user", "content": prompt}])
        raw = resp.content if hasattr(resp, "content") else str(resp)
        cp = Checkpoint.from_summary(raw)
        if not cp.is_empty():
            return cp
    except Exception:
        pass
    return structural_checkpoint(dropped)


def project_context(
    messages: Sequence[dict],
    checkpoint: Checkpoint | None = None,
    tail: int = DEFAULT_TAIL_MESSAGES,
) -> list[dict]:
    """Project a message list to [stable prefix + checkpoint + recent tail].

    Does not mutate the input. Leading system messages are preserved (stable
    prefix), the checkpoint follows (dynamic), then the most recent tail.
    """
    rest = list(messages)
    system_msgs: list[dict] = []
    while rest and rest[0].get("role") == "system":
        system_msgs.append(rest.pop(0))

    # P0-8: the tail starts on a boundary a provider accepts, and the dropped
    # middle is replaced by a deterministic checkpoint instead of vanishing.
    start = _tail_start(rest, tail)
    if checkpoint is None or checkpoint.is_empty():
        checkpoint = structural_checkpoint(rest[:start])

    projected = list(system_msgs)
    if checkpoint is not None and not checkpoint.is_empty():
        projected.append(checkpoint.to_message())
    projected.extend(rest[start:])
    return projected


DEFAULT_LOW_WATERMARK_RATIO = 0.55


def _atomic_group_starts(messages: Sequence[dict]) -> list[int]:
    """Return start indices of atomic message groups in ``messages``.

    An ``assistant(tool_calls)`` message and its immediately following ``role=tool``
    responses form one atomic group so compaction never orphans a tool message.
    """
    starts: list[int] = []
    i = 0
    n = len(messages)
    while i < n:
        starts.append(i)
        msg = messages[i]
        if msg.get("role") == "assistant" and msg.get("tool_calls"):
            i += 1
            while i < n and messages[i].get("role") == "tool":
                i += 1
        else:
            i += 1
    return starts


def _align_cut_boundary(messages: Sequence[dict], cut_index: int) -> int:
    """Clamp and align ``cut_index`` so it never lands inside a tool-call group."""
    n = len(messages)
    idx = max(0, min(int(cut_index or 0), n))
    while idx > 0 and idx < n and messages[idx].get("role") == "tool":
        idx -= 1
    return idx


def _trim_giant_tool_payloads(messages: list[dict], budget: int) -> list[dict]:
    """Alma PM-248: projection-only trim for oversized tool results when a turn still overflows."""
    max_giant_tool_chars = max(2000, min(8000, budget * 2))
    trimmed: list[dict] = []
    changed = False
    for msg in messages:
        if (
            msg.get("role") == "tool"
            and isinstance(msg.get("content"), str)
            and len(msg["content"]) > max_giant_tool_chars
        ):
            raw = msg["content"]
            half = max_giant_tool_chars // 2 - 80
            clipped = (
                f"{raw[:half]}\n\n… [单轮超长工具输出在上下文投影中已裁剪 "
                f"{len(raw) - half * 2} 字符，原记录未删] …\n\n{raw[-half:]}"
            )
            trimmed.append({**msg, "content": clipped})
            changed = True
        else:
            trimmed.append(msg)
    return trimmed if changed else messages


def compute_sticky_compaction(
    messages: Sequence[dict],
    *,
    context_window: int,
    cut_index: int = 0,
    checkpoint: Checkpoint | None = None,
    output_reserve: int = DEFAULT_OUTPUT_RESERVE,
    low_watermark_ratio: float = DEFAULT_LOW_WATERMARK_RATIO,
) -> tuple[list[dict], int, Checkpoint | None]:
    """Hysteresis (sawtooth) context projection that preserves KV cache prefixes.

    Unlike sliding-window projection (which shifts ``rest[-tail:]`` on every
    step once over budget and causes 0% history cache hit), this pins a
    ``(cut_index, checkpoint)`` boundary and stays strictly append-only until
    the projected view crosses ``context_window - output_reserve`` again. When
    triggered, it advances ``cut_index`` in one batch down to
    ``low_watermark_ratio`` of the budget so subsequent turns stay cache-warm.
    """
    sys_count = 0
    while sys_count < len(messages) and messages[sys_count].get("role") == "system":
        sys_count += 1
    system_msgs = list(messages[:sys_count])
    rest = list(messages[sys_count:])

    safe_cut = _align_cut_boundary(rest, cut_index)
    active_cp = checkpoint if (checkpoint is not None and not checkpoint.is_empty()) else None

    def _assemble(cut: int, cp: Checkpoint | None) -> list[dict]:
        out = list(system_msgs)
        if cp is not None and not cp.is_empty():
            out.append(cp.to_message())
        out.extend(rest[cut:])
        return out

    projected = _assemble(safe_cut, active_cp)
    if not should_compact(projected, context_window, output_reserve=output_reserve):
        return projected, safe_cut, active_cp

    budget = context_window - output_reserve
    if budget <= 0:
        budget = max(1, context_window // 2)
    sys_tokens = estimate_messages_tokens(system_msgs)
    # Target low watermark for the kept tail (~55% of total budget) so the next
    # dozen+ turns append cleanly without re-compacting.
    target_tail_tokens = max(1, int(budget * low_watermark_ratio) - sys_tokens - 160)

    active_rest = rest[safe_cut:]
    group_starts = _atomic_group_starts(active_rest)
    if len(group_starts) <= 1:
        # Alma PM-248: a single giant turn can still overflow the context window even when
        # no older groups exist. Trim oversized tool payloads in projection only (disk untouched).
        return _trim_giant_tool_payloads(projected, budget), safe_cut, active_cp

    # Walk backward across atomic groups, always keeping at least the newest group.
    kept_tokens = 0
    keep_from_local = group_starts[-1]
    for idx in range(len(group_starts) - 1, -1, -1):
        g_start = group_starts[idx]
        g_end = group_starts[idx + 1] if idx + 1 < len(group_starts) else len(active_rest)
        g_tokens = estimate_messages_tokens(active_rest[g_start:g_end])
        if idx == len(group_starts) - 1:
            kept_tokens = g_tokens
            keep_from_local = g_start
            continue
        if kept_tokens + g_tokens <= target_tail_tokens:
            kept_tokens += g_tokens
            keep_from_local = g_start
        else:
            break

    # Ensure forward progress whenever there are >= 2 groups above watermark.
    if keep_from_local == 0 and len(group_starts) > 1:
        keep_from_local = group_starts[1]

    new_cut = safe_cut + keep_from_local
    newly_dropped = rest[safe_cut:new_cut]
    if newly_dropped:
        delta_cp = structural_checkpoint(newly_dropped)
        if active_cp is not None and not delta_cp.is_empty():
            new_cp: Checkpoint | None = active_cp.merge(delta_cp)
        elif not delta_cp.is_empty():
            new_cp = delta_cp
        else:
            new_cp = active_cp
    else:
        new_cp = active_cp

    final_projected = _assemble(new_cut, new_cp)
    if should_compact(final_projected, context_window, output_reserve=output_reserve):
        final_projected = _trim_giant_tool_payloads(final_projected, budget)
    return final_projected, new_cut, new_cp
