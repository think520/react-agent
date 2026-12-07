"""Property-based tests for FTS5 query safety, CJK recall, RRF fusion, and secret redaction.

Covers historical fix cluster: 3966d50, eacecfc, b65eb4f, d428ea0, 9648ca2.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from hypothesis import given, settings, strategies as st

from rag.hybrid import VECTOR_STORE_LOCK_MARKER, classify_vector_error
from rag.retrieval_status import redact_secrets
from rag.rrf import rrf_fuse
from rag.schema import RetrievalHit
from rag.sqlite_store import KBSQLiteStore, _build_fts_query, make_chunk_row

_CJK_CHARS = "深度学习注意力机制梯度消失操作系统内存分页虚拟地址编译原理图论最短路径"


def _make_hit(cid: str, text: str = "", retrievers: list[str] | None = None) -> RetrievalHit:
    return RetrievalHit(
        chunk_id=cid,
        document_id="doc1",
        source="a.md",
        text=text,
        retrievers=list(retrievers or []),
    )


@settings(max_examples=80, deadline=None)
@given(query=st.text(min_size=0, max_size=80))
def test_fts_query_never_raises_operational_error(query: str):
    with tempfile.TemporaryDirectory() as tmp:
        store = KBSQLiteStore(tmp)
        try:
            store.init_db()
            store.upsert_document("d1", "a.md", "h1", title="深度学习")
            store.insert_chunks([make_chunk_row("c1", "d1", "a.md", 0, "Transformer 注意力机制")])
            # Must never raise sqlite3.OperationalError regardless of NUL, quotes, FTS keywords
            res = store.search_fts5(query, top_k=5)
            assert isinstance(res, list)
            dres = store.search_directory(query, top_k=5)
            assert isinstance(dres, list)
        finally:
            store.close()


@settings(max_examples=40, deadline=None)
@given(
    body=st.text(alphabet=_CJK_CHARS, min_size=4, max_size=16),
    start=st.integers(min_value=0, max_value=10),
    length=st.integers(min_value=2, max_value=4),
)
def test_cjk_substring_recall_in_chunks_and_directory(body: str, start: int, length: int):
    idx = start % max(1, len(body) - 1)
    needle = body[idx : idx + length]
    if len(needle) < 2:
        needle = body[:2]
    with tempfile.TemporaryDirectory() as tmp:
        store = KBSQLiteStore(tmp)
        try:
            store.init_db()
            store.upsert_document("d1", "a.md", "h1", title=body)
            store.upsert_directory_entry(
                "d1", title=body, summary="", keywords=[], source="a.md", path="a.md", course="", chunk_count=1
            )
            store.insert_chunks([make_chunk_row("c1", "d1", "a.md", 0, body)])
            fts_hits = store.search_fts5(needle, top_k=5)
            assert any(h.chunk_id == "c1" for h in fts_hits)
            dir_hits = store.search_directory(needle, top_k=5)
            assert any(d["document_id"] == "d1" for d in dir_hits)
        finally:
            store.close()


@settings(max_examples=60, deadline=None)
@given(
    vec_ids=st.lists(st.text(alphabet="abcdef0123", min_size=1, max_size=4), max_size=10),
    fts_ids=st.lists(st.text(alphabet="abcdef0123", min_size=1, max_size=4), max_size=10),
    k=st.integers(min_value=-10, max_value=120),
)
def test_rrf_fuse_invariants(vec_ids: list[str], fts_ids: list[str], k: int):
    vec_hits = [_make_hit(cid, text="", retrievers=["vector"]) for cid in vec_ids]
    fts_hits = [_make_hit(cid, text=f"text-{cid}", retrievers=["fts5"]) for cid in fts_ids]

    fused = rrf_fuse(vec_hits, fts_hits, k=k)
    ids = [h.chunk_id for h in fused]
    # Unique chunk_ids & exact union of inputs
    assert len(ids) == len(set(ids))
    assert set(ids) == set(vec_ids) | set(fts_ids)
    # Monotonically non-increasing scores
    scores = [h.score for h in fused]
    assert scores == sorted(scores, reverse=True)
    # Non-empty FTS text preserved over empty vector text
    fts_set = set(fts_ids)
    for h in fused:
        if h.chunk_id in fts_set:
            assert h.text == f"text-{h.chunk_id}"
        if h.chunk_id in set(vec_ids):
            assert "vector" in h.retrievers
        if h.chunk_id in fts_set:
            assert "fts5" in h.retrievers

    # Duplicate input hits never inflate score
    if vec_hits:
        fused_dup = rrf_fuse([vec_hits[0], vec_hits[0]], [], k=k)
        fused_single = rrf_fuse([vec_hits[0]], [], k=k)
        assert fused_dup[0].score == fused_single[0].score

    # Equal-weight swap symmetry
    fused_swapped = rrf_fuse(fts_hits, vec_hits, k=k)
    assert [h.chunk_id for h in fused] == [h.chunk_id for h in fused_swapped]


@settings(max_examples=50, deadline=None)
@given(
    secret=st.text(alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-", min_size=10, max_size=24),
    quote=st.sampled_from(["", '"', "'"]),
    key_name=st.sampled_from(["api_key", "token", "password", "secret", "x-api-key"]),
)
def test_redact_secrets_masks_quoted_and_unquoted_credentials(secret: str, quote: str, key_name: str):
    payload = f"Error: {key_name}={quote}{secret}{quote}, bearer {secret}, sk-{secret}"
    cleaned = redact_secrets(payload)
    assert secret not in cleaned


@settings(max_examples=30, deadline=None)
@given(top_k=st.integers(min_value=-20, max_value=0))
def test_non_positive_top_k_returns_empty(top_k: int):
    with tempfile.TemporaryDirectory() as tmp:
        store = KBSQLiteStore(tmp)
        try:
            store.init_db()
            store.upsert_document("d1", "a.md", "h1", title="深度学习")
            store.upsert_directory_entry(
                "d1", title="深度学习", summary="s", keywords=[], source="a.md", path="a.md", course="", chunk_count=1
            )
            store.insert_chunks([make_chunk_row("c1", "d1", "a.md", 0, "深度学习")])
            assert store.search_fts5("深度学习", top_k=top_k) == []
            assert store.search_directory("深度学习", top_k=top_k) == []
        finally:
            store.close()


def test_classify_vector_error_only_flags_true_lock_marker():
    assert classify_vector_error(f"Storage folder /tmp/qdrant {VECTOR_STORE_LOCK_MARKER}") == "vector_store_locked"
    assert classify_vector_error("PermissionError: Storage folder /data/qdrant is read-only") == "vector_store_error"
    assert _build_fts_query("abc\x00def") == '"abc" OR "def"'
