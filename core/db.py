"""Shared SQLite helpers.

Every store in the project opens its own SQLite database; this module owns the
one correct way to do it so PRAGMA settings, busy timeout, row factory, and —
critically — connection close semantics are consistent.

Note: ``with sqlite3.connect(...)`` does NOT close the connection; it only
wraps a transaction. Use :func:`open_connection` instead.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import weakref
from contextlib import contextmanager
from typing import Iterator

DEFAULT_BUSY_TIMEOUT_MS = 5000

_WAL_ENABLED: set[tuple[str, int, int]] = set()
_POOL_LOCK = threading.Lock()
_LIVE_STORE_CONNS: dict[int, tuple[str, sqlite3.Connection]] = {}


def _track_connection(path: str, conn: sqlite3.Connection) -> None:
    norm = os.path.realpath(path)
    with _POOL_LOCK:
        _LIVE_STORE_CONNS[id(conn)] = (norm, conn)


def _untrack_and_close(conn: sqlite3.Connection | None) -> None:
    if conn is None:
        return
    with _POOL_LOCK:
        _LIVE_STORE_CONNS.pop(id(conn), None)
    try:
        conn.close()
    except Exception:
        pass


def close_all_connections(path_prefix: str | None = None) -> int:
    """Close cached store connections (optionally restricted to ``path_prefix``).

    Called before backup restore, sidecar cleanup, and test teardown so Windows
    never hits ``WinError 32`` when replacing or deleting SQLite files.
    """
    prefix = os.path.realpath(path_prefix) if path_prefix else None
    to_close: list[sqlite3.Connection] = []
    with _POOL_LOCK:
        for cid, (norm_path, conn) in list(_LIVE_STORE_CONNS.items()):
            if prefix is None or norm_path == prefix or norm_path.startswith(prefix + os.sep):
                to_close.append(conn)
                _LIVE_STORE_CONNS.pop(cid, None)
    for conn in to_close:
        try:
            conn.close()
        except Exception:
            pass
    return len(to_close)


def create_connection(
    path: str,
    *,
    wal: bool = True,
    busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
    check_same_thread: bool = True,
) -> sqlite3.Connection:
    """Create a configured connection. Caller owns closing it."""
    connection = sqlite3.connect(path, check_same_thread=check_same_thread)
    connection.row_factory = sqlite3.Row
    connection.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
    if wal:
        ident = _file_identity(path)
        if ident is None or ident not in _WAL_ENABLED:
            connection.execute("PRAGMA journal_mode=WAL")
            ident_after = _file_identity(path)
            if ident_after is not None:
                _WAL_ENABLED.add(ident_after)
        # In WAL mode, synchronous=NORMAL is officially crash-safe and avoids a
        # full FlushFileBuffers fsync on every single commit.
        connection.execute("PRAGMA synchronous=NORMAL")
    connection.execute("PRAGMA cache_size=-16000")
    connection.execute("PRAGMA temp_store=MEMORY")
    connection.execute("PRAGMA foreign_keys=ON")
    return connection


def _close_bucket(conns: list[sqlite3.Connection]) -> None:
    while conns:
        _untrack_and_close(conns.pop())


class SQLiteStoreMixin:
    """Thread-local persistent SQLite connection reuse with safe Windows cleanup.

    Stores inherit this mixin and call ``self._init_sqlite_pool(path)`` in
    ``__init__``. Every ``with self._managed_conn() as conn:`` reuses the
    current thread's open connection (~150x faster on Windows NTFS than
    reopening per query), supports re-entrant ``with self.transaction():``
    batching (~900x faster), and deterministically closes handles via
    ``close()``, ``weakref.finalize``, or ``close_all_connections()``.
    """

    def _init_sqlite_pool(
        self,
        db_path: str,
        *,
        wal: bool = True,
        busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
    ) -> None:
        self._pool_db_path = str(db_path)
        self._pool_wal = wal
        self._pool_busy_timeout_ms = busy_timeout_ms
        self._pool_local = threading.local()
        self._pool_bucket: list[sqlite3.Connection] = []
        self._pool_finalizer = weakref.finalize(self, _close_bucket, self._pool_bucket)

    def _get_pooled_conn(self) -> sqlite3.Connection:
        conn: sqlite3.Connection | None = getattr(self._pool_local, "conn", None)
        if conn is not None:
            # Verify the connection wasn't closed by close_all_connections() or
            # invalidated because the underlying file was deleted/replaced.
            with _POOL_LOCK:
                still_tracked = id(conn) in _LIVE_STORE_CONNS
            if still_tracked:
                return conn
            self._pool_local.conn = None

        parent = os.path.dirname(os.path.abspath(self._pool_db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        conn = create_connection(
            self._pool_db_path,
            wal=self._pool_wal,
            busy_timeout_ms=self._pool_busy_timeout_ms,
        )
        _track_connection(self._pool_db_path, conn)
        self._pool_local.conn = conn
        self._pool_bucket.append(conn)
        return conn

    @contextmanager
    def _managed_conn(self) -> Iterator[sqlite3.Connection]:
        conn = self._get_pooled_conn()
        depth = int(getattr(self._pool_local, "tx_depth", 0))
        self._pool_local.tx_depth = depth + 1
        try:
            yield conn
            if depth == 0 and conn.in_transaction:
                conn.commit()
        except Exception:
            if depth == 0 and conn.in_transaction:
                conn.rollback()
            raise
        finally:
            self._pool_local.tx_depth = depth

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Batch multiple store operations into a single SQLite transaction."""
        with self._managed_conn() as conn:
            yield conn

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def close(self) -> None:
        """Close all cached SQLite connections owned by this store."""
        if hasattr(self, "_pool_local"):
            self._pool_local.conn = None
            self._pool_local.tx_depth = 0
        if hasattr(self, "_pool_bucket"):
            _close_bucket(self._pool_bucket)


@contextmanager
def open_connection(
    path: str,
    *,
    wal: bool = True,
    busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
) -> Iterator[sqlite3.Connection]:
    """Context manager: commit on success, rollback on error, always close."""
    connection = create_connection(path, wal=wal, busy_timeout_ms=busy_timeout_ms)
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def begin_immediate(connection: sqlite3.Connection) -> None:
    """Take the write lock now instead of at the first write (P1-14).

    Read-modify-write needs it up front: with a deferred begin two callers can
    read the same snapshot, and the loser fails with SQLITE_BUSY_SNAPSHOT at
    commit time - after all the work is done. Safe to call inside a
    transaction that is already open.
    """
    if connection.in_transaction:
        return
    connection.execute("BEGIN IMMEDIATE")


def ensure_columns(
    connection: sqlite3.Connection,
    table: str,
    columns: dict[str, str],
) -> None:
    """Idempotent column migration: adds any column missing from ``table``.

    ``columns`` maps column name to its DDL fragment, e.g.
    ``{"difficulty": "TEXT DEFAULT 'medium'"}``.
    """
    existing = {
        row[1] for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
    }
    for name, ddl in columns.items():
        if name not in existing:
            connection.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


# ── 一次性迁移记账 ─────────────────────────────────────────────────────
#
# 各个 store 在构造时跑「建表 + 补列 + 回填」。这些语句本身幂等，但每个请求都会新建 store，
# 于是纯读请求也在执行 executescript、全表扫描甚至 UPDATE 写事务（2026-11-11 审查：
# KBSQLiteStore 每次约 10ms，QuizStore 每次构造都提交一次回填）。
# 这里按「这个库文件」记一次：键里带文件的 inode 与创建时间，库被删掉重建后会重新迁移。

_MIGRATED: set[tuple[str, str, int, int]] = set()


def _file_identity(path: str) -> tuple[str, int, int] | None:
    import os

    try:
        stat = os.stat(path)
    except OSError:
        return None
    born = getattr(stat, "st_birthtime_ns", None) or stat.st_ctime_ns
    return (os.path.realpath(path), int(stat.st_ino), int(born))


def schema_migrated(scope: str, path: str) -> bool:
    """这个库文件在本进程里是否已经由 ``scope`` 迁移过。"""
    identity = _file_identity(path)
    return identity is not None and (scope, *identity) in _MIGRATED


def mark_schema_migrated(scope: str, path: str) -> None:
    identity = _file_identity(path)
    if identity is not None:
        _MIGRATED.add((scope, *identity))


def clear_schema_migrated_cache(path_prefix: str | None = None) -> None:
    """Drop cached schema-migration entries (e.g. after restore or rollback)."""
    close_all_connections(path_prefix)
    if path_prefix is None:
        _MIGRATED.clear()
        _WAL_ENABLED.clear()
        return

    prefix = os.path.realpath(path_prefix)
    to_remove = {
        entry for entry in _MIGRATED
        if entry[1] == prefix or entry[1].startswith(prefix + os.sep)
    }
    _MIGRATED.difference_update(to_remove)
    wal_remove = {
        entry for entry in _WAL_ENABLED
        if entry[0] == prefix or entry[0].startswith(prefix + os.sep)
    }
    _WAL_ENABLED.difference_update(wal_remove)


def remove_sqlite_sidecars(db_path: str) -> None:
    """Delete WAL/SHM/journal sidecars next to ``db_path`` before replacing it.

    Replacing a ``.db`` file while a stale ``-wal`` remains on disk can make
    SQLite replay old WAL frames onto the restored database and corrupt it.
    """
    close_all_connections(db_path)

    for suffix in ("-wal", "-shm", "-journal"):
        sidecar = f"{db_path}{suffix}"
        if os.path.exists(sidecar):
            try:
                os.remove(sidecar)
            except OSError:
                pass


def integrity_check_sqlite(path: str, *, busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS) -> tuple[bool, str]:
    """Run ``PRAGMA integrity_check`` on a SQLite file and always close it."""
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(path)
        conn.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
        rows = conn.execute("PRAGMA integrity_check").fetchall()
        messages = [str(row[0]) for row in rows if row]
        if messages == ["ok"]:
            return True, "ok"
        return False, "; ".join(messages) or "integrity_check returned empty result"
    except sqlite3.DatabaseError as exc:
        return False, str(exc)
    finally:
        if conn is not None:
            conn.close()


def backup_sqlite(
    source_path: str,
    dest_path: str,
    *,
    busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
) -> None:
    """Create a WAL-consistent single-file snapshot using SQLite's online backup API.

    The destination file is verified with ``PRAGMA integrity_check`` before returning.
    """
    import os

    os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)
    if os.path.exists(dest_path):
        os.remove(dest_path)
    remove_sqlite_sidecars(dest_path)

    src: sqlite3.Connection | None = None
    dst: sqlite3.Connection | None = None
    try:
        src = sqlite3.connect(source_path)
        src.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
        dst = sqlite3.connect(dest_path)
        dst.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
        src.backup(dst)
        dst.commit()
    finally:
        if dst is not None:
            dst.close()
        if src is not None:
            src.close()

    ok, detail = integrity_check_sqlite(dest_path, busy_timeout_ms=busy_timeout_ms)
    if not ok:
        if os.path.exists(dest_path):
            try:
                os.remove(dest_path)
            except OSError:
                pass
        raise sqlite3.DatabaseError(f"SQLite backup integrity check failed ({os.path.basename(source_path)}): {detail}")
