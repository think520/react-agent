"""Shared evaluation infrastructure for W1-QUALITY-01 and end-to-end benchmarks.

Provides:
- Hard call/token BudgetGuard around any LLMProvider
- Safe config & provider loader (dotenv explicit path, zero secret leakage)
- Prompt SHA-256 fingerprinting
- JSONL read/write helpers
- Isolated workspace builder from a corpus directory (FTS5-ready, no network)
- Runtime cache reset helper (including tools.rag_search._config_cache)
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Sequence

REPO_ROOT = Path(__file__).resolve().parents[1]


def ensure_repo_on_path() -> None:
    root = str(REPO_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)


ensure_repo_on_path()


class BudgetExceededError(RuntimeError):
    """Raised when an evaluation run hits its configured LLM call or token cap."""


class BudgetGuard:
    """Wrap an LLMProvider to enforce hard call and token caps during evaluation."""

    def __init__(
        self,
        provider: Any,
        *,
        max_calls: int = 30,
        max_tokens: int | None = None,
    ) -> None:
        if max_calls <= 0:
            raise ValueError("max_calls must be positive")
        self._provider = provider
        self.max_calls = int(max_calls)
        self.max_tokens = int(max_tokens) if max_tokens is not None else None
        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.cache_read_tokens = 0
        self.cache_miss_tokens = 0
        self.cache_reported_calls = 0
        self.total_elapsed_s = 0.0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def _check_budget(self) -> None:
        if self.calls >= self.max_calls:
            raise BudgetExceededError(
                f"Evaluation budget exceeded: calls={self.calls} >= max_calls={self.max_calls}"
            )
        if self.max_tokens is not None and self.total_tokens >= self.max_tokens:
            raise BudgetExceededError(
                f"Evaluation budget exceeded: tokens={self.total_tokens} >= max_tokens={self.max_tokens}"
            )

    def _record_usage(self, usage: dict[str, Any] | None) -> None:
        if not isinstance(usage, dict):
            return
        self.input_tokens += int(usage.get("input_tokens") or 0)
        self.output_tokens += int(usage.get("output_tokens") or 0)
        if usage.get("cache_read_tokens") is not None or usage.get("cache_miss_tokens") is not None:
            self.cache_reported_calls += 1
            self.cache_read_tokens += int(usage.get("cache_read_tokens") or 0)
            self.cache_miss_tokens += int(usage.get("cache_miss_tokens") or 0)

    def complete(self, messages: list[dict], tools: list[dict] | None = None, **kwargs: Any) -> Any:
        self._check_budget()
        self.calls += 1
        t0 = time.monotonic()
        try:
            response = self._provider.complete(messages, tools=tools, **kwargs)
        finally:
            self.total_elapsed_s += time.monotonic() - t0
        self._record_usage(getattr(response, "usage", None))
        return response

    def complete_stream(
        self, messages: list[dict], tools: list[dict] | None = None, **kwargs: Any
    ) -> Iterator[Any]:
        self._check_budget()
        self.calls += 1
        t0 = time.monotonic()
        try:
            for chunk in self._provider.complete_stream(messages, tools=tools, **kwargs):
                self._record_usage(getattr(chunk, "usage", None))
                yield chunk
        finally:
            self.total_elapsed_s += time.monotonic() - t0

    def __getattr__(self, name: str) -> Any:
        return getattr(self._provider, name)

    def usage_summary(self) -> dict[str, Any]:
        denom = self.cache_read_tokens + self.cache_miss_tokens
        cache_hit_rate = round(self.cache_read_tokens / denom, 4) if denom > 0 else None
        return {
            "calls": self.calls,
            "max_calls": self.max_calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.total_tokens,
            "max_tokens": self.max_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_miss_tokens": self.cache_miss_tokens,
            "cache_reported_calls": self.cache_reported_calls,
            "cache_hit_rate": cache_hit_rate,
            "total_elapsed_s": round(self.total_elapsed_s, 3),
        }


def prompt_fingerprint(*texts: str) -> str:
    """Return a short deterministic SHA-256 fingerprint for prompt templates."""
    joined = "\n---\n".join(str(t or "") for t in texts)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:12]


def _git_short_sha() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(REPO_ROOT),
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=3,
        )
        return out.strip()
    except Exception:
        return "unknown"


def load_eval_provider(
    *,
    provider_name: str | None = None,
    model: str | None = None,
    config_path: str | None = None,
    max_calls: int = 30,
    max_tokens: int | None = None,
) -> tuple[BudgetGuard, dict[str, Any]]:
    """Load config + live LLM provider wrapped in BudgetGuard (never prints secrets)."""
    try:
        from dotenv import load_dotenv

        env_path = REPO_ROOT / ".env"
        if env_path.is_file():
            load_dotenv(env_path)
    except ImportError:
        pass

    from providers.factory import ProviderFactory
    from service.runtime_service import RuntimeService

    resolved_config_path = str(config_path or os.getenv("BOBODAN_CONFIG") or (REPO_ROOT / "config.yaml"))
    config = ProviderFactory.load_config(resolved_config_path)
    chosen_provider = provider_name or config.get("llm", {}).get("default_provider", "")
    provider = RuntimeService.create_provider(config, provider_name=chosen_provider, model=model)
    resolved_model = model or (
        (config.get("llm", {}).get("providers", {}).get(chosen_provider, {}) or {}).get("model", "")
    )
    meta = {
        "provider": chosen_provider,
        "model": resolved_model,
        "config_path": resolved_config_path,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "git_sha": _git_short_sha(),
    }
    return BudgetGuard(provider, max_calls=max_calls, max_tokens=max_tokens), meta


def load_jsonl(path: str | Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with Path(path).open("r", encoding="utf-8") as handle:
        for line_no, raw in enumerate(handle, 1):
            stripped = raw.strip()
            if not stripped:
                continue
            try:
                item = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_no} invalid JSON: {exc}") from exc
            if not isinstance(item, dict):
                raise ValueError(f"{path}:{line_no} expected JSON object")
            rows.append(item)
    return rows


def write_jsonl(path: str | Path, rows: Sequence[dict[str, Any]]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def reset_rag_runtime_caches() -> None:
    """Clear both Retriever cache and tools.rag_search module config cache."""
    from rag.retriever import clear_retrieval_cache
    import tools.rag_search as rag_search_tool

    clear_retrieval_cache()
    rag_search_tool._config_cache = None


def build_workspace_from_corpus(
    corpus_dir: str | Path,
    target_dir: str | Path,
    *,
    embedding_backend: str = "local",
) -> Path:
    """Copy a corpus preserving subdirs and build a local FTS5 index via sync_sources."""
    from obsidian.sync import sync_sources

    src_root = Path(corpus_dir)
    dst_root = Path(target_dir)
    vault_dir = dst_root / "vault"
    raw_dir = dst_root / "raw"
    vault_dir.mkdir(parents=True, exist_ok=True)
    raw_dir.mkdir(parents=True, exist_ok=True)

    for file_path in sorted(src_root.rglob("*")):
        if not file_path.is_file():
            continue
        rel = file_path.relative_to(src_root)
        dest = raw_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(file_path, dest)

    reset_rag_runtime_caches()
    sync_sources(
        workspace=str(dst_root),
        vault_path=str(vault_dir),
        course_dir=str(raw_dir),
        mode="full",
        config={"rag": {"embedding_backend": embedding_backend}},
    )
    return dst_root


def clone_readonly_knowledge_workspace(source_workspace: str | Path, target_dir: str | Path) -> Path:
    """Snapshot an existing workspace's knowledge index into a scratch dir so evals never mutate user DBs."""
    src = Path(source_workspace)
    dst = Path(target_dir)
    dst.mkdir(parents=True, exist_ok=True)

    lib_yaml = src / "BOBODAN_LIBRARY.yaml"
    if lib_yaml.is_file():
        shutil.copy2(lib_yaml, dst / "BOBODAN_LIBRARY.yaml")
        src_kdir = src / ".bobodan"
        dst_kdir = dst / ".bobodan"
    else:
        src_kdir = src / ".knowledge"
        dst_kdir = dst / ".knowledge"

    dst_kdir.mkdir(parents=True, exist_ok=True)
    kdb = src_kdir / "knowledge.db"
    if not kdb.is_file():
        raise FileNotFoundError(f"knowledge.db not found in {src_kdir}")
    shutil.copy2(kdb, dst_kdir / "knowledge.db")
    for sidecar in ("manifest.json", "sync_state.json"):
        sp = src_kdir / sidecar
        if sp.is_file():
            shutil.copy2(sp, dst_kdir / sidecar)
    reset_rag_runtime_caches()
    return dst


@contextmanager
def temporary_bobodan_config(config: dict[str, Any], config_path: Path) -> Iterator[Path]:
    """Write a temporary YAML config and bind BOBODAN_CONFIG for the duration of the block."""
    import yaml

    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")
    old = os.environ.get("BOBODAN_CONFIG")
    os.environ["BOBODAN_CONFIG"] = str(config_path)
    reset_rag_runtime_caches()
    try:
        yield config_path
    finally:
        if old is None:
            os.environ.pop("BOBODAN_CONFIG", None)
        else:
            os.environ["BOBODAN_CONFIG"] = old
        reset_rag_runtime_caches()
