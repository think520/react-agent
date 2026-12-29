"""AgentService — business logic for provider management, session persistence, and agent run.

Used by cli/repl.py. Returns structured dicts, no ANSI/HTML formatting.

NOTE: This is a Python app service, not a Web DTO layer. Methods like
create_provider() return live provider instances, and load_session() returns
Session objects. FastAPI routers should convert these to JSON summaries
themselves.

Session ownership: AgentService mutates the session passed to run_stream()
directly. Callers that need rollback (e.g. REPL timeout) must pass a copy.
"""

from __future__ import annotations

import os
import re
from typing import Any, Iterator

from service._result import err as _err, ok as _ok

_SESSION_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


class AgentService:
    """Stateless service: each method takes what it needs."""

    # --- Provider management ---

    @staticmethod
    def create_provider(config: dict, provider_name: str, model: str | None = None) -> dict[str, Any]:
        """Create an LLM provider instance from config.

        `model` overrides the provider's default model (P5G.4 model-level
        selection). Returns _ok(provider=<LLMProvider>) on success.
        """
        from providers.factory import ProviderFactory

        providers = config.get("llm", {}).get("providers") or {}
        provider_config = providers.get(provider_name)
        if not provider_config:
            available = sorted(providers.keys())
            return _err(
                f"Unknown provider '{provider_name}'. "
                f"Available: {', '.join(available) or '(none)'}"
            )

        agent_config = config.get("agent", {})
        try:
            provider = ProviderFactory.create(provider_config, agent_config, model=model)
        except Exception as e:
            return _err(f"Failed to create provider: {e}")

        return _ok(provider=provider)

    @staticmethod
    def list_providers(config: dict) -> dict[str, Any]:
        """List all configured providers with availability status.

        Returns _ok(providers=[{name, type, model, models, api_key_env,
        configured, is_default, ...}, ...]). `model` is the default model
        (back-compat); `models` is the selectable list (P5G.4).
        """
        from providers.catalog import BUILTIN_PRESETS, resolve_api_key, resolve_model_supports_vision

        providers_cfg = config.get("llm", {}).get("providers") or {}
        default_provider = config.get("llm", {}).get("default_provider", "")

        providers = []
        for name, cfg in providers_cfg.items():
            api_key_env = cfg.get("api_key_env", "")
            raw_models = cfg.get("models") or []
            model_default = cfg.get("model_default") or cfg.get("model") or ""
            preset = cfg.get("preset") or name
            preset_meta = BUILTIN_PRESETS.get(preset, {})
            supports_embedding = cfg.get("supports_embedding")
            if supports_embedding is None and "supports_embedding" in preset_meta:
                supports_embedding = preset_meta["supports_embedding"]
            embedding_note = cfg.get("embedding_note") or preset_meta.get("embedding_note", "")
            models = []
            for raw_model in raw_models:
                if not isinstance(raw_model, dict):
                    continue
                model_item = dict(raw_model)
                model_vision = resolve_model_supports_vision(
                    cfg, model_id=str(model_item.get("id") or ""), provider_name=name,
                )
                if model_vision is not None:
                    model_item["supports_vision"] = bool(model_vision)
                models.append(model_item)
            default_vision = resolve_model_supports_vision(
                cfg, model_id=model_default, provider_name=name,
            )
            entry: dict[str, Any] = {
                "name": name,
                "type": cfg.get("type", "unknown"),
                "model": model_default,
                "models": models,
                "api_key_env": api_key_env,
                "base_url": cfg.get("base_url", ""),
                "preset": preset,
                # 有 key 视为已配置；免 key 的本地服务（如 Ollama/LMStudio/vLLM）须至少配好 1 个模型，
                # 避免未安装/0 模型的本机占位模板被误标为“已配置”。
                "configured": bool(resolve_api_key(cfg)) or (
                    bool(cfg.get("keyless")) and bool(models or model_default)
                ),
                "is_default": name == default_provider,
            }
            if supports_embedding is not None:
                entry["supports_embedding"] = bool(supports_embedding)
            if default_vision is not None:
                entry["supports_vision"] = bool(default_vision)
            if embedding_note:
                entry["embedding_note"] = str(embedding_note)
            providers.append(entry)

        return _ok(providers=providers)

    # --- Session management ---

    @staticmethod
    def list_sessions(save_dir: str, kind: str = "chat") -> dict[str, Any]:
        """List saved sessions with metadata (W1 E14: filtered by category)."""
        from core.session import Session

        summaries = Session.list_session_summaries(save_dir, kind=kind)
        return _ok(sessions=summaries)

    @staticmethod
    def save_session(session, save_dir: str, name: str = "") -> dict[str, Any]:
        """Save a session to disk.

        Returns _ok(path=..., session_id=...).
        """
        from core.session import Session

        os.makedirs(save_dir, exist_ok=True)
        if name:
            session.name = name
            session.name_source = "manual"

        normalized = session.session_id
        if normalized.endswith(".json"):
            normalized = normalized[:-5]
        save_path = os.path.join(save_dir, f"{normalized}.json")

        session.save_to_file(save_path)
        return _ok(path=save_path, session_id=session.session_id)

    @staticmethod
    def load_session(query: str, save_dir: str) -> dict[str, Any]:
        """Resolve a session by fuzzy match (exact → prefix → name) and load from disk.

        Only matches against session_id/name from list_session_summaries —
        does NOT accept arbitrary file paths (prevents path traversal).

        Returns _ok(session=<Session>) on success.
        """
        from core.session import Session

        query = query.strip()
        if query.endswith(".json"):
            query = query[:-5]

        # 快路径：完整 UUID 直接打开 «save_dir/<id>.json»，不再为了找一个会话把**所有**会话 JSON
        # 解析一遍（每次发消息都会走这里，延迟随会话数线性增长，2026-11-11 审查）。
        # 只接受 UUID 形态（不含路径字符），防路径穿越的初衷不变；文件里的 id 必须对得上。
        if _SESSION_UUID.fullmatch(query):
            direct_path = os.path.join(save_dir, f"{query}.json")
            if os.path.isfile(direct_path):
                try:
                    session = Session.load_from_file(direct_path)
                except Exception as e:
                    return _err(f"Failed to load session: {e}", code="session_corrupt")
                if session.session_id == query:
                    return _ok(session=session)

        # W1 E14：**加载**不是列列表 —— 必须能看见所有类别，否则练习/复习的辅导会话
        # 会加载不到（这正是加了默认过滤后回归测试抓到的）。
        summaries = Session.list_session_summaries(save_dir, kind="all")
        if not summaries:
            return _err("No saved sessions found", code="session_not_found")

        # Exact match
        session_id = None
        for s in summaries:
            if s["session_id"] == query:
                session_id = s["session_id"]
                break

        # Prefix match
        if session_id is None:
            matches = [s for s in summaries if s["session_id"].startswith(query)]
            if len(matches) == 1:
                session_id = matches[0]["session_id"]
            elif len(matches) > 1:
                return _err(f"Ambiguous session ID prefix '{query}', matches {len(matches)} sessions", code="session_ambiguous")

        # Name match (case-insensitive)
        if session_id is None:
            name_matches = [s for s in summaries if query.lower() in s["name"].lower()]
            if len(name_matches) == 1:
                session_id = name_matches[0]["session_id"]
            elif len(name_matches) > 1:
                return _err(f"Ambiguous name '{query}', matches {len(name_matches)} sessions", code="session_ambiguous")

        if session_id is None:
            return _err(f"Session not found: {query}", code="session_not_found")

        load_path = os.path.join(save_dir, f"{session_id}.json")
        try:
            session = Session.load_from_file(load_path)
        except Exception as e:
            return _err(f"Failed to load session: {e}", code="session_corrupt")

        return _ok(session=session)

    @staticmethod
    def rename_session(query: str, save_dir: str, name: str) -> dict[str, Any]:
        result = AgentService.load_session(query, save_dir)
        if not result["ok"]:
            return result
        session = result["session"]
        session.name = name.strip()
        session.name_source = "manual"
        return AgentService.save_session(session, save_dir)

    @staticmethod
    def delete_session(query: str, save_dir: str) -> dict[str, Any]:
        result = AgentService.load_session(query, save_dir)
        if not result["ok"]:
            return result
        session = result["session"]
        path = os.path.join(save_dir, f"{session.session_id}.json")
        try:
            os.remove(path)
        except OSError as exc:
            return _err(f"Failed to delete session: {exc}", code="session_delete_failed")
        return _ok(session_id=session.session_id)

    # --- Agent run ---

    @staticmethod
    def run_stream(
        session,
        user_input: str,
        provider,
        skills_prompt: str | None = None,
        mcp_prompt: str | None = None,
        request_prompt: str | None = None,
        trace_writer=None,
        tools_schema: list[dict] | None = None,
        allowed_tool_names: set[str] | frozenset[str] | None = None,
        response_guard=None,
        memory_injector=None,
        context_window: int | None = None,
        cancel_token=None,
        resume_tool_call_id: str | None = None,
        resume_tool_content: str = "",
        kb_seed: str | None = None,
        exploration_budget: int | None = None,
        user_attachments: list[dict] | None = None,
    ) -> Iterator[dict]:
        """Create an AgentLoop and return its event stream iterator.

        The caller is responsible for threading, timeouts, and UI rendering.
        The session is mutated directly — callers needing rollback must pass a copy.

        Yields events: assistant_delta, tool_start, tool_end, specialist_event, assistant_done.
        """
        from core.agent_loop import AgentLoop
        from core.runtime import guard_provider

        guarded_provider = guard_provider(provider)
        agent = AgentLoop(
            guarded_provider,
            session,
            skills_prompt=skills_prompt,
            mcp_prompt=mcp_prompt,
            request_prompt=request_prompt,
            # W1 E12：预检索块（拼到末尾 user 消息，不替代工具检索）。
            kb_seed=kb_seed,
            trace_writer=trace_writer,
            tools_schema=tools_schema,
            allowed_tool_names=allowed_tool_names,
            response_guard=response_guard,
            memory_injector=memory_injector,
            # P0-8: without this the compaction threshold never fired.
            context_window=context_window,
            # W1 E11 / D4：探索预算可由配置覆盖；没配就沿用 AgentLoop 的默认
            # （max_iterations - SETTLEMENT_ROUNDS）。
            exploration_budget=exploration_budget,
            cancel_token=cancel_token,
        )
        return agent.run_stream(
            user_input,
            resume_tool_call_id=resume_tool_call_id,
            resume_tool_content=resume_tool_content,
            user_attachments=user_attachments,
        )
