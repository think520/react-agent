"""Top-level entry point for the SQLite/Qdrant RAG pipeline."""

from __future__ import annotations

import os
import json
import logging
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any
from knowledge.paths import knowledge_path
from rag.embedding_signature import mismatch_reason
from rag.retrieval_status import build_semantic_status

logger = logging.getLogger(__name__)


@dataclass
class _CachedPipeline:
    orchestrator: Any
    sqlite: Any
    qdrant: Any
    lock: threading.RLock
    #: Number of searches currently pinning this pipeline. A pipeline with a
    #: non-zero count must not be closed under it even if cache reset runs.
    refcount: int = 0
    #: Set by clear_retrieval_cache when the pipeline should be evicted as soon
    #: as the last pinned search releases it (deferred close).
    _closed: bool = False
    #: 降级时要能说出原因（provider/model/dim + 签名检查结论），构造时记录一次。
    semantic_context: dict = field(default_factory=dict)


_PIPELINE_CACHE: OrderedDict[tuple[str, str], _CachedPipeline] = OrderedDict()
_PIPELINE_CACHE_LOCK = threading.Lock()
_PIPELINE_CACHE_LIMIT = 8


def _close_pipeline(pipeline: _CachedPipeline) -> None:
    from rag.qdrant_store import release_shared_qdrant_store

    with pipeline.lock:
        pipeline.sqlite.close()
        # P0-15: the Qdrant client comes from the shared registry; releasing it
        # here keeps the existing refcount / deferred-close semantics intact.
        release_shared_qdrant_store(pipeline.qdrant)


def clear_retrieval_cache(workspace: str | None = None) -> None:
    """Close cached SQLite connections, optionally for one workspace.

    A pipeline that is currently pinned by an in-flight search is evicted from
    the cache but only physically closed once the last search releases it, so a
    mid-search reset (e.g. ``/kb reset``) never tears down a live connection.
    """
    target = os.path.normcase(os.path.abspath(workspace)) if workspace else None
    to_close: list[_CachedPipeline] = []
    with _PIPELINE_CACHE_LOCK:
        keys = [
            key for key in _PIPELINE_CACHE
            if target is None or key[0] == target
        ]
        for key in keys:
            pipeline = _PIPELINE_CACHE.pop(key)
            pipeline._closed = True
            if pipeline.refcount <= 0:
                to_close.append(pipeline)
    for pipeline in to_close:
        _close_pipeline(pipeline)



def _retrieval_pipeline_unlocked(workspace: str, config: dict) -> tuple[_CachedPipeline, list[_CachedPipeline]]:
    from rag.sqlite_store import KBSQLiteStore
    from rag.qdrant_store import shared_qdrant_store
    from rag.embedding_service import EmbeddingService
    from rag.hybrid import HybridRetriever
    from rag.directory import DirectoryRetriever
    from rag.grep_retriever import GrepRetriever
    from rag.orchestrator import RetrievalOrchestrator

    key = (
        os.path.normcase(os.path.abspath(workspace)),
        json.dumps(config.get("rag", {}), sort_keys=True, ensure_ascii=False, default=str),
    )
    cached = _PIPELINE_CACHE.get(key)
    if cached:
        _PIPELINE_CACHE.move_to_end(key)
        return cached, []

    sqlite = KBSQLiteStore(workspace, check_same_thread=False)
    sqlite.init_db()
    # P0-15: never construct a second local client for the same directory.
    qdrant = shared_qdrant_store(workspace, config)
    embedding = EmbeddingService(config)
    provider = embedding.provider
    # G2: vectors only mean something next to the model that produced them. On a
    # signature mismatch the vector leg is dropped entirely, so the answer is an
    # honest FTS5-only one instead of a confident answer built on foreign vectors.
    model_info = embedding.get_model_info()
    reason = mismatch_reason(workspace, model_info)
    if reason:
        logger.warning("Semantic search disabled for %s: %s", workspace, reason)
        provider = None
    # 降级原因要能**对外说清**（不只是日志）：把已知事实记在流水线上，
    # 搜索判定为不可用时由 _search_v2_with_status 组装成 code/detail/action。
    semantic_context = {
        "provider": str((model_info or {}).get("name") or ""),
        "model": str((model_info or {}).get("model") or ""),
        "dim": (model_info or {}).get("dim"),
        "signature_mismatch": reason or "",
        # 审查 F1：provider 自己给的原因（UnavailableEmbeddingProvider.reason 等）
        # 是**能直接告诉用户的事实**，以前在这里被丢掉了。
        "provider_reason": str((model_info or {}).get("reason") or ""),
    }
    grep_retriever = GrepRetriever(workspace, config)
    if hasattr(grep_retriever, "sqlite_store"):
        grep_retriever.sqlite_store = sqlite
    orchestrator = RetrievalOrchestrator(
        # B2: the provider contract (is_available + embed) is all the hybrid
        # retriever needs, so it takes the provider rather than a client.
        HybridRetriever(sqlite, qdrant, provider, config),
        DirectoryRetriever(sqlite, config),
        grep_retriever,
        config,
    )
    pipeline = _CachedPipeline(
        orchestrator, sqlite, qdrant, threading.RLock(), semantic_context=semantic_context,
    )
    _PIPELINE_CACHE[key] = pipeline
    evicted: list[_CachedPipeline] = []
    if len(_PIPELINE_CACHE) > _PIPELINE_CACHE_LIMIT:
        for old_key, old_pipeline in list(_PIPELINE_CACHE.items()):
            if len(_PIPELINE_CACHE) <= _PIPELINE_CACHE_LIMIT:
                break
            if old_key == key:
                continue
            # Never evict or close a pipeline currently pinned by an active search.
            if old_pipeline.refcount > 0:
                continue
            _PIPELINE_CACHE.pop(old_key, None)
            old_pipeline._closed = True
            evicted.append(old_pipeline)
    return pipeline, evicted


def _retrieval_pipeline(workspace: str, config: dict) -> _CachedPipeline:
    with _PIPELINE_CACHE_LOCK:
        pipeline, evicted = _retrieval_pipeline_unlocked(workspace, config)
    for old_pipeline in evicted:
        _close_pipeline(old_pipeline)
    return pipeline


def _acquire_retrieval_pipeline(workspace: str, config: dict) -> _CachedPipeline:
    """Pin a cached pipeline until the caller calls ``_release_retrieval_pipeline``.

    The global cache lock is held only to look up or create the pipeline and
    bump its reference count; it is released *before* blocking on the
    per-pipeline lock, so a slow search in one workspace does not serialize
    every other RAG operation (other workspaces, ``/kb reset``, new pipelines).
    """
    with _PIPELINE_CACHE_LOCK:
        pipeline, evicted = _retrieval_pipeline_unlocked(workspace, config)
        pipeline.refcount += 1
    for old_pipeline in evicted:
        _close_pipeline(old_pipeline)
    pipeline.lock.acquire()
    return pipeline


def _release_retrieval_pipeline(pipeline: _CachedPipeline) -> None:
    """Release a pipeline pinned by ``_acquire_retrieval_pipeline``."""
    pipeline.lock.release()
    should_close = False
    with _PIPELINE_CACHE_LOCK:
        pipeline.refcount -= 1
        if pipeline.refcount <= 0 and pipeline._closed:
            for key, cached in list(_PIPELINE_CACHE.items()):
                if cached is pipeline:
                    del _PIPELINE_CACHE[key]
                    break
            should_close = True
    if should_close:
        _close_pipeline(pipeline)


def search_index(
    workspace: str,
    query: str,
    course: str | None = None,
    top_k: int = 5,
    config: dict | None = None,
    mode: str = "auto",
    document_ids: list[str] | None = None,
    collection: str | None = None,
) -> list[dict]:
    """Search the knowledge base.

    Args:
        workspace: Workspace root path.
        query: Search query.
        course: Optional course filter.
        top_k: Max results.
        config: Config dict with 'rag' section.
        mode: Retrieval mode — "auto" | "hybrid" | "directory" | "directory_grep"
        document_ids: Optional document ID allowlist pushed down to stores.
        collection: Optional collection filter ("all" | "material" | "wiki").

    Returns:
        List of result dicts with text, source, score, etc.
    """
    results, _status = search_index_with_status(
        workspace,
        query,
        course=course,
        top_k=top_k,
        config=config,
        mode=mode,
        document_ids=document_ids,
        collection=collection,
    )
    return results


def search_index_with_status(
    workspace: str,
    query: str,
    course: str | None = None,
    top_k: int = 5,
    config: dict | None = None,
    mode: str = "auto",
    document_ids: list[str] | None = None,
    collection: str | None = None,
) -> tuple[list[dict], dict]:
    """Search and return user-visible retrieval capability metadata."""
    config = config or {}

    db_path = knowledge_path(workspace, "knowledge.db")
    if os.path.exists(db_path):
        return _search_v2_with_status(
            workspace,
            query,
            course,
            top_k,
            config,
            mode,
            document_ids=document_ids,
            collection=collection,
        )

    return [], {
        "retrieval_mode": "unavailable",
        "resolved_mode": "unavailable",
        "semantic_available": False,
        "fallback_from": "missing_index",
        "confidence": "low",
        # 没有索引时也说得清：原因就是"还没建向量"，下一步是同步资料。
        "semantic_reason": build_semantic_status(available=False, indexed_documents=0).to_dict(),
    }


def _search_v2_with_status(
    workspace: str,
    query: str,
    course: str | None,
    top_k: int,
    config: dict,
    mode: str,
    *,
    document_ids: list[str] | None = None,
    collection: str | None = None,
) -> tuple[list[dict], dict]:
    """Search using the new RAG v2 pipeline (Orchestrator)."""
    pipeline = _acquire_retrieval_pipeline(workspace, config)
    semantic_available = False
    semantic_context: dict = {}
    indexed_documents: int | None = 0
    vector_error_detail = ""
    try:
        search_kwargs: dict[str, Any] = {
            "query": query,
            "mode": mode,
            "top_k": top_k,
            "course": course,
        }
        if document_ids is not None:
            search_kwargs["document_ids"] = document_ids
        if collection and collection != "all":
            search_kwargs["collection"] = collection
        result = pipeline.orchestrator.search(**search_kwargs)
        result_count = len(result.hits) + len(result.document_hits or [])
        pipeline.sqlite.log_retrieval(query, result.mode, result_count)

        # Snapshot all pipeline-backed fields BEFORE releasing the pipeline lock
        # so a concurrent cache reset cannot close sqlite under us (no UAR).
        semantic_available = bool(result.debug.get("vector_available"))
        if not semantic_available:
            semantic_context = dict(getattr(pipeline, "semantic_context", {}) or {})
            try:
                indexed_documents = int(pipeline.sqlite.get_stats().get("vector_indexed") or 0)
            except Exception:  # pragma: no cover - 统计失败不该让检索失败
                indexed_documents = None
            vector_error_detail = str(
                getattr(pipeline.orchestrator.hybrid, "vector_error_detail", "") or ""
            )
    finally:
        _release_retrieval_pipeline(pipeline)

    output = []
    for hit in result.hits:
        output.append({
            "chunk_id": hit.chunk_id,
            "document_id": hit.document_id,
            "text": hit.text,
            "source": hit.source,
            "score": hit.score,
            "metadata": {
                "heading_path": hit.heading_path,
                "heading_text": hit.heading_text,
                "page_start": hit.page_start,
                "page_end": hit.page_end,
                "slide_start": hit.slide_start,
                "slide_end": hit.slide_end,
            },
            "retrievers": hit.retrievers,
            "match_context": hit.match_context,
            "debug": hit.debug,
        })

    if result.document_hits:
        for doc in result.document_hits:
            output.append({
                "type": "document",
                "document_id": doc.document_id,
                "source": doc.source,
                "title": doc.title,
                "course": doc.course,
                "score": doc.score,
                "reason": doc.reason,
                "chunk_count": doc.chunk_count,
                "heading_path": doc.heading_path,
                "top_chunks": [
                    {
                        "text": c.text,
                        "source": c.source,
                        "score": c.score,
                        "heading_text": c.heading_text,
                    }
                    for c in doc.top_chunks
                ],
                "debug": doc.debug,
            })

    # 只有在**不可用**时才组装原因（正常路径不加查询开销）。
    semantic_reason = None
    if not semantic_available:
        semantic_reason = build_semantic_status(
            available=False,
            provider=str(semantic_context.get("provider") or ""),
            model=str(semantic_context.get("model") or ""),
            dim=semantic_context.get("dim"),
            signature_mismatch=str(semantic_context.get("signature_mismatch") or ""),
            indexed_documents=indexed_documents,
            # 向量腿自己报的种类最准（例如本地向量库被别的进程占用）。
            vector_error=str(result.debug.get("vector_error") or ""),
            vector_error_detail=vector_error_detail,
            provider_reason=str(semantic_context.get("provider_reason") or ""),
        ).to_dict()
    return output, {
        "retrieval_mode": result.mode if semantic_available else "fts_only",
        "resolved_mode": result.mode,
        "semantic_available": semantic_available,
        # 不可用时带上"为什么 + 下一步"（可用时为 None）。
        "semantic_reason": semantic_reason,
        "fallback_from": result.fallback_from,
        "confidence": result.confidence,
        # P1-22: “原文定位” is a no-op on non-text material; say so instead of
        # returning an empty result that reads as “the material does not say it”.
        "grep_unreadable": int(result.debug.get("grep_unreadable") or 0),
        "grep_unreadable_sources": list(result.debug.get("grep_unreadable_sources") or []),
    }
