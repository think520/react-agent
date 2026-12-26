"""PreToolUse hook for deterministic safety guards and just-in-time doc reminders.

Supports both Claude Code (.claude/settings.json) and Antigravity (.agents/hooks.json).
Always fails open on malformed input; exits 0 with structured JSON decision on stdout.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

RETIRED_WRITE_PREFIXES = (
    "core/memory.py",
    "memory/store.py",
    "memory/search.py",
    "memory/daily.py",
    "rag/chunker.py",
    "rag/vector_store.py",
    "rag/embeddings.py",
    "graph/local_store.py",
    "graph/neo4j_store.py",
    "graph/store.py",
    "graph/schema.py",
    "cli/repl.py",
    "cli/markdown_render.py",
    "cli/tool_display.py",
    "wiki/",
    "service/wiki_maintenance.py",
    "tools/wiki_tools.py",
    ".bobodan/memory/",
    ".bobodan/daily/",
)

_FORCE_PUSH_RE = re.compile(
    r"\bgit\b[^;&|\n]*\bpush\b[^;&|\n]*(?:--force(?:-with-lease)?|\s-f\b)",
    re.IGNORECASE,
)

_WRITE_TOOLS = frozenset({"write", "edit", "multiedit", "write_file", "edit_file"})
_SHELL_TOOLS = frozenset({"bash", "run_command"})


def _normalize_repo_rel(raw_path: str) -> str | None:
    if not raw_path:
        return None
    try:
        p = Path(raw_path)
        if not p.is_absolute():
            p = (REPO_ROOT / p).resolve()
        else:
            p = p.resolve()
        return p.relative_to(REPO_ROOT.resolve()).as_posix()
    except Exception:
        cleaned = raw_path.replace("\\", "/").lstrip("./")
        return cleaned or None


def _is_retired_write_target(rel_path: str) -> str | None:
    lower = rel_path.lower()
    for prefix in RETIRED_WRITE_PREFIXES:
        if prefix.endswith("/"):
            if lower.startswith(prefix) or lower == prefix.rstrip("/"):
                return prefix
        elif lower == prefix:
            return prefix
    return None


def _already_notified(session_id: str, topic: str) -> bool:
    key = hashlib.sha256(f"{session_id}:{topic}".encode("utf-8")).hexdigest()[:16]
    marker = Path(tempfile.gettempdir()) / f"bobodan-hook-{key}.seen"
    if marker.exists():
        return True
    try:
        marker.write_text("1", encoding="utf-8")
    except OSError:
        pass
    return False


def evaluate_hook(payload: dict) -> dict:
    is_agy = "toolCall" in payload
    if is_agy:
        tc = payload.get("toolCall") or {}
        tool_name = str(tc.get("name") or "").lower()
        args = tc.get("args") or {}
        session_id = str(payload.get("conversationId") or "default")
        raw_path = str(args.get("Path") or args.get("TargetFile") or args.get("file_path") or "")
        command = str(args.get("CommandLine") or args.get("command") or "")
    else:
        tool_name = str(payload.get("tool_name") or "").lower()
        args = payload.get("tool_input") or {}
        session_id = str(payload.get("session_id") or "default")
        raw_path = str(args.get("file_path") or args.get("path") or "")
        command = str(args.get("command") or "")

    def deny(reason: str) -> dict:
        if is_agy:
            return {"decision": "deny", "reason": reason}
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }

    if tool_name in _WRITE_TOOLS:
        rel = _normalize_repo_rel(raw_path)
        if rel:
            hit = _is_retired_write_target(rel)
            if hit:
                return deny(
                    f"Blocked write to retired/read-only path '{rel}' (matches '{hit}'). "
                    "See scripts/check_architecture.py and AGENTS.md."
                )
            if not is_agy and rel.startswith("web/frontend/"):
                if not _already_notified(session_id, "frontend-design"):
                    return {
                        "hookSpecificOutput": {
                            "hookEventName": "PreToolUse",
                            "permissionDecision": "allow",
                            "additionalContext": (
                                "You are editing web/frontend/. Read docs/DESIGN.md "
                                "(visual tokens & hard constraints) and "
                                "docs/FRONTEND_UPGRADE_PLAN.md before introducing "
                                "new colors, spacing, or component patterns. Target is "
                                "Windows desktop; skip mobile acceptance unless requested."
                            ),
                        }
                    }

    if tool_name in _SHELL_TOOLS and command and _FORCE_PUSH_RE.search(command):
        return deny(
            "Blocked git force-push. Explicit user confirmation is required before "
            "force-pushing or rewriting pushed history."
        )

    return {"decision": "allow"} if is_agy else {}


def main() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            payload = {}
    except Exception:
        print("{}")
        return 0

    result = evaluate_hook(payload)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
