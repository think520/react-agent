from __future__ import annotations

import json
import os
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Optional

from core.atomic_io import atomic_write_json

_SESSION_LOCKS_GUARD = threading.Lock()
_SESSION_LOCKS: dict[str, threading.RLock] = {}

_SUMMARY_CACHE_LOCK = threading.Lock()
_SUMMARY_CACHE_LIMIT = 4096
# Maps normalized session file path -> (st_size, st_mtime_ns, summary_dict)
_SUMMARY_CACHE: dict[str, tuple[int, int, dict]] = {}


def _canonical_session_key(key: str | os.PathLike[str]) -> str:
    raw = os.fspath(key)
    if os.sep in raw or "/" in raw or raw.endswith(".json"):
        return os.path.normcase(os.path.abspath(raw))
    return raw.strip()


def session_write_lock(key: str | os.PathLike[str]) -> threading.RLock:
    """Return a re-entrant per-session write mutex keyed by session path or ID."""
    canonical = _canonical_session_key(key)
    with _SESSION_LOCKS_GUARD:
        lock = _SESSION_LOCKS.get(canonical)
        if lock is None:
            lock = threading.RLock()
            _SESSION_LOCKS[canonical] = lock
        return lock


def clear_session_summary_cache(save_dir: str | os.PathLike[str] | None = None) -> None:
    """Evict cached ``list_session_summaries`` projections (all or for one directory)."""
    with _SUMMARY_CACHE_LOCK:
        if save_dir is None:
            _SUMMARY_CACHE.clear()
            return
        prefix = os.path.normcase(os.path.abspath(os.fspath(save_dir)))
        for key in list(_SUMMARY_CACHE.keys()):
            if os.path.dirname(key) == prefix:
                _SUMMARY_CACHE.pop(key, None)


def _invalidate_summary_cache_path(path: str | os.PathLike[str]) -> None:
    key = os.path.normcase(os.path.abspath(os.fspath(path)))
    with _SUMMARY_CACHE_LOCK:
        _SUMMARY_CACHE.pop(key, None)


@dataclass
class Session:
    session_id: str
    cwd: str
    workspace_root: str = ""
    messages: list[dict] = field(default_factory=list)
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    last_active: str = field(default_factory=lambda: datetime.now().isoformat())
    max_messages: Optional[int] = None
    name: str = ""
    name_source: str = "fallback"
    library_id: str | None = None
    provider_name: str | None = None
    model_name: str | None = None
    # W1 E14：会话类别。练习/复习的辅导会话也是 chat 会话（同样的流式通道），
    # 但它们不该出现在主会话列表里 —— 用户会看到一堆自己没开过的会话。
    # 老会话文件没有这个字段，一律当作 "chat"。
    kind: str = "chat"
    # Plan A (A4): sticky compaction boundary pinned across turns so KV cache
    # stays append-only between hysteresis compaction sweeps.
    compaction_cut_index: int = 0
    compaction_checkpoint: Optional[dict] = None

    @staticmethod
    def new(cwd: str, max_messages: Optional[int] = None) -> "Session":
        return Session(
            session_id=str(uuid.uuid4()),
            cwd=cwd,
            workspace_root=cwd,
            max_messages=max_messages,
        )

    def _trim_messages(self) -> None:
        if not self.max_messages or self.max_messages <= 0 or len(self.messages) <= self.max_messages:
            return

        # Preserve leading system message(s)
        system_msgs = []
        rest = self.messages
        while rest and rest[0].get("role") == "system":
            system_msgs.append(rest[0])
            rest = rest[1:]

        budget = self.max_messages - len(system_msgs)
        if budget <= 0:
            self.messages = system_msgs
            return

        # Group messages into "turns" to avoid splitting tool call groups.
        # A tool call group = assistant(tool_calls) + its matching tool messages.
        # We keep groups atomic: either the whole group stays or it's removed.
        groups = self._group_messages(rest)

        # Trim from the oldest groups first
        trimmed = []
        used = 0
        for group in reversed(groups):
            group_size = len(group)
            if used + group_size <= budget:
                trimmed = group + trimmed
                used += group_size
            else:
                break  # can't fit this group, stop

        dropped_count = max(0, len(rest) - len(trimmed))
        if dropped_count and self.compaction_cut_index > 0:
            self.compaction_cut_index = max(0, self.compaction_cut_index - dropped_count)
        self.messages = system_msgs + trimmed

    def _group_messages(self, messages: list[dict]) -> list[list[dict]]:
        """Split messages into atomic groups.

        Each group is either:
        - A single non-tool message (user, assistant without tool_calls)
        - An assistant(tool_calls) message followed by its matching tool messages
        """
        groups: list[list[dict]] = []
        i = 0
        while i < len(messages):
            msg = messages[i]
            if msg.get("role") == "assistant" and msg.get("tool_calls"):
                # Start of a tool call group: assistant + all matching tool messages
                group = [msg]
                i += 1
                while i < len(messages) and messages[i].get("role") == "tool":
                    group.append(messages[i])
                    i += 1
                groups.append(group)
            else:
                groups.append([msg])
                i += 1
        return groups

    def add_message(
        self,
        role: str,
        content: str,
        *,
        attachments: list[dict] | None = None,
        turn_context: str | None = None,
    ) -> None:
        msg: dict = {"role": role, "content": content}
        if attachments:
            msg["attachments"] = attachments
        if turn_context:
            msg["turn_context"] = turn_context
        self.messages.append(msg)
        self.last_active = datetime.now().isoformat()
        self._trim_messages()

    def add_failed_message(
        self,
        role: str,
        content: str,
        error: str,
        code: str = "run_failed",
        retry_input: str | None = None,
    ) -> None:
        """记下"这一轮失败了"。

        2026-09-28 审查 F06：失败如果只发进 SSE 流、不写进会话，刷新或重开会话后这一轮
        就像没发生过（用户只看到自己那句提问）。失败也是历史的一部分，要留在会话里。
        """
        self.messages.append({
            "role": role,
            "content": content,
            "failed": True,
            "error": error,
            "error_code": code,
            "retry_input": retry_input,
        })
        self.last_active = datetime.now().isoformat()
        self._trim_messages()

    def remove_failed_turn_for_retry(self, user_input: str) -> bool:
        """Remove the persisted failed turn before replaying its user input.

        A failed run may have left tool-call messages between the user's
        message and the failure marker. Removing the whole tail keeps the
        provider context valid and prevents a retry from appending the same
        user message twice.
        """
        target = str(user_input)
        failed_index = None
        for index in range(len(self.messages) - 1, -1, -1):
            message = self.messages[index]
            if message.get("role") != "assistant" or not message.get("failed"):
                continue
            # 独立审查（2026-09-30）：必须是**显式**匹配。原来 `retry_input is None`
            # 会匹配任意失败标记，再向后找"内容相同"的 user 消息删掉中间整段 —— 任何
            # 漏传 retry_input 的调用者都会顺手删掉不相干的一轮。记不上就什么都不动。
            if str(message.get("retry_input") or "") != target:
                continue
            failed_index = index
            break
        if failed_index is None:
            return False

        from core.prompt_blocks import strip_kb_seed

        user_index = None
        for index in range(failed_index - 1, -1, -1):
            message = self.messages[index]
            if message.get("role") == "user" and strip_kb_seed(str(message.get("content") or "")) == target:
                user_index = index
                break
        if user_index is None:
            # A provider can fail before AgentLoop appends the user message.
            # There is still a retryable failure marker, but no duplicate user
            # turn to remove.
            del self.messages[failed_index]
            self.last_active = datetime.now().isoformat()
            return True

        del self.messages[user_index:failed_index + 1]
        self.last_active = datetime.now().isoformat()
        return True

    def add_message_with_tool_calls(self, role: str, content: str, tool_calls: list) -> None:
        msg = {"role": role, "content": content, "tool_calls": tool_calls}
        self.messages.append(msg)
        self.last_active = datetime.now().isoformat()
        self._trim_messages()

    def add_tool_message(self, tool_call_id: str, content: str) -> None:
        self.messages.append({
            "role": "tool",
            "tool_call_id": tool_call_id,
            "content": content,
        })
        self.last_active = datetime.now().isoformat()
        self._trim_messages()

    def save_to_file(self, path: str) -> None:
        # P1-8 + Wave C2: serialize per-session writes under a re-entrant mutex,
        # write atomically with fsync+replace, and drop any stale summary projection.
        with session_write_lock(path):
            atomic_write_json(path, asdict(self))
            _invalidate_summary_cache_path(path)

    @staticmethod
    def load_from_file(path: str) -> "Session":
        with session_write_lock(path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        if "max_messages" not in data:
            data["max_messages"] = None
        if "workspace_root" not in data:
            data["workspace_root"] = data.get("cwd", "")
        if "name" not in data:
            data["name"] = ""
        if "name_source" not in data:
            data["name_source"] = "manual" if data.get("name") else "fallback"
        if "library_id" not in data:
            data["library_id"] = None
        if "provider_name" not in data:
            data["provider_name"] = None
        if "model_name" not in data:
            data["model_name"] = None
        if not data.get("kind"):
            data["kind"] = "chat"
        if "compaction_cut_index" not in data:
            data["compaction_cut_index"] = 0
        if "compaction_checkpoint" not in data:
            data["compaction_checkpoint"] = None
        return Session(**data)

    @staticmethod
    def list_sessions(save_dir: str) -> list[str]:
        if not os.path.exists(save_dir):
            return []
        sessions = []
        for file_name in os.listdir(save_dir):
            if file_name.endswith(".json"):
                sessions.append(file_name[:-5])
        return sorted(sessions)

    @staticmethod
    def list_session_summaries(save_dir: str, kind: str = "chat") -> list[dict]:
        """Return session metadata sorted by last_active descending.

        Uses a ``(size, mtime_ns)`` projection cache keyed by normalized file path
        so repeated sidebar listings avoid re-reading and re-parsing unchanged
        session JSON files.

        W1 E14: «kind» filters by session category — the default is the main chat
        list, which must not contain practice/review tutor sessions. Pass
        «kind="all"» when you really want everything.
        """
        if not os.path.isdir(save_dir):
            return []
        dir_key = os.path.normcase(os.path.abspath(save_dir))
        seen_keys: set[str] = set()
        summaries: list[dict] = []
        try:
            entries = list(os.scandir(save_dir))
        except OSError:
            return []

        for entry in entries:
            if not entry.name.endswith(".json") or not entry.is_file():
                continue
            path = entry.path
            cache_key = os.path.normcase(os.path.abspath(path))
            seen_keys.add(cache_key)
            try:
                st = entry.stat()
                sig_size = int(st.st_size)
                sig_mtime = int(st.st_mtime_ns)
            except OSError:
                continue

            cached_summary: dict | None = None
            with _SUMMARY_CACHE_LOCK:
                hit = _SUMMARY_CACHE.get(cache_key)
                if hit is not None and hit[0] == sig_size and hit[1] == sig_mtime:
                    cached_summary = dict(hit[2])

            if cached_summary is None:
                try:
                    with open(path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                except (json.JSONDecodeError, OSError):
                    continue
                if not isinstance(data, dict):
                    continue
                record_kind = data.get("kind") or "chat"
                projection = {
                    "session_id": data.get("session_id", entry.name[:-5]),
                    "name": data.get("name", ""),
                    "kind": record_kind,
                    "name_source": data.get(
                        "name_source", "manual" if data.get("name") else "fallback"
                    ),
                    "created_at": data.get("created_at", ""),
                    "last_active": data.get("last_active", ""),
                    "message_count": len(data.get("messages", [])),
                    "library_id": data.get("library_id"),
                    "provider_name": data.get("provider_name"),
                    "model_name": data.get("model_name"),
                }
                with _SUMMARY_CACHE_LOCK:
                    if len(_SUMMARY_CACHE) >= _SUMMARY_CACHE_LIMIT:
                        # Drop oldest ~25% to bound memory in long-lived servers.
                        for victim in list(_SUMMARY_CACHE.keys())[: _SUMMARY_CACHE_LIMIT // 4]:
                            _SUMMARY_CACHE.pop(victim, None)
                    _SUMMARY_CACHE[cache_key] = (sig_size, sig_mtime, projection)
                cached_summary = dict(projection)

            if kind != "all" and cached_summary["kind"] != kind:
                continue
            summaries.append(cached_summary)

        # Prune cache entries for deleted files in this directory.
        with _SUMMARY_CACHE_LOCK:
            for key in list(_SUMMARY_CACHE.keys()):
                if os.path.dirname(key) == dir_key and key not in seen_keys:
                    _SUMMARY_CACHE.pop(key, None)

        summaries.sort(key=lambda s: s["last_active"], reverse=True)
        return summaries
