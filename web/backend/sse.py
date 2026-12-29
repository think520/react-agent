"""Server-Sent Events helpers (AG-0.3: stream identity + replay)."""

from __future__ import annotations

import json
import os
import threading
import time
from collections import deque
from collections.abc import AsyncIterator, Iterator
from typing import Any

import anyio

MAX_STREAM_ENTRIES = 4000
MAX_STREAM_BYTES = 8 * 1024 * 1024
DELTA_FLUSH_INTERVAL_SECONDS = 1.0

# Long-lived SSE producers (a chat run blocks for seconds between events) are
# pumped on this dedicated lane instead of Starlette's shared request pool
# (anyio default: 40 threads), so active streams can never starve regular
# endpoint handlers of worker threads. Bounded so streams cannot spawn
# unbounded threads either.
STREAM_LANE_TOKENS = 16
_stream_lane_limiter = anyio.CapacityLimiter(total_tokens=STREAM_LANE_TOKENS)


class _StreamLaneDone(Exception):
    pass


def _lane_next(iterator: Iterator[Any]) -> Any:
    try:
        return next(iterator)
    except StopIteration:
        # Raw StopIteration must not cross a task boundary (asyncio may read
        # it as a clean return); same trick as starlette's own threadpool
        # iteration.
        raise _StreamLaneDone


async def iterate_on_stream_lane(generator: Iterator[Any]) -> AsyncIterator[Any]:
    """Drive a blocking SSE generator on the dedicated stream lane.

    Drop-in replacement for passing a sync iterator straight into
    StreamingResponse: consumers see the same items in the same order, but
    every blocked next() occupies the bounded SSE lane rather than the shared
    request threadpool.
    """
    iterator = iter(generator)
    try:
        async for item in _drive_lane(iterator):
            yield item
    finally:
        # A4 batch 3: close the synchronous generator explicitly. On disconnect
        # the response task is cancelled, and letting the generator be reaped by
        # the GC leaves the run parked at its last yield with nothing to drive
        # it. Closing it here runs the producer finally blocks (session persist).
        # Safe because anyio waits for the worker thread by default.
        closer = getattr(iterator, "close", None)
        if callable(closer):
            try:
                closer()
            except (RuntimeError, ValueError):
                pass


async def _drive_lane(iterator: Iterator[Any]) -> AsyncIterator[Any]:
    while True:
        try:
            item = await anyio.to_thread.run_sync(
                _lane_next, iterator, limiter=_stream_lane_limiter
            )
        except _StreamLaneDone:
            return
        yield item


def encode_sse(event: str, data: Any) -> str:
    """Encode one SSE frame.

    Data is JSON-serialized so clients receive one stable object per event.
    """
    payload = json.dumps(data, ensure_ascii=False, default=str)
    return f"event: {event}\ndata: {payload}\n\n"


def _frame_bytes(event: str, data: Any) -> int:
    try:
        return len(event.encode("utf-8", "ignore")) + len(
            json.dumps(data, ensure_ascii=False, default=str).encode("utf-8", "ignore")
        )
    except (TypeError, ValueError):
        return 0


class StreamBuffer:
    """Bounded per-stream buffer of emitted frames.

    Frames are evicted oldest-first once the entry or byte ceiling is crossed,
    so a very chatty turn cannot grow unbounded.
    """

    def __init__(self) -> None:
        self._frames: deque[dict] = deque()
        self._bytes = 0
        self._next_seq = 1

    def append(self, event: str, data: Any) -> int:
        seq = self._next_seq
        self._next_seq += 1
        frame = {"seq": seq, "event": event, "data": data}
        self._frames.append(frame)
        self._bytes += _frame_bytes(event, data)
        while self._frames and (
            len(self._frames) > MAX_STREAM_ENTRIES or self._bytes > MAX_STREAM_BYTES
        ):
            evicted = self._frames.popleft()
            self._bytes -= _frame_bytes(evicted["event"], evicted["data"])
            if self._bytes < 0:
                self._bytes = 0
        return seq

    def replay(self, after_seq: int) -> list[dict]:
        """Return frames whose seq is strictly greater than after_seq."""
        return [frame for frame in self._frames if frame["seq"] > after_seq]

    def clear(self) -> None:
        self._frames.clear()
        self._bytes = 0
        self._next_seq = 1

    def __len__(self) -> int:
        return len(self._frames)


class StreamStore:
    """Thread-safe map of stream_id -> bounded live ring + throttled EventLog (Wave C1).

    Active runs write to an in-memory bounded ring (``deque(maxlen=4000)``) and
    wake ``RunPump.tail()`` immediately via a ``threading.Condition`` (sub-ms
    delivery, zero 20Hz SQLite lock polling). Persistent ``EventLog`` writes
    are flushed immediately on lifecycle/checkpoint events and throttled to 1s
    batches for high-frequency ``message_delta`` token storms, with a final
    explicit ``flush()`` when the pump finishes.
    """

    def __init__(self, log: Any = None, *, flush_interval: float = DELTA_FLUSH_INTERVAL_SECONDS) -> None:
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._buffers: dict[str, StreamBuffer] = {}
        self._live_rings: dict[str, deque[dict[str, Any]]] = {}
        self._live_seqs: dict[str, int] = {}
        self._dirty: dict[str, list[tuple[int, str, Any, float]]] = {}
        self._last_flush: dict[str, float] = {}
        self._flush_interval = max(0.0, float(flush_interval))
        self._log = log

    def _flush_locked(self, stream_id: str) -> None:
        if self._log is None:
            return
        pending = self._dirty.pop(stream_id, None)
        if not pending:
            return
        self._last_flush[stream_id] = time.monotonic()
        if hasattr(self._log, "append_batch"):
            self._log.append_batch(stream_id, pending)
        else:
            for _seq, ev, data, _ts in pending:
                self._log.append(stream_id, ev, data)

    def flush(self, stream_id: str | None = None) -> None:
        """Flush buffered frames to persistent EventLog."""
        with self._lock:
            if stream_id is not None:
                self._flush_locked(stream_id)
                return
            for sid in list(self._dirty.keys()):
                self._flush_locked(sid)

    def notify_stream(self, stream_id: str) -> None:
        """Wake any tail() readers waiting on ``stream_id`` (e.g. pump finished)."""
        del stream_id
        with self._cond:
            self._cond.notify_all()

    def append(self, stream_id: str, event: str, data: Any) -> int:
        with self._cond:
            if self._log is None:
                buffer = self._buffers.setdefault(stream_id, StreamBuffer())
                seq = buffer.append(event, data)
                self._cond.notify_all()
                return seq

            if stream_id not in self._live_seqs:
                self._live_seqs[stream_id] = int(self._log.max_seq(stream_id))
            seq = self._live_seqs[stream_id] + 1
            self._live_seqs[stream_id] = seq

            ring = self._live_rings.get(stream_id)
            if ring is None:
                ring = deque(maxlen=MAX_STREAM_ENTRIES)
                self._live_rings[stream_id] = ring
            ring.append({"seq": seq, "event": event, "data": data})

            now_wall = time.time()
            self._dirty.setdefault(stream_id, []).append((seq, event, data, now_wall))
            now_mono = time.monotonic()
            last_delta = self._last_flush.get(f"{stream_id}:delta", 0.0)
            if event != "message_delta":
                self._flush_locked(stream_id)
            elif last_delta == 0.0 or (now_mono - last_delta) >= self._flush_interval:
                self._last_flush[f"{stream_id}:delta"] = now_mono
                self._flush_locked(stream_id)

            self._cond.notify_all()
            return seq

    def _replay_from_memory_locked(self, stream_id: str, after_seq: int) -> list[dict] | None:
        ring = self._live_rings.get(stream_id)
        if not ring:
            return None
        oldest_seq = int(ring[0]["seq"])
        # Only serve purely from memory if no requested frame was evicted from the ring.
        if after_seq + 1 >= oldest_seq:
            return [frame for frame in ring if frame["seq"] > after_seq]
        return None

    def replay(self, stream_id: str, after_seq: int = 0) -> list[dict]:
        with self._lock:
            if self._log is None:
                buffer = self._buffers.get(stream_id)
                return [] if buffer is None else buffer.replay(after_seq)
            mem = self._replay_from_memory_locked(stream_id, after_seq)
            if mem is not None:
                return mem
            self._flush_locked(stream_id)
            return self._log.read_after(stream_id, after_seq)

    def wait_for_frames(
        self,
        stream_id: str,
        after_seq: int,
        *,
        timeout: float = 0.25,
        done_event: threading.Event | None = None,
    ) -> list[dict]:
        """Return frames with seq > after_seq, waiting on Condition instead of busy polling."""
        with self._cond:
            frames = self.replay(stream_id, after_seq)
            if frames or (done_event is not None and done_event.is_set()):
                return frames
            self._cond.wait(timeout=timeout)
            return self.replay(stream_id, after_seq)

    def clear(self, stream_id: str) -> None:
        with self._cond:
            self._buffers.pop(stream_id, None)
            self._live_rings.pop(stream_id, None)
            self._live_seqs.pop(stream_id, None)
            self._dirty.pop(stream_id, None)
            self._last_flush.pop(stream_id, None)
        if self._log is not None:
            self._log.clear(stream_id)

    def prune(self, exempt=()) -> int:
        """Apply the retention policy (P1-17 replaced clear-on-finish with it).

        `exempt` carries the stream ids of runs that are still producing:
        the log is now their transport, so retention must leave them alone.
        """
        if self._log is None:
            return 0
        protected = {str(item) for item in exempt if str(item)}
        with self._lock:
            for sid in list(self._dirty.keys()):
                self._flush_locked(sid)
            for sid in list(self._live_rings.keys()):
                if sid not in protected:
                    self._live_rings.pop(sid, None)
                    self._live_seqs.pop(sid, None)
                    self._last_flush.pop(sid, None)
        return self._log.prune(exempt=exempt)

    def has(self, stream_id: str) -> bool:
        with self._lock:
            if stream_id in self._buffers or stream_id in self._live_rings:
                return True
        if self._log is not None:
            return self._log.max_seq(stream_id) > 0
        return False


class StreamEmitter:
    """Stamps seq + stream identity onto every SSE frame it emits."""

    def __init__(self, store: StreamStore, stream_id: str) -> None:
        self.store = store
        self.stream_id = stream_id

    def emit(self, event: str, data: dict[str, Any]) -> str:
        seq = self.store.append(self.stream_id, event, data)
        return encode_sse(event, {**data, "seq": seq, "stream_id": self.stream_id})

    def clear(self) -> None:
        self.store.clear(self.stream_id)


_default_store = StreamStore()
_stores: dict[str, StreamStore] = {}
_stores_lock = threading.Lock()


def get_default_stream_store() -> StreamStore:
    """Return the process-wide stream store used for reconnect replay."""
    return _default_store


def get_stream_store(workspace: str | None = None) -> StreamStore:
    """Store for one workspace; with a workspace its events are persisted.

    P1-17: the reconnect path is only real if the frames outlive the run and
    the process, so production callers pass the workspace.
    """
    if not workspace:
        return _default_store
    key = os.path.normcase(os.path.abspath(workspace))
    with _stores_lock:
        store = _stores.get(key)
        if store is None:
            from core.event_log import EventLog

            store = StreamStore(log=EventLog(workspace))
            _stores[key] = store
        return store
