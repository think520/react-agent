"""Deterministic tool call self-healing (adapted from Alma electron/tools/toolCallRepair.ts).

Repairs common LLM tool-calling formatting slips without burning a retry turn:
- Strips namespace prefixes such as `default_api:` or `functions.` when the base tool exists.
- Unwraps Markdown ```json ... ``` fences and double-encoded JSON strings.
- Safely coerces scalar types declared by the tool's JSON Schema (e.g. `"5"` -> `5`, `"true"` -> `True`).
- Drops explicit `None` values on optional (non-required) fields.

Security invariant: NEVER repairs, invents, or overrides server-injected runtime parameters
(`workspace`, `cwd`, `session`, `cancel_token`, `chat_session_id`, `research_session_id`,
`document_ids`, `preferred_document_ids`, `web_research_id`).
"""

from __future__ import annotations

import json
import re
from typing import Any, Iterable

_PROTECTED_INJECTED_KEYS = frozenset({
    "workspace",
    "cwd",
    "session",
    "cancel_token",
    "chat_session_id",
    "research_session_id",
    "document_ids",
    "preferred_document_ids",
    "web_research_id",
})

_NAMESPACE_PREFIXES = ("default_api:", "functions.", "tools.", "tool:")
_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*\r?\n([\s\S]*?)\r?\n\s*```\s*$", re.IGNORECASE)


def normalize_tool_name(name: str, registry_keys: Iterable[str]) -> str:
    """Strip common model-emitted namespace prefixes when the bare name is registered."""
    cleaned = (name or "").strip()
    if not cleaned:
        return cleaned
    known = set(registry_keys)
    if cleaned in known:
        return cleaned
    for prefix in _NAMESPACE_PREFIXES:
        if cleaned.startswith(prefix):
            bare = cleaned[len(prefix):].strip()
            if bare in known:
                return bare
    return cleaned


def _unwrap_json_text(raw: str) -> str:
    stripped = raw.strip()
    match = _FENCE_RE.match(stripped)
    if match:
        return match.group(1).strip()
    return stripped


def _coerce_value(value: Any, prop_schema: dict[str, Any]) -> Any:
    target_type = prop_schema.get("type")
    if isinstance(target_type, list):
        non_null = [t for t in target_type if t != "null"]
        target_type = non_null[0] if len(non_null) == 1 else None
    if not isinstance(target_type, str):
        return value

    if target_type == "integer":
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            text = value.strip()
            if re.fullmatch(r"-?\d+", text):
                return int(text)
        return value

    if target_type == "number":
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            text = value.strip()
            try:
                return float(text)
            except ValueError:
                return value
        return value

    if target_type == "boolean":
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered in {"true", "1", "yes"}:
                return True
            if lowered in {"false", "0", "no"}:
                return False
        return value

    if target_type == "string":
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return str(value)
        return value

    if target_type == "array":
        if isinstance(value, str):
            stripped = value.strip()
            if stripped.startswith("[") and stripped.endswith("]"):
                try:
                    decoded = json.loads(stripped)
                    if isinstance(decoded, list):
                        return decoded
                except json.JSONDecodeError:
                    pass
            if stripped:
                return [stripped]
        return value

    return value


def parse_and_repair_tool_args(
    raw_arguments: str | dict | None,
    schema: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], str | None]:
    """Parse tool arguments with deterministic repair; return `(args_dict, error_or_none)`."""
    parsed: Any
    if raw_arguments is None or raw_arguments == "":
        parsed = {}
    elif isinstance(raw_arguments, dict):
        parsed = dict(raw_arguments)
    elif isinstance(raw_arguments, str):
        candidate = _unwrap_json_text(raw_arguments)
        if not candidate:
            parsed = {}
        else:
            try:
                parsed = json.loads(candidate)
            except json.JSONDecodeError as exc:
                return {}, str(exc)
            # Handle double-encoded JSON strings (e.g. "\"{\\\"query\\\": \\\"x\\\"}\"")
            if isinstance(parsed, str):
                inner = _unwrap_json_text(parsed)
                try:
                    second = json.loads(inner)
                    if isinstance(second, dict):
                        parsed = second
                except json.JSONDecodeError:
                    pass
    else:
        return {}, "Tool arguments must be a JSON object."

    if not isinstance(parsed, dict):
        return {}, None

    params_schema = schema or {}
    if "function" in params_schema and isinstance(params_schema["function"], dict):
        params_schema = params_schema["function"].get("parameters") or {}
    properties = params_schema.get("properties") if isinstance(params_schema.get("properties"), dict) else {}
    required = set(params_schema.get("required") or [])

    repaired: dict[str, Any] = {}
    for key, value in parsed.items():
        if not isinstance(key, str):
            continue
        if key in _PROTECTED_INJECTED_KEYS:
            continue
        if value is None and key not in required:
            continue
        prop_schema = properties.get(key)
        if isinstance(prop_schema, dict):
            repaired[key] = _coerce_value(value, prop_schema)
        else:
            repaired[key] = value

    return repaired, None
