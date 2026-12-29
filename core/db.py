"""Shared SQLite helpers and process-wide thread-safe connection pool.

Every store in the project opens its own SQLite database; this module owns the
one correct way to do it so PRAGMA settings, busy timeout, row factory, URI
escaping, and — critically — cross-thread connection close semantics are
consistent on Windows (avoiding silent ProgrammingError swallowing and WinError 32).

Note: ``with sqlite3.connect(...)`` does NOT close the connection; it only
wraps a transaction. Use :func:`open_connection`, :func:`open_readonly_connection`,
:func:`open_write_transaction`, or :class:`SQLiteStoreMixin` instead.
"""

from __future__ import annotations

import atexit
import os
import sqlite3
import threading
import weakref
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Iterator

DEFAULT_BUSY_TIMEOUT_MS = 5000
_POOL_MAX_SIZE = 64

_POOL_LOCK = threading.RLock()
_REGISTRY_LOCK = threading.RLock()
_WAL_ENABLED: set[tuple[str, int, int]] = set()
_MIGRATED: set[tuple[str, str, int, int]] = set()


@dataclass
class _PooledEntry:
    key: tuple[str, bool]
    norm_path: str
    db_path: str
    wal: bool
    busy_timeout_ms: int
    conn: sqlite3.Connection
    identity: tuple[str, int, int] | None
    lock: threading.RLock = field(default_factory=threading.RLock)
    tx_depth: int = 0
    owners: int = 0
    closed: bool = False
    close_pending: bool = False


_POOLED_CONNS: OrderedDict[tuple[str, bool], _PooledEntry] = OrderedDict()
_LIVE_STORE_CONNS: dict[int, tuple[str, sqlite3.Connection, threading.RLock | None, bool]] = {}


def _norm_db_path(path: str | os.PathLike[str]) -> str:
    return os.path.normcase(os.path.realpath(os.fspath(path)))


def sqlite_uri_path(
    path: str | os.PathLike[str],
    *,
    mode: str | None = None,
    immutable: bool = False,
) -> str:
    """Build a properly escaped ``file:`` SQLite URI for any OS path.

    Escapes ``%`` first, then ``?`` and ``#`` so paths like ``C# 100% 课程`` or
    POSIX paths containing ``?`` never break SQLite URI parsing.
    """
    raw = os.fspath(path)
    # Preserve POSIX absolute paths passed directly (e.g. in cross-platform unit tests on Windows).
    if not (raw.startswith("/") and not raw.startswith("//")):
        raw = os.path.abspath(raw)
    posix = raw.replace("\\", "/")
    escaped = posix.replace("%", "%25").replace("?", "%3F").replace("#", "%23")
    if escaped.startswith("//"):
        uri = f"file:{escaped}"
    elif escaped.startswith("/"):
        uri = f"file://{escaped}"
    else:
        uri = f"file:///{escaped}"

    params: list[str] = []
    if mode:
        params.append(f"mode={mode}")
    if immutable:
        params.append("immutable=1")
    if params:
        uri = f"{uri}?{'&'.join(params)}"
    return uri


@contextmanager
def open_readonly_connection(
    path: str | os.PathLike[str],
    *,
    busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
    check_same_thread: bool = False,
) -> Iterator[sqlite3.Connection]:
    """Open a read-only SQLite connection using an escaped URI and always close it."""
    uri = sqlite_uri_path(path, mode="ro")
    connection = sqlite3.connect(uri, uri=True, check_same_thread=check_same_thread)
    connection.row_factory = sqlite3.Row
    connection.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
    connection.execute("PRAGMA query_only=ON")
    try:
        yield connection
    finally:
        connection.close()


def _is_already_closed_error(exc: sqlite3.ProgrammingError) -> bool:
    return "closed database" in str(exc).lower()


def _safe_close_conn(
    conn: sqlite3.Connection,
    *,
    wal: bool = True,
    lock: threading.RLock | None = None,
) -> None:
    """Safely checkpoint WAL (TRUNCATE) and close a SQLite connection.

    Never silently swallows cross-thread ``ProgrammingError``; pooled and
    helper-created connections default to ``check_same_thread=False`` so
    cross-thread close always releases Windows OS handles cleanly.
    """
    if lock is not None:
        with lock:
            _safe_close_conn(conn, wal=wal, lock=None)
        return

    try:
        if conn.in_transaction:
            conn.rollback()
    except sqlite3.ProgrammingError as exc:
        if not _is_already_closed_error(exc):
            raise
        return
    except sqlite3.OperationalError:
        pass

    if wal:
        try:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.ProgrammingError as exc:
            if not _is_already_closed_error(exc):
                raise
            return
        except sqlite3.OperationalError:
            # Busy/readonly DB — still proceed to close the handle cleanly.
            pass

    try:
        conn.close()
    except sqlite3.ProgrammingError as exc:
        if not _is_already_closed_error(exc):
            raise


def _close_entry(entry: _PooledEntry) -> bool:
    """Close a pooled entry safely, deferring if a transaction is active on it."""
    with entry.lock:
        if entry.closed:
            return False
        if entry.tx_depth > 0:
            entry.close_pending = True
            return False
        entry.closed = True
        entry.close_pending = False
        _safe_close_conn(entry.conn, wal=entry.wal)
        return True


def _track_connection(
    path: str,
    conn: sqlite3.Connection,
    *,
    lock: threading.RLock | None = None,
    wal: bool = True,
) -> None:
    norm = _norm_db_path(path)
    with _POOL_LOCK:
        _LIVE_STORE_CONNS[id(conn)] = (norm, conn, lock, wal)


def _untrack_and_close(conn: sqlite3.Connection | None) -> None:
    if conn is None:
        return
    lock: threading.RLock | None = None
    wal = True
    with _POOL_LOCK:
        tracked = _LIVE_STORE_CONNS.pop(id(conn), None)
        if tracked is not None:
            _norm, _conn, lock, wal = tracked
    _safe_close_conn(conn, wal=wal, lock=lock)


def _matches_prefix(norm_path: str, norm_prefix: str | None) -> bool:
    if norm_prefix is None:
        return True
    return norm_path == norm_prefix or norm_path.startswith(norm_prefix + os.sep)


def close_pooled_connection(
    db_path: str | os.PathLike[str],
    *,
    wal: bool | None = None,
) -> int:
    """Close pooled connection(s) for one database path."""
    norm = _norm_db_path(db_path)
    entries: list[_PooledEntry] = []
    with _POOL_LOCK:
        for key in list(_POOLED_CONNS.keys()):
            if key[0] == norm and (wal is None or key[1] == bool(wal)):
                entries.append(_POOLED_CONNS.pop(key))
    closed = 0
    for entry in entries:
        if _close_entry(entry):
            closed += 1
    return closed


def active_pooled_connection_count(path_prefix: str | os.PathLike[str] | None = None) -> int:
    """Return the count of live pooled connections (optionally scoped to ``path_prefix``)."""
    norm_prefix = _norm_db_path(path_prefix) if path_prefix else None
    with _POOL_LOCK:
        return sum(
            1
            for entry in _POOLED_CONNS.values()
            if not entry.closed and _matches_prefix(entry.norm_path, norm_prefix)
        )


def close_all_connections(path_prefix: str | os.PathLike[str] | None = None) -> int:
    """Close cached store connections (optionally restricted to ``path_prefix``).

    Called before backup restore, sidecar cleanup, process shutdown, and test
    teardown so Windows never hits ``WinError 32`` when replacing or deleting
    SQLite files.
    """
    norm_prefix = _norm_db_path(path_prefix) if path_prefix else None
    pooled_to_close: list[_PooledEntry] = []
    direct_to_close: list[tuple[sqlite3.Connection, threading.RLock | None, bool]] = []
    with _POOL_LOCK:
        for key in list(_POOLED_CONNS.keys()):
            entry = _POOLED_CONNS[key]
            if _matches_prefix(entry.norm_path, norm_prefix):
                pooled_to_close.append(_POOLED_CONNS.pop(key))
        for cid, (norm_path, conn, lock, wal) in list(_LIVE_STORE_CONNS.items()):
            if _matches_prefix(norm_path, norm_prefix):
                direct_to_close.append((conn, lock, wal))
                _LIVE_STORE_CONNS.pop(cid, None)

    closed = 0
    for entry in pooled_to_close:
        if _close_entry(entry):
            closed += 1
    for conn, lock, wal in direct_to_close:
        _safe_close_conn(conn, wal=wal, lock=lock)
        closed += 1
    return closed


def create_connection(
    path: str | os.PathLike[str],
    *,
    wal: bool = True,
    busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
    check_same_thread: bool = False,
) -> sqlite3.Connection:
    """Create a configured SQLite connection. Caller owns closing it.

    Defaults to ``check_same_thread=False`` so cross-thread close/cleanup on
    Windows never raises ``ProgrammingError`` and leaks file handles. For brand-
    new databases, ``PRAGMA auto_vacuum=INCREMENTAL`` is configured BEFORE
    ``PRAGMA journal_mode=WAL``.
    """
    path_str = os.fspath(path)
    is_new_db = path_str != ":memory:" and (
        not os.path.exists(path_str) or os.path.getsize(path_str) == 0
    )
    connection = sqlite3.connect(path_str, check_same_thread=check_same_thread)
    connection.row_factory = sqlite3.Row
    connection.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
    if is_new_db:
        # Must be set before any tables are created or WAL initializes page 1.
        connection.execute("PRAGMA auto_vacuum=INCREMENTAL")
    if wal:
        ident = _file_identity(path_str)
        with _REGISTRY_LOCK:
            already_wal = ident is not None and ident in _WAL_ENABLED
        if not already_wal:
            connection.execute("PRAGMA journal_mode=WAL")
            ident_after = _file_identity(path_str)
            if ident_after is not None:
                with _REGISTRY_LOCK:
                    _WAL_ENABLED.add(ident_after)
        # In WAL mode, synchronous=NORMAL is officially crash-safe and avoids a
        # full FlushFileBuffers fsync on every single commit.
        connection.execute("PRAGMA synchronous=NORMAL")
    connection.execute("PRAGMA cache_size=-16000")
    connection.execute("PRAGMA temp_store=MEMORY")
    connection.execute("PRAGMA foreign_keys=ON")
    return connection


def _release_store_owner(owner_state: list[_PooledEntry | None]) -> None:
    """Decrement a pooled entry's live store owner count and close it when idle."""
    to_close: _PooledEntry | None = None
    with _POOL_LOCK:
        entry = owner_state[0]
        if entry is None:
            return
        owner_state[0] = None
        entry.owners = max(0, entry.owners - 1)
        if entry.owners == 0 and not entry.closed:
            if _POOLED_CONNS.get(entry.key) is entry:
                _POOLED_CONNS.pop(entry.key, None)
            to_close = entry
    if to_close is not None:
        _close_entry(to_close)


def _acquire_pooled_entry(
    db_path: str,
    *,
    wal: bool = True,
    busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
    owner_state: list[_PooledEntry | None] | None = None,
) -> _PooledEntry:
    """Acquire a live process-wide pooled entry with its per-connection RLock held."""
    norm = _norm_db_path(db_path)
    key = (norm, bool(wal))
    while True:
        stale_or_evicted: list[_PooledEntry] = []
        with _POOL_LOCK:
            entry = _POOLED_CONNS.get(key)
            if entry is not None:
                cur_ident = _file_identity(entry.db_path)
                if entry.closed or (entry.identity is not None and cur_ident != entry.identity):
                    _POOLED_CONNS.pop(key, None)
                    stale_or_evicted.append(entry)
                    entry = None
                else:
                    _POOLED_CONNS.move_to_end(key)

            if entry is None:
                parent = os.path.dirname(os.path.abspath(db_path))
                if parent:
                    os.makedirs(parent, exist_ok=True)
                conn = create_connection(
                    db_path,
                    wal=wal,
                    busy_timeout_ms=busy_timeout_ms,
                    check_same_thread=False,
                )
                entry = _PooledEntry(
                    key=key,
                    norm_path=norm,
                    db_path=os.path.realpath(db_path),
                    wal=bool(wal),
                    busy_timeout_ms=int(busy_timeout_ms),
                    conn=conn,
                    identity=_file_identity(db_path),
                )
                _POOLED_CONNS[key] = entry
                if len(_POOLED_CONNS) > _POOL_MAX_SIZE:
                    for cand_key, cand in list(_POOLED_CONNS.items()):
                        if len(_POOLED_CONNS) <= _POOL_MAX_SIZE:
                            break
                        if cand_key == key:
                            continue
                        if cand.lock.acquire(blocking=False):
                            try:
                                if cand.tx_depth == 0:
                                    _POOLED_CONNS.pop(cand_key, None)
                                    stale_or_evicted.append(cand)
                            finally:
                                cand.lock.release()

            if owner_state is not None and owner_state[0] is not entry:
                prev = owner_state[0]
                if prev is not None:
                    prev.owners = max(0, prev.owners - 1)
                    if prev.owners == 0 and not prev.closed:
                        if _POOLED_CONNS.get(prev.key) is prev:
                            _POOLED_CONNS.pop(prev.key, None)
                        stale_or_evicted.append(prev)
                owner_state[0] = entry
                entry.owners += 1

        for old in stale_or_evicted:
            _close_entry(old)

        entry.lock.acquire()
        if entry.closed:
            entry.lock.release()
            continue
        if entry.tx_depth == 0 and int(busy_timeout_ms) != entry.busy_timeout_ms:
            entry.conn.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
            entry.busy_timeout_ms = int(busy_timeout_ms)
        return entry


@contextmanager
def pooled_connection(
    db_path: str | os.PathLike[str],
    *,
    wal: bool = True,
    busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
    immediate: bool = False,
    owner_state: list[_PooledEntry | None] | None = None,
) -> Iterator[sqlite3.Connection]:
    """Borrow the process-wide pooled connection for ``db_path`` under its RLock."""
    entry = _acquire_pooled_entry(
        os.fspath(db_path),
        wal=wal,
        busy_timeout_ms=busy_timeout_ms,
        owner_state=owner_state,
    )
    depth = entry.tx_depth
    entry.tx_depth = depth + 1
    try:
        if immediate and not entry.conn.in_transaction:
            begin_immediate(entry.conn)
        yield entry.conn
        if depth == 0 and entry.conn.in_transaction:
            entry.conn.commit()
    except Exception:
        if depth == 0 and entry.conn.in_transaction:
            entry.conn.rollback()
        raise
    finally:
        entry.tx_depth = depth
        if depth == 0 and entry.close_pending and not entry.closed:
            entry.closed = True
            entry.close_pending = False
            try:
                _safe_close_conn(entry.conn, wal=entry.wal)
            finally:
                entry.lock.release()
        else:
            entry.lock.release()


class SQLiteStoreMixin:
    """Process-wide thread-safe SQLite connection pool mixin with safe Windows cleanup.

    Stores inherit this mixin and call ``self._init_sqlite_pool(path)`` in
    ``__init__``. Every ``with self._managed_conn() as conn:`` reuses the
    process-wide pooled connection (``check_same_thread=False`` serialized by a
    per-connection ``RLock``), supports re-entrant ``with self.transaction():``
    batching (with ``BEGIN IMMEDIATE``), and deterministically checkpoints WAL
    and closes handles when the last live store owner closes or is garbage-
    collected, or via ``close_all_connections()``.
    """

    def _init_sqlite_pool(
        self,
        db_path: str | os.PathLike[str],
        *,
        wal: bool = True,
        busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
    ) -> None:
        self._pool_db_path = os.fspath(db_path)
        self._pool_wal = bool(wal)
        self._pool_busy_timeout_ms = int(busy_timeout_ms)
        self._pool_owner_state: list[_PooledEntry | None] = [None]
        self._pool_finalizer = weakref.finalize(
            self, _release_store_owner, self._pool_owner_state
        )

    def _get_pooled_conn(self) -> sqlite3.Connection:
        entry = _acquire_pooled_entry(
            self._pool_db_path,
            wal=self._pool_wal,
            busy_timeout_ms=self._pool_busy_timeout_ms,
            owner_state=getattr(self, "_pool_owner_state", None),
        )
        try:
            return entry.conn
        finally:
            entry.lock.release()

    @contextmanager
    def _managed_conn(self, *, immediate: bool = False) -> Iterator[sqlite3.Connection]:
        with pooled_connection(
            self._pool_db_path,
            wal=self._pool_wal,
            busy_timeout_ms=self._pool_busy_timeout_ms,
            immediate=immediate,
            owner_state=getattr(self, "_pool_owner_state", None),
        ) as conn:
            yield conn

    @contextmanager
    def transaction(self, *, immediate: bool = True) -> Iterator[sqlite3.Connection]:
        """Batch multiple store operations into a single SQLite transaction."""
        with self._managed_conn(immediate=immediate) as conn:
            yield conn

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def close(self) -> None:
        """Release this store's ownership of the pooled SQLite connection."""
        owner_state = getattr(self, "_pool_owner_state", None)
        if owner_state is not None:
            _release_store_owner(owner_state)
        elif hasattr(self, "_pool_db_path"):
            close_pooled_connection(self._pool_db_path, wal=self._pool_wal)


@contextmanager
def open_connection(
    path: str | os.PathLike[str],
    *,
    wal: bool = True,
    busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
) -> Iterator[sqlite3.Connection]:
    """Context manager: commit on success, rollback on error, always close."""
    connection = create_connection(path, wal=wal, busy_timeout_ms=busy_timeout_ms)
    try:
        yield connection
        if connection.in_transaction:
            connection.commit()
    except Exception:
        if connection.in_transaction:
            connection.rollback()
        raise
    finally:
        _safe_close_conn(connection, wal=wal)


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


@contextmanager
def write_transaction(connection: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Run a ``BEGIN IMMEDIATE`` write transaction on an existing connection."""
    nested = connection.in_transaction
    if not nested:
        begin_immediate(connection)
    try:
        yield connection
        if not nested and connection.in_transaction:
            connection.commit()
    except Exception:
        if not nested and connection.in_transaction:
            connection.rollback()
        raise


@contextmanager
def open_write_transaction(
    path: str | os.PathLike[str],
    *,
    wal: bool = True,
    busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
) -> Iterator[sqlite3.Connection]:
    """Open a standalone connection inside a ``BEGIN IMMEDIATE`` transaction."""
    with open_connection(path, wal=wal, busy_timeout_ms=busy_timeout_ms) as conn:
        with write_transaction(conn):
            yield conn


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


def _file_identity(path: str | os.PathLike[str]) -> tuple[str, int, int] | None:
    try:
        stat = os.stat(path)
    except OSError:
        return None
    born = getattr(stat, "st_birthtime_ns", None) or stat.st_ctime_ns
    return (_norm_db_path(path), int(stat.st_ino), int(born))


def schema_migrated(scope: str, path: str | os.PathLike[str]) -> bool:
    """这个库文件在本进程里是否已经由 ``scope`` 迁移过。"""
    identity = _file_identity(path)
    if identity is None:
        return False
    with _REGISTRY_LOCK:
        return (scope, *identity) in _MIGRATED


def mark_schema_migrated(scope: str, path: str | os.PathLike[str]) -> None:
    identity = _file_identity(path)
    if identity is not None:
        with _REGISTRY_LOCK:
            _MIGRATED.add((scope, *identity))


def clear_schema_migrated_cache(path_prefix: str | os.PathLike[str] | None = None) -> None:
    """Drop cached schema-migration entries (e.g. after restore or rollback)."""
    close_all_connections(path_prefix)
    with _REGISTRY_LOCK:
        if path_prefix is None:
            _MIGRATED.clear()
            _WAL_ENABLED.clear()
            return

        norm_prefix = _norm_db_path(path_prefix)
        to_remove = {
            entry for entry in _MIGRATED
            if _matches_prefix(entry[1], norm_prefix)
        }
        _MIGRATED.difference_update(to_remove)
        wal_remove = {
            entry for entry in _WAL_ENABLED
            if _matches_prefix(entry[0], norm_prefix)
        }
        _WAL_ENABLED.difference_update(wal_remove)


def remove_sqlite_sidecars(db_path: str | os.PathLike[str]) -> None:
    """Delete WAL/SHM/journal sidecars next to ``db_path`` before replacing it.

    Replacing a ``.db`` file while a stale ``-wal`` remains on disk can make
    SQLite replay old WAL frames onto the restored database and corrupt it.
    """
    path_str = os.fspath(db_path)
    close_all_connections(path_str)

    for suffix in ("-wal", "-shm", "-journal"):
        sidecar = f"{path_str}{suffix}"
        if os.path.exists(sidecar):
            try:
                os.remove(sidecar)
            except OSError:
                pass


def integrity_check_sqlite(
    path: str | os.PathLike[str],
    *,
    busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
) -> tuple[bool, str]:
    """Run ``PRAGMA integrity_check`` on a SQLite file and always close it."""
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(os.fspath(path), check_same_thread=False)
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
    source_path: str | os.PathLike[str],
    dest_path: str | os.PathLike[str],
    *,
    busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
) -> None:
    """Create a WAL-consistent single-file snapshot using SQLite's online backup API.

    The destination file is verified with ``PRAGMA integrity_check`` before returning.
    """
    src_str = os.fspath(source_path)
    dst_str = os.fspath(dest_path)
    os.makedirs(os.path.dirname(os.path.abspath(dst_str)), exist_ok=True)
    if os.path.exists(dst_str):
        os.remove(dst_str)
    remove_sqlite_sidecars(dst_str)

    src: sqlite3.Connection | None = None
    dst: sqlite3.Connection | None = None
    try:
        src = sqlite3.connect(src_str, check_same_thread=False)
        src.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
        dst = sqlite3.connect(dst_str, check_same_thread=False)
        dst.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
        src.backup(dst)
        dst.commit()
    finally:
        if dst is not None:
            dst.close()
        if src is not None:
            src.close()

    ok, detail = integrity_check_sqlite(dst_str, busy_timeout_ms=busy_timeout_ms)
    if not ok:
        if os.path.exists(dst_str):
            try:
                os.remove(dst_str)
            except OSError:
                pass
        raise sqlite3.DatabaseError(
            f"SQLite backup integrity check failed ({os.path.basename(src_str)}): {detail}"
        )


atexit.register(close_all_connections)
