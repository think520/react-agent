"""SQLite + FTS5 storage layer for RAG v2.

Stores documents, chunks, FTS5 full-text index, directory entries, and retrieval logs.
SQLite is the truth source — Qdrant failures never roll back SQLite writes.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import unicodedata
from dataclasses import asdict
from pathlib import Path

from rag.schema import RetrievalHit
from knowledge.paths import knowledge_path
from core.db import (
    SQLiteStoreMixin,
    mark_schema_migrated,
    schema_migrated,
)


# 文档行的统一取法：带 chunk_count，列表、按 source 取、Wiki 族取三处同口径。
_DOCUMENT_SELECT = """SELECT documents.*,
    (SELECT COUNT(*) FROM chunks WHERE chunks.document_id = documents.id) AS chunk_count
 FROM documents"""


def _stable_hash(text: str) -> str:
    """Deterministic hash for document_id (source path) and chunk_id."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


class KBSQLiteStore(SQLiteStoreMixin):
    """SQLite + FTS5 knowledge base storage backed by the process-wide pool."""

    def __init__(self, workspace: str, *, check_same_thread: bool = False):
        self.workspace = Path(workspace)
        self.db_path = Path(knowledge_path(str(self.workspace), "knowledge.db"))
        self.check_same_thread = check_same_thread
        self._init_sqlite_pool(str(self.db_path))

    # ── connection ──────────────────────────────────────────────────────

    def _get_conn(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        return self._get_pooled_conn()

    # ── schema ──────────────────────────────────────────────────────────

    def init_db(self) -> None:
        """Create tables if they don't exist (and migrate old databases once per file)."""
        # 迁移按库文件只跑一次（见 core.db.schema_migrated）。
        if schema_migrated("kb", str(self.db_path)):
            return
        with self._managed_conn() as conn:
            conn.executescript(_SCHEMA_SQL)
            fts_columns = {row[1] for row in conn.execute("PRAGMA table_info(chunks_fts)")}
            needs_fts_rebuild = "search_text" not in fts_columns
            if needs_fts_rebuild:
                # A previous/legacy schema may have the old five-column FTS table
                # but missing triggers. The current schema script would recreate
                # new triggers against that old table, so disable them before the
                # search_text backfill and rebuild the FTS table afterwards.
                for trigger in ("chunks_ai", "chunks_ad", "chunks_au"):
                    conn.execute(f"DROP TRIGGER IF EXISTS {trigger}")
            columns = {row[1] for row in conn.execute("PRAGMA table_info(chunks)")}
            if "search_text" not in columns:
                conn.execute("ALTER TABLE chunks ADD COLUMN search_text TEXT NOT NULL DEFAULT ''")
            rows = conn.execute(
                "SELECT rowid, text, title, heading_text FROM chunks WHERE search_text = ''"
            ).fetchall()
            if rows:
                conn.executemany(
                    "UPDATE chunks SET search_text = ? WHERE rowid = ?",
                    [
                        (_search_text(row["text"], row["title"], row["heading_text"]), row["rowid"])
                        for row in rows
                    ],
                )
            if needs_fts_rebuild:
                self.rebuild_fts()

            # P5G.0: extraction status columns on documents (added for old DBs).
            doc_columns = {row[1] for row in conn.execute("PRAGMA table_info(documents)")}
            for col, ddl in _EXTRACTION_COLUMNS.items():
                if col not in doc_columns:
                    conn.execute(f"ALTER TABLE documents ADD COLUMN {col} {ddl}")
        mark_schema_migrated("kb", str(self.db_path))

    # ── document CRUD ───────────────────────────────────────────────────

    def upsert_document(
        self,
        document_id: str,
        source: str,
        content_hash: str,
        *,
        path: str | None = None,
        kind: str | None = None,
        title: str | None = None,
        course: str | None = None,
        tags: list[str] | None = None,
        summary: str | None = None,
        vector_status: str = "pending",
        extraction: dict | None = None,
    ) -> None:
        extraction = extraction or {}
        warnings_json = json.dumps(extraction.get("warnings", []), ensure_ascii=False)
        with self._managed_conn() as conn:
            conn.execute(
                """INSERT INTO documents
                    (id, source, path, kind, title, course, tags_json, summary,
                     content_hash, vector_status,
                     extraction_status, extraction_parser,
                     extraction_total_units, extraction_extracted_units,
                     extraction_empty_units, extraction_characters,
                     extraction_image_count, extraction_warnings_json,
                     updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                     ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
                   ON CONFLICT(id) DO UPDATE SET
                     source=excluded.source, path=excluded.path, kind=excluded.kind,
                     title=excluded.title, course=excluded.course,
                     tags_json=excluded.tags_json, summary=excluded.summary,
                     content_hash=excluded.content_hash,
                     vector_status=excluded.vector_status,
                     extraction_status=excluded.extraction_status,
                     extraction_parser=excluded.extraction_parser,
                     extraction_total_units=excluded.extraction_total_units,
                     extraction_extracted_units=excluded.extraction_extracted_units,
                     extraction_empty_units=excluded.extraction_empty_units,
                     extraction_characters=excluded.extraction_characters,
                     extraction_image_count=excluded.extraction_image_count,
                     extraction_warnings_json=excluded.extraction_warnings_json,
                     updated_at=datetime('now')""",
                (
                    document_id, source, path, kind, title, course,
                    json.dumps(tags or []), summary, content_hash, vector_status,
                    extraction.get("status", "complete"),
                    extraction.get("parser"),
                    extraction.get("total_units", 0),
                    extraction.get("extracted_units", 0),
                    extraction.get("empty_units", 0),
                    extraction.get("extracted_characters", 0),
                    extraction.get("image_count", 0),
                    warnings_json,
                ),
            )

    def get_extraction_report(self, document_id: str) -> dict | None:
        """Return the stored extraction report for a document, or None."""
        with self._managed_conn() as conn:
            row = conn.execute(
                """SELECT extraction_status, extraction_parser,
                          extraction_total_units, extraction_extracted_units,
                          extraction_empty_units, extraction_characters,
                          extraction_image_count, extraction_warnings_json
                   FROM documents WHERE id = ?""",
                (document_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "status": row["extraction_status"],
            "parser": row["extraction_parser"],
            "total_units": row["extraction_total_units"],
            "extracted_units": row["extraction_extracted_units"],
            "empty_units": row["extraction_empty_units"],
            "extracted_characters": row["extraction_characters"],
            "image_count": row["extraction_image_count"],
            "warnings": json.loads(row["extraction_warnings_json"] or "[]"),
        }

    def delete_document(self, document_id: str) -> None:
        """Delete document and cascade to chunks, fts, directory entries."""
        with self._managed_conn() as conn:
            conn.execute("DELETE FROM documents WHERE id = ?", (document_id,))

    def get_document_id_by_source(self, source: str) -> str | None:
        with self._managed_conn() as conn:
            row = conn.execute(
                "SELECT id FROM documents WHERE source = ?", (source,)
            ).fetchone()
        return row["id"] if row else None

    def get_document(self, document_id: str) -> dict | None:
        with self._managed_conn() as conn:
            row = conn.execute(
                "SELECT * FROM documents WHERE id = ?", (document_id,)
            ).fetchone()
        if row is None:
            return None
        return dict(row)

    def get_documents_by_sources(self, sources: list[str]) -> list[dict]:
        """只取给定 source 的文档行（检索只需要命中的那几份，不必列全库）。"""
        unique = list(dict.fromkeys(str(item) for item in sources if item))
        if not unique:
            return []
        rows: list[dict] = []
        with self._managed_conn() as conn:
            for start in range(0, len(unique), 500):
                batch = unique[start:start + 500]
                placeholders = ",".join("?" for _ in batch)
                rows.extend(dict(row) for row in conn.execute(
                    f"{_DOCUMENT_SELECT} WHERE source IN ({placeholders})", batch,
                ).fetchall())
        return rows

    def list_wiki_documents(self) -> list[dict]:
        """所有 Wiki 文档行（判定口径与 ``kb_service._document_classification`` 相同）。"""
        # char(92) 是反斜杠：Windows 下 source 可能带 \，写成字面量会被 Python 字符串转义吃掉。
        with self._managed_conn() as conn:
            rows = conn.execute(
                f"""{_DOCUMENT_SELECT}
                   WHERE lower(replace(source, char(92), '/')) LIKE 'obsidian/wiki/%'
                      OR instr(lower(replace(source, char(92), '/')), '/wiki/') > 0"""
            ).fetchall()
        return [dict(row) for row in rows]

    def list_documents(self, course: str | None = None) -> list[dict]:
        select = _DOCUMENT_SELECT
        with self._managed_conn() as conn:
            if course:
                rows = conn.execute(
                    f"{select} WHERE course = ? ORDER BY source",
                    (course,),
                ).fetchall()
            else:
                rows = conn.execute(
                    f"{select} ORDER BY source"
                ).fetchall()
        return [dict(r) for r in rows]

    # ── chunk CRUD ──────────────────────────────────────────────────────

    def insert_chunks(self, chunks: list[dict]) -> None:
        """Insert chunks. Each dict must have:
        id, document_id, source, chunk_index, text,
        heading_path_json, heading_text, heading_level, section_id,
        chunk_index_in_section, page_start, page_end,
        slide_start, slide_end, char_start, char_end, metadata_json

        Optional: title, course (denormalized from documents for FTS5).
        If not provided, looked up from the documents table.
        """
        with self._managed_conn() as conn:
            # Pre-fetch document title/course for denormalization
            doc_cache: dict[str, tuple[str, str]] = {}

            rows = []
            for c in chunks:
                doc_id = c["document_id"]
                if doc_id not in doc_cache:
                    doc = conn.execute(
                        "SELECT title, course FROM documents WHERE id = ?", (doc_id,)
                    ).fetchone()
                    doc_cache[doc_id] = (
                        doc["title"] if doc else "",
                        doc["course"] if doc else "",
                    )

                title = c.get("title") or doc_cache[doc_id][0]
                course = c.get("course") or doc_cache[doc_id][1]

                rows.append((
                    c["id"], c["document_id"], c["source"], c["chunk_index"],
                    c["text"], title, course,
                    _search_text(c["text"], title, c.get("heading_text", "")),
                    c.get("heading_path_json", "[]"),
                    c.get("heading_text", ""), c.get("heading_level", 0),
                    c.get("section_id", ""), c.get("chunk_index_in_section", 0),
                    c.get("page_start"), c.get("page_end"),
                    c.get("slide_start"), c.get("slide_end"),
                    c.get("char_start"), c.get("char_end"),
                    c.get("metadata_json", "{}"),
                ))

            conn.executemany(
                """INSERT OR REPLACE INTO chunks
                    (id, document_id, source, chunk_index, text, title, course, search_text,
                     heading_path_json, heading_text, heading_level, section_id,
                     chunk_index_in_section, page_start, page_end,
                     slide_start, slide_end, char_start, char_end, metadata_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                rows,
            )

    def delete_chunks_by_document(self, document_id: str) -> None:
        with self._managed_conn() as conn:
            conn.execute(
                "DELETE FROM chunks WHERE document_id = ?", (document_id,)
            )

    def update_document_location(
        self,
        document_id: str,
        source: str,
        path: str,
        *,
        vector_status: str | None = None,
    ) -> None:
        """E17 ③：用户重命名/移动后，就地改写位置（**id 不变**）。

        document_id 是概念证据、题目来源、笔记 references 和阅读进度共同引用的
        身份；位置变了但身份不变，那些引用才不用重写。
        """
        with self._managed_conn() as conn:
            if vector_status:
                conn.execute(
                    "UPDATE documents SET source = ?, path = ?, vector_status = ?, updated_at = datetime('now') WHERE id = ?",
                    (source, path, vector_status, document_id),
                )
            else:
                conn.execute(
                    "UPDATE documents SET source = ?, path = ?, updated_at = datetime('now') WHERE id = ?",
                    (source, path, document_id),
                )

    def remap_chunk_ids(self, document_id: str, mapping: dict[str, str], source: str) -> int:
        """把一份资料的 chunk 身份整体搬到新 source 派生出的 id 上。

        chunk_id 是 (source, index, text) 的哈希，所以改名会改掉它的身份；
        证据、笔记 references 与引用深链都挂在 chunk_id 上，必须一起迁移。
        FTS5 是外部内容索引，改完要重建它的索引行。
        """
        if not mapping:
            return 0
        with self.transaction() as conn:
            # Two-phase rename prevents UNIQUE/PK collisions on cyclic swaps (e.g. a <-> b).
            pairs = [(old_id, new_id) for old_id, new_id in mapping.items() if old_id != new_id]
            if not pairs:
                # Even if IDs are unchanged, update source when requested.
                updated = 0
                for old_id in mapping:
                    cursor = conn.execute(
                        "UPDATE chunks SET source = ? WHERE document_id = ? AND id = ?",
                        (source, document_id, old_id),
                    )
                    updated += cursor.rowcount or 0
                if updated:
                    conn.execute("INSERT INTO chunks_fts(chunks_fts) VALUES('rebuild')")
                return updated

            sentinel_prefix = f"__remap_{_stable_hash(document_id + ':' + str(len(pairs)))}_"
            staged: list[tuple[str, str]] = []
            for idx, (old_id, new_id) in enumerate(pairs):
                temp_id = f"{sentinel_prefix}{idx}"
                cursor = conn.execute(
                    "UPDATE chunks SET id = ? WHERE document_id = ? AND id = ?",
                    (temp_id, document_id, old_id),
                )
                if cursor.rowcount:
                    staged.append((temp_id, new_id))

            updated = 0
            for temp_id, new_id in staged:
                cursor = conn.execute(
                    "UPDATE chunks SET id = ?, source = ? WHERE document_id = ? AND id = ?",
                    (new_id, source, document_id, temp_id),
                )
                updated += cursor.rowcount or 0

            for old_id, new_id in mapping.items():
                if old_id == new_id:
                    cursor = conn.execute(
                        "UPDATE chunks SET source = ? WHERE document_id = ? AND id = ?",
                        (source, document_id, old_id),
                    )
                    updated += cursor.rowcount or 0

            conn.execute("INSERT INTO chunks_fts(chunks_fts) VALUES('rebuild')")
            return updated

    def get_chunk_by_id(self, chunk_id: str) -> dict | None:
        with self._managed_conn() as conn:
            row = conn.execute(
                "SELECT * FROM chunks WHERE id = ?", (chunk_id,)
            ).fetchone()
        return dict(row) if row else None

    def get_chunks_by_ids(self, chunk_ids: list[str]) -> dict[str, dict]:
        """Return chunks keyed by ID using batched queries."""
        unique_ids = list(dict.fromkeys(chunk_ids))
        if not unique_ids:
            return {}

        result: dict[str, dict] = {}
        with self._managed_conn() as conn:
            for start in range(0, len(unique_ids), 500):
                batch = unique_ids[start:start + 500]
                placeholders = ",".join("?" for _ in batch)
                rows = conn.execute(
                    f"SELECT * FROM chunks WHERE id IN ({placeholders})",
                    batch,
                ).fetchall()
                for row in rows:
                    result[row["id"]] = dict(row)
        return result

    def get_chunks_by_document(self, document_id: str) -> list[dict]:
        with self._managed_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM chunks WHERE document_id = ? ORDER BY chunk_index",
                (document_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_chunks_for_documents(self, document_ids: list[str]) -> dict[str, list[dict]]:
        """Load ordered chunks for several documents using batched queries."""
        unique_ids = list(dict.fromkeys(document_ids))
        if not unique_ids:
            return {}
        grouped: dict[str, list[dict]] = {document_id: [] for document_id in unique_ids}
        with self._managed_conn() as conn:
            for start in range(0, len(unique_ids), 500):
                batch = unique_ids[start:start + 500]
                placeholders = ",".join("?" for _ in batch)
                rows = conn.execute(
                    f"""SELECT * FROM chunks WHERE document_id IN ({placeholders})
                        ORDER BY document_id, chunk_index""",
                    batch,
                ).fetchall()
                for row in rows:
                    grouped[str(row["document_id"])].append(dict(row))
        return grouped

    def count_chunks(self, course: str | None = None) -> int:
        with self._managed_conn() as conn:
            if course:
                row = conn.execute(
                    """SELECT COUNT(*) as cnt FROM chunks c
                       JOIN documents d ON c.document_id = d.id
                       WHERE d.course = ?""",
                    (course,),
                ).fetchone()
            else:
                row = conn.execute("SELECT COUNT(*) as cnt FROM chunks").fetchone()
        return row["cnt"]

    # ── FTS5 search ─────────────────────────────────────────────────────

    def get_document_ids_by_collection(self, collection: str) -> list[str]:
        """Return document IDs belonging to ``collection`` ('material' or 'wiki')."""
        clause = _collection_sql_clause(collection, alias="documents")
        if not clause:
            return []
        with self._managed_conn() as conn:
            rows = conn.execute(
                f"SELECT id FROM documents WHERE {clause}"
            ).fetchall()
        return [str(row["id"]) for row in rows]

    def has_wiki_documents(self) -> bool:
        """Fast check whether any retired wiki documents exist in the index."""
        clause = _collection_sql_clause("wiki", alias="documents")
        with self._managed_conn() as conn:
            row = conn.execute(f"SELECT 1 FROM documents WHERE {clause} LIMIT 1").fetchone()
        return row is not None

    def search_chunks_exact(
        self,
        document_id: str,
        terms: list[str],
        *,
        limit: int = 10,
    ) -> list[dict]:
        """Search indexed chunks of a document for literal substrings (PDF/DOCX/PPTX grep)."""
        cleaned = [t.strip() for t in terms if t and t.strip()]
        if not document_id or not cleaned:
            return []
        with self._managed_conn() as conn:
            rows = conn.execute(
                """SELECT id, document_id, source, text, heading_text, page_start, page_end,
                          slide_start, slide_end, char_start, char_end
                   FROM chunks
                   WHERE document_id = ?
                   ORDER BY chunk_index ASC""",
                (document_id,),
            ).fetchall()
        lowered_terms = [t.casefold() for t in cleaned]
        matches: list[tuple[int, dict]] = []
        for row in rows:
            text = str(row["text"] or "")
            text_cf = text.casefold()
            hit_count = sum(1 for term in lowered_terms if term in text_cf)
            if hit_count > 0:
                matches.append((hit_count, dict(row)))
        matches.sort(key=lambda item: (-item[0], item[1].get("char_start") or 0))
        return [item[1] for item in matches[:max(1, int(limit))]]

    def search_fts5(
        self,
        query: str,
        top_k: int = 30,
        course: str | None = None,
        document_ids: list[str] | None = None,
        collection: str | None = None,
    ) -> list[RetrievalHit]:
        """Full-text search using FTS5 weighted BM25 ranking with filter pushdown."""
        if int(top_k) <= 0:
            return []
        if document_ids is not None and len(document_ids) == 0:
            return []

        # Build FTS5 query — escape special chars, support multi-word
        fts_query = _build_fts_query(query)
        if not fts_query:
            return []

        where_clauses = ["chunks_fts MATCH ?"]
        params: list[object] = [fts_query]

        if course:
            where_clauses.append("d.course = ?")
            params.append(course)

        if document_ids is not None:
            unique_ids = list(dict.fromkeys(str(doc_id) for doc_id in document_ids if doc_id))
            if not unique_ids:
                return []
            placeholders = ", ".join("?" for _ in unique_ids)
            where_clauses.append(f"d.id IN ({placeholders})")
            params.extend(unique_ids)

        collection_clause = _collection_sql_clause(collection, alias="d")
        if collection_clause:
            where_clauses.append(collection_clause)

        params.append(int(top_k))
        where_sql = " AND ".join(where_clauses)

        # Column order in chunks_fts: text, title, heading_text, source, course, search_text
        # Weight title (4.0) and heading_text (2.5) higher than body text (1.0).
        sql = f"""SELECT c.*, d.title as doc_title, d.course as doc_course,
                         bm25(chunks_fts, 1.0, 4.0, 2.5, 0.5, 0.5, 1.0) as bm25_rank
                  FROM chunks_fts fts
                  JOIN chunks c ON c.rowid = fts.rowid
                  JOIN documents d ON c.document_id = d.id
                  WHERE {where_sql}
                  ORDER BY bm25_rank
                  LIMIT ?"""

        with self._managed_conn() as conn:
            rows = conn.execute(sql, params).fetchall()

        hits = []
        for i, row in enumerate(rows):
            heading_path = json.loads(row["heading_path_json"]) if row["heading_path_json"] else []
            hits.append(
                RetrievalHit(
                    chunk_id=row["id"],
                    document_id=row["document_id"],
                    source=row["source"],
                    text=row["text"],
                    heading_path=heading_path,
                    heading_text=row["heading_text"] or "",
                    page_start=row["page_start"],
                    page_end=row["page_end"],
                    slide_start=row["slide_start"],
                    slide_end=row["slide_end"],
                    char_start=row["char_start"],
                    char_end=row["char_end"],
                    score=abs(row["bm25_rank"]),  # FTS5 bm25 is negative (lower = better)
                    retrievers=["fts5"],
                    debug={"fts_rank": i + 1, "bm25_score": row["bm25_rank"]},
                )
            )
        return hits

    # ── vector status ───────────────────────────────────────────────────

    def mark_vector_indexed(self, document_id: str, content_hash: str) -> None:
        with self._managed_conn() as conn:
            conn.execute(
                """UPDATE documents
                   SET vector_status = 'indexed', vector_indexed_hash = ?, vector_error = NULL
                   WHERE id = ?""",
                (content_hash, document_id),
            )

    def mark_vector_error(self, document_id: str, error: str) -> None:
        with self._managed_conn() as conn:
            conn.execute(
                """UPDATE documents
                   SET vector_status = 'error', vector_error = ?
                   WHERE id = ?""",
                (error, document_id),
            )

    def get_pending_vector_documents(self) -> list[dict]:
        """Documents where vector_status != 'indexed' (pending or error)."""
        with self._managed_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM documents WHERE vector_status != 'indexed'"
            ).fetchall()
        return [dict(r) for r in rows]

    def reset_all_vector_status(self) -> int:
        """Mark all indexed documents pending again before rebuilding the vector index."""
        with self._managed_conn() as conn:
            cursor = conn.execute(
                "UPDATE documents SET vector_status = 'pending', vector_indexed_hash = NULL, vector_error = NULL"
            )
            return int(cursor.rowcount or 0)

    def get_vector_error_samples(self, limit: int = 3) -> list[dict[str, str]]:
        """Return bounded error samples for UI diagnostics."""
        with self._managed_conn() as conn:
            rows = conn.execute(
                """SELECT title, source, vector_error
                   FROM documents
                   WHERE vector_status = 'error' AND COALESCE(vector_error, '') != ''
                   ORDER BY updated_at DESC
                   LIMIT ?""",
                (max(1, min(int(limit), 10)),),
            ).fetchall()
        return [
            {
                "title": str(row["title"] or row["source"] or ""),
                "source": str(row["source"] or ""),
                "error": str(row["vector_error"] or ""),
            }
            for row in rows
        ]

    def get_sample_titles(self, limit: int = 8) -> list[str]:
        """Return distinct document titles/filenames for sample hit-test suggestions."""
        with self._managed_conn() as conn:
            rows = conn.execute(
                """SELECT DISTINCT COALESCE(NULLIF(TRIM(title), ''), source) AS label
                   FROM documents
                   ORDER BY updated_at DESC
                   LIMIT ?""",
                (max(1, min(int(limit), 20)),),
            ).fetchall()
        return [str(row["label"]) for row in rows if row["label"]]

    # ── directory entries ────────────────────────────────────────────────

    def upsert_directory_entry(
        self,
        document_id: str,
        *,
        title: str | None = None,
        summary: str | None = None,
        keywords: list[str] | None = None,
        source: str | None = None,
        path: str | None = None,
        course: str | None = None,
        chunk_count: int = 0,
    ) -> None:
        with self._managed_conn() as conn:
            conn.execute(
                """INSERT INTO directory_entries
                    (document_id, title, summary, keywords_json, source, path, course, chunk_count)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(document_id) DO UPDATE SET
                     title=excluded.title, summary=excluded.summary,
                     keywords_json=excluded.keywords_json, source=excluded.source,
                     path=excluded.path, course=excluded.course,
                     chunk_count=excluded.chunk_count""",
                (
                    document_id, title, summary,
                    json.dumps(keywords or []), source, path, course, chunk_count,
                ),
            )

    def search_directory(
        self, query: str, top_k: int = 8, course: str | None = None
    ) -> list[dict]:
        """Search directory entries by metadata (title, summary, keywords, source)."""
        if int(top_k) <= 0:
            return []
        fts_query = _build_fts_query(query)
        if not fts_query:
            return []

        with self._managed_conn() as conn:
            # Try FTS5 on directory_entries_fts first; fall back to LIKE on error OR empty CJK substring miss
            try:
                if course:
                    rows = conn.execute(
                        """SELECT de.*, rank as bm25_rank
                           FROM directory_entries_fts fts
                           JOIN directory_entries de ON de.rowid = fts.rowid
                           WHERE directory_entries_fts MATCH ? AND de.course = ?
                           ORDER BY rank
                           LIMIT ?""",
                        (fts_query, course, int(top_k)),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """SELECT de.*, rank as bm25_rank
                           FROM directory_entries_fts fts
                           JOIN directory_entries de ON de.rowid = fts.rowid
                           WHERE directory_entries_fts MATCH ?
                           ORDER BY rank
                           LIMIT ?""",
                        (fts_query, int(top_k)),
                    ).fetchall()
                if rows:
                    return [dict(r) for r in rows]
            except Exception:
                # FTS query syntax error — fall back to LIKE
                pass

            # LIKE fallback (escapes NUL bytes and covers CJK substring recall)
            cleaned_query = _CONTROL_CHARS.sub("", query or "").strip()
            if not cleaned_query:
                return []
            like_pattern = f"%{cleaned_query}%"
            if course:
                rows = conn.execute(
                    """SELECT * FROM directory_entries
                       WHERE course = ?
                         AND (title LIKE ? OR summary LIKE ? OR keywords_json LIKE ? OR source LIKE ?)
                       LIMIT ?""",
                    (course, like_pattern, like_pattern, like_pattern, like_pattern, int(top_k)),
                ).fetchall()
            else:
                rows = conn.execute(
                    """SELECT * FROM directory_entries
                       WHERE title LIKE ? OR summary LIKE ? OR keywords_json LIKE ? OR source LIKE ?
                       LIMIT ?""",
                    (like_pattern, like_pattern, like_pattern, like_pattern, int(top_k)),
                ).fetchall()
        return [dict(r) for r in rows]

    # ── retrieval log ───────────────────────────────────────────────────

    def log_retrieval(self, query: str, mode: str, result_count: int) -> None:
        with self._managed_conn() as conn:
            conn.execute(
                """INSERT INTO retrieval_runs (query, mode, result_count, created_at)
                   VALUES (?, ?, ?, datetime('now'))""",
                (query, mode, result_count),
            )

    # ── bulk operations ─────────────────────────────────────────────────

    def clear_all(self) -> None:
        """Delete all data from all tables (for full reindex)."""
        with self.transaction() as conn:
            conn.execute("DELETE FROM retrieval_runs")
            conn.execute("DELETE FROM directory_entries")
            conn.execute("DELETE FROM chunks")
            conn.execute("DELETE FROM documents")

    def rebuild_fts(self) -> None:
        """Rebuild FTS5 index from chunks table.

        Drops and recreates the FTS5 table, then re-populates from chunks.
        Title and course are denormalized in chunks table.
        """
        with self._managed_conn() as conn:
            # Drop triggers first (they reference chunks_fts)
            for trig in ("chunks_ai", "chunks_ad", "chunks_au"):
                conn.execute(f"DROP TRIGGER IF EXISTS {trig}")
            conn.execute("DROP TABLE IF EXISTS chunks_fts")
            conn.execute(
                """CREATE VIRTUAL TABLE chunks_fts USING fts5(
                    text, title, heading_text, source, course, search_text,
                    content='chunks',
                    content_rowid='rowid'
                )"""
            )
            conn.execute(
                """INSERT INTO chunks_fts(rowid, text, title, heading_text, source, course, search_text)
                   SELECT rowid, text, title, heading_text, source, course, search_text FROM chunks"""
            )
            # Recreate triggers
            conn.execute(_CHUNKS_AI_TRIGGER)
            conn.execute(_CHUNKS_AD_TRIGGER)
            conn.execute(_CHUNKS_AU_TRIGGER)

    def get_stats(self) -> dict:
        with self._managed_conn() as conn:
            doc_count = conn.execute("SELECT COUNT(*) as cnt FROM documents").fetchone()["cnt"]
            chunk_count = conn.execute("SELECT COUNT(*) as cnt FROM chunks").fetchone()["cnt"]
            dir_count = conn.execute("SELECT COUNT(*) as cnt FROM directory_entries").fetchone()["cnt"]
            indexed = conn.execute(
                "SELECT COUNT(*) as cnt FROM documents WHERE vector_status = 'indexed'"
            ).fetchone()["cnt"]
            errored = conn.execute(
                "SELECT COUNT(*) as cnt FROM documents WHERE vector_status = 'error'"
            ).fetchone()["cnt"]
        return {
            "documents": doc_count,
            "chunks": chunk_count,
            "directory_entries": dir_count,
            "vector_indexed": indexed,
            "vector_error": errored,
            "vector_pending": doc_count - indexed - errored,
        }


# ── helpers ─────────────────────────────────────────────────────────────

_CJK_RUN_RE = re.compile(r"[\u3400-\u9fff]{2,}")


def _collection_sql_clause(collection: str | None, *, alias: str = "d") -> str:
    """SQL predicate matching ``kb_service._document_classification``."""
    col = (collection or "").strip().lower()
    if not col or col == "all":
        return ""
    norm = f"lower(replace({alias}.source, char(92), '/'))"
    is_wiki = f"({norm} LIKE 'obsidian/wiki/%' OR instr({norm}, '/wiki/') > 0)"
    if col == "wiki":
        return is_wiki
    if col == "material":
        return f"NOT {is_wiki}"
    return ""


def _cjk_bigrams(text: str) -> list[str]:
    grams: list[str] = []
    for run in _CJK_RUN_RE.findall(text):
        grams.extend(run[i:i + 2] for i in range(len(run) - 1))
    return grams


def _search_text(*values: str | None) -> str:
    joined = " ".join(v for v in values if v)
    base = unicodedata.normalize("NFKC", joined).casefold()
    grams = _cjk_bigrams(base)
    if not grams:
        return base
    return f"{base} " + " ".join(dict.fromkeys(grams))


#: 含至少一个词字符（\w 含 CJK）才算能匹配的 token；纯标点丢掉。
_HAS_WORD_CHAR = re.compile(r"\w", re.UNICODE)
#: 控制字符（含 NUL \x00）会截断 SQLite C 层 FTS5 解析器导致 OperationalError。
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _build_fts_query(query: str) -> str:
    """把用户输入变成合法的 FTS5 表达式（多词用 OR 提升召回）。

    修法要点（2026-10-15）：旧实现对 `* ( ) :` 的处理是**在 token 内部插引号**
    （`a*b` → `a"*"b`），外层再包一次引号，生成 `"a"*"b"` 这种不合法表达式 ——
    FTS5 会把随后的裸 token 当成**列名**（`no such column: 数学`）或直接报语法错，
    结果是 FTS 腿**静默返回空**。正确做法很简单：
      - 先剥离控制字符（特别是 NUL `\x00`），把用户写的引号去掉；
      - 每个 token 整体加一层引号，引号内的 `* ( ) : AND OR NOT NEAR` 全是字面量；
      - 完全不含词字符的 token（例如 `***`）直接丢掉，不生成残破表达式。
    """
    from rag.evidence_quality import strip_retrieval_lead_in

    sanitized = _CONTROL_CHARS.sub(" ", str(query or ""))
    normalized = strip_retrieval_lead_in(sanitized).casefold().strip()
    tokens = list(dict.fromkeys([*normalized.split(), *_cjk_bigrams(normalized)]))
    atoms: list[str] = []
    for token in tokens:
        # 用户写的引号是查询语法，不是内容；去掉它，避免生成 """…""" 这种边界形态。
        cleaned = token.replace('"', "").strip()
        if not cleaned or not _HAS_WORD_CHAR.search(cleaned):
            continue
        # 引号内的一切都是字面量：这里只需把内部的 " 再翻倍（上面已去掉，属于防御）。
        atoms.append('"' + cleaned.replace('"', '""') + '"')

    if not atoms:
        return ""

    return " OR ".join(atoms)

def make_chunk_row(
    chunk_id: str,
    document_id: str,
    source: str,
    chunk_index: int,
    text: str,
    *,
    title: str = "",
    course: str = "",
    heading_path: list[str] | None = None,
    heading_text: str = "",
    heading_level: int = 0,
    section_id: str = "",
    chunk_index_in_section: int = 0,
    page_start: int | None = None,
    page_end: int | None = None,
    slide_start: int | None = None,
    slide_end: int | None = None,
    char_start: int | None = None,
    char_end: int | None = None,
    metadata: dict | None = None,
) -> dict:
    """Build a chunk dict ready for insert_chunks()."""
    return {
        "id": chunk_id,
        "document_id": document_id,
        "source": source,
        "chunk_index": chunk_index,
        "text": text,
        "title": title,
        "course": course,
        "heading_path_json": json.dumps(heading_path or []),
        "heading_text": heading_text,
        "heading_level": heading_level,
        "section_id": section_id,
        "chunk_index_in_section": chunk_index_in_section,
        "page_start": page_start,
        "page_end": page_end,
        "slide_start": slide_start,
        "slide_end": slide_end,
        "char_start": char_start,
        "char_end": char_end,
        "metadata_json": json.dumps(metadata or {}),
    }


def chunk_row_to_hit(row: dict) -> RetrievalHit:
    """Convert a SQLite chunk row to a RetrievalHit."""
    heading_path = json.loads(row["heading_path_json"]) if row.get("heading_path_json") else []
    return RetrievalHit(
        chunk_id=row["id"],
        document_id=row["document_id"],
        source=row["source"],
        text=row["text"],
        heading_path=heading_path,
        heading_text=row.get("heading_text", ""),
        page_start=row.get("page_start"),
        page_end=row.get("page_end"),
        slide_start=row.get("slide_start"),
        slide_end=row.get("slide_end"),
        char_start=row.get("char_start"),
        char_end=row.get("char_end"),
    )


# ── SQL schema ──────────────────────────────────────────────────────────

_CHUNKS_AI_TRIGGER = """CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
    INSERT INTO chunks_fts(rowid, text, title, heading_text, source, course, search_text)
    VALUES (new.rowid, new.text, new.title, new.heading_text, new.source, new.course, new.search_text);
END;"""

_CHUNKS_AD_TRIGGER = """CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, text, title, heading_text, source, course, search_text)
    VALUES ('delete', old.rowid, old.text, old.title, old.heading_text, old.source, old.course, old.search_text);
END;"""

_CHUNKS_AU_TRIGGER = """CREATE TRIGGER IF NOT EXISTS chunks_au AFTER UPDATE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, text, title, heading_text, source, course, search_text)
    VALUES ('delete', old.rowid, old.text, old.title, old.heading_text, old.source, old.course, old.search_text);
    INSERT INTO chunks_fts(rowid, text, title, heading_text, source, course, search_text)
    VALUES (new.rowid, new.text, new.title, new.heading_text, new.source, new.course, new.search_text);
END;"""

_SCHEMA_SQL = """
-- Document metadata
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL UNIQUE,
    path TEXT,
    kind TEXT,
    title TEXT,
    course TEXT,
    tags_json TEXT,
    summary TEXT,
    content_hash TEXT,
    vector_status TEXT DEFAULT 'pending',
    vector_indexed_hash TEXT,
    vector_error TEXT,
    extraction_status TEXT DEFAULT 'complete',
    extraction_parser TEXT,
    extraction_total_units INTEGER DEFAULT 0,
    extraction_extracted_units INTEGER DEFAULT 0,
    extraction_empty_units INTEGER DEFAULT 0,
    extraction_characters INTEGER DEFAULT 0,
    extraction_image_count INTEGER DEFAULT 0,
    extraction_warnings_json TEXT,
    updated_at TEXT
);

-- Text chunks (title, course denormalized from documents for FTS5)
CREATE TABLE IF NOT EXISTS chunks (
    id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    source TEXT NOT NULL,
    chunk_index INTEGER,
    text TEXT NOT NULL,
    title TEXT,
    course TEXT,
    search_text TEXT NOT NULL DEFAULT '',
    heading_path_json TEXT,
    heading_text TEXT,
    heading_level INTEGER,
    section_id TEXT,
    chunk_index_in_section INTEGER,
    page_start INTEGER,
    page_end INTEGER,
    slide_start INTEGER,
    slide_end INTEGER,
    char_start INTEGER,
    char_end INTEGER,
    metadata_json TEXT
);

-- FTS5 full-text index (content-synced with chunks table)
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    text, title, heading_text, source, course, search_text,
    content='chunks',
    content_rowid='rowid'
);

-- Directory entries
CREATE TABLE IF NOT EXISTS directory_entries (
    document_id TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
    title TEXT,
    summary TEXT,
    keywords_json TEXT,
    source TEXT,
    path TEXT,
    course TEXT,
    chunk_count INTEGER
);

-- Directory FTS5 (content-synced with directory_entries)
CREATE VIRTUAL TABLE IF NOT EXISTS directory_entries_fts USING fts5(
    title, summary, keywords_json, source,
    content='directory_entries',
    content_rowid='rowid'
);

-- Retrieval log
CREATE TABLE IF NOT EXISTS retrieval_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    query TEXT,
    mode TEXT,
    result_count INTEGER,
    created_at TEXT
);

-- Indexes for common queries
CREATE INDEX IF NOT EXISTS idx_chunks_document ON chunks(document_id);
CREATE INDEX IF NOT EXISTS idx_chunks_source ON chunks(source);
CREATE INDEX IF NOT EXISTS idx_documents_course ON documents(course);
CREATE INDEX IF NOT EXISTS idx_documents_source ON documents(source);
CREATE INDEX IF NOT EXISTS idx_documents_vector_status ON documents(vector_status);

-- FTS5 triggers for chunks
""" + _CHUNKS_AI_TRIGGER + "\n" + _CHUNKS_AD_TRIGGER + "\n" + _CHUNKS_AU_TRIGGER + """

-- FTS5 triggers for directory_entries (insert)
CREATE TRIGGER IF NOT EXISTS dir_ai AFTER INSERT ON directory_entries BEGIN
    INSERT INTO directory_entries_fts(rowid, title, summary, keywords_json, source)
    VALUES (new.rowid, new.title, new.summary, new.keywords_json, new.source);
END;

-- FTS5 triggers for directory_entries (delete)
CREATE TRIGGER IF NOT EXISTS dir_ad AFTER DELETE ON directory_entries BEGIN
    INSERT INTO directory_entries_fts(directory_entries_fts, rowid, title, summary, keywords_json, source)
    VALUES ('delete', old.rowid, old.title, old.summary, old.keywords_json, old.source);
END;

-- FTS5 triggers for directory_entries (update)
CREATE TRIGGER IF NOT EXISTS dir_au AFTER UPDATE ON directory_entries BEGIN
    INSERT INTO directory_entries_fts(directory_entries_fts, rowid, title, summary, keywords_json, source)
    VALUES ('delete', old.rowid, old.title, old.summary, old.keywords_json, old.source);
    INSERT INTO directory_entries_fts(rowid, title, summary, keywords_json, source)
    VALUES (new.rowid, new.title, new.summary, new.keywords_json, new.source);
END;
"""

# P5G.0: extraction-report columns added at runtime for databases created
# before extraction reports existed. Keep in sync with the CREATE TABLE
# documents definition above.
_EXTRACTION_COLUMNS = {
    "extraction_status": "TEXT DEFAULT 'complete'",
    "extraction_parser": "TEXT",
    "extraction_total_units": "INTEGER DEFAULT 0",
    "extraction_extracted_units": "INTEGER DEFAULT 0",
    "extraction_empty_units": "INTEGER DEFAULT 0",
    "extraction_characters": "INTEGER DEFAULT 0",
    "extraction_image_count": "INTEGER DEFAULT 0",
    "extraction_warnings_json": "TEXT",
}
