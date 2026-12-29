"""Register the specialist delegate tools for the web runtime (P1-16).

`cli/repl.py` registered delegate_doc_reader / delegate_triage /
delegate_planner at REPL start, so the same three specialists were simply
unavailable in the browser - the two front ends did not offer the same
capabilities. Registration is process-wide and idempotent; the calling session
travels with each tool call (tools.base.execute_tool), because a web process
runs turns concurrently and cannot close over one "current session".
"""

from __future__ import annotations

import logging
import threading

from agents.registry import SpecialistRegistry, register_builtin_specialists
from tools.agents import register_delegate_tools
from tools.base import TOOL_REGISTRY

logger = logging.getLogger(__name__)

DELEGATE_TOOL_NAMES = ("delegate_doc_reader", "delegate_triage", "delegate_planner")

_lock = threading.Lock()
_registered = False


def _live_app_config() -> dict:
    """Resolve live web config on demand instead of closing over startup config."""
    try:
        from web.backend.deps import get_config

        return get_config() or {}
    except Exception:
        return {}


def ensure_specialist_tools(config: dict | None = None) -> int:
    """Register the delegate tools once per process; returns the count live."""
    global _registered
    with _lock:
        if _registered and all(name in TOOL_REGISTRY for name in DELEGATE_TOOL_NAMES):
            return len(DELEGATE_TOOL_NAMES)
        section = (config or _live_app_config()).get("specialists") or {}
        try:
            registry: SpecialistRegistry = register_builtin_specialists(section)
            count = register_delegate_tools(registry, get_app_config=_live_app_config)
        except Exception:
            logger.exception("Specialist registration failed for the web runtime")
            return 0
        _registered = True
        logger.info("Registered %d specialist delegate tools for the web", count)
        return count
