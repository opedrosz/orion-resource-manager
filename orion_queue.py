"""One cooperative execution slot for short, synchronous Python jobs."""
from __future__ import annotations

import ctypes
import inspect
import os
import re
import secrets
import sqlite3
import time
from collections.abc import Callable, Mapping
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

GIB = 1024 ** 3
DEFAULT_RESERVE_BYTES = 2 * GIB


@dataclass(frozen=True)
class MemorySnapshot:
    total_bytes: int
    available_bytes: int
    committed_bytes: int | None = None


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def memory_snapshot() -> MemorySnapshot:
    """Read physical/commit memory; never starts or stops another process."""
    if os.name == "nt":
        state = _MEMORYSTATUSEX()
        state.dwLength = ctypes.sizeof(state)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(state)):
            raise OSError("GlobalMemoryStatusEx failed")
        committed = state.ullTotalPageFile - state.ullAvailPageFile
        return MemorySnapshot(state.ullTotalPhys, state.ullAvailPhys, committed)
    page = os.sysconf("SC_PAGE_SIZE")
    total = os.sysconf("SC_PHYS_PAGES") * page
    available = os.sysconf("SC_AVPHYS_PAGES") * page
    return MemorySnapshot(total, available, None)


def _bytes(n: int) -> int:
    if type(n) is not int or n < 0:
        raise ValueError("expected nonnegative integer bytes")
    return n


def can_admit(snapshot: MemorySnapshot, reserve_bytes: int = DEFAULT_RESERVE_BYTES,
              estimated_bytes: int = 0) -> bool:
    available = _bytes(snapshot.available_bytes)
    if available > _bytes(snapshot.total_bytes):
        raise ValueError("available exceeds total")
    return available >= _bytes(reserve_bytes) + _bytes(estimated_bytes)


def _check_id(value: str) -> None:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value):
        raise ValueError("use a short opaque task id")


@dataclass(frozen=True)
class _Claim:
    task_id: str
    generation: int
    estimated_bytes: int
    owner: str = field(repr=False)


@dataclass(frozen=True)
class Outcome:
    task_id: str
    state: str
    value: Any = field(default=None, repr=False)


class ResourceQueue:
    """Durable metadata. Callbacks stay with each cooperating caller."""

    def __init__(self, path: str | Path):
        if str(path) in ("", ":memory:"):
            raise ValueError("use a persistent local file")
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if tables or version:
                if tables != {"tasks", "events", "queue_slot"} or version != 1:
                    raise ValueError("use a new, dedicated queue file")
                self._slot(db)
            else:
                db.execute("""CREATE TABLE tasks (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL UNIQUE,
                    priority INTEGER NOT NULL,
                    estimated_bytes INTEGER NOT NULL,
                    state TEXT NOT NULL,
                    submitted_at REAL NOT NULL,
                    started_at REAL,
                    finished_at REAL
                )""")
                db.execute("""CREATE TABLE queue_slot (
                    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                    task_id TEXT, owner TEXT, generation INTEGER NOT NULL,
                    CHECK ((task_id IS NULL) = (owner IS NULL))
                )""")
                db.execute("INSERT INTO queue_slot VALUES (1, NULL, NULL, 0)")
                db.execute("""CREATE TABLE events (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL, task_id TEXT NOT NULL, event TEXT NOT NULL
                )""")
                db.execute("PRAGMA user_version=1")
            db.commit()

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.path, timeout=5.0, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=5000")
        try:
            yield db
        finally:
            db.close()

    @staticmethod
    def _slot(db):
        slot = db.execute("SELECT * FROM queue_slot WHERE singleton=1").fetchone()
        running = db.execute("SELECT task_id FROM tasks WHERE state='running'").fetchall()
        if slot is None or [r[0] for r in running] != (
                [] if slot["task_id"] is None else [slot["task_id"]]):
            raise RuntimeError("inconsistent execution slot")
        return slot

    def enqueue(self, task_id: str, priority: int = 50, estimated_bytes: int = 0) -> bool:
        """Return False for an identical submission. IDs cannot be recycled."""
        _check_id(task_id)
        _bytes(estimated_bytes)
        if type(priority) is not int:
            raise ValueError("priority must be an integer")
        now = time.time()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT priority, estimated_bytes FROM tasks WHERE task_id=?",
                             (task_id,)).fetchone()
            if row is not None:
                if tuple(row) != (priority, estimated_bytes):
                    raise ValueError("task id already has different metadata")
                return False
            db.execute("""INSERT INTO tasks
                (task_id, priority, estimated_bytes, state, submitted_at)
                VALUES (?, ?, ?, 'queued', ?)""", (task_id, priority, estimated_bytes, now))
            db.execute("INSERT INTO events(ts, task_id, event) VALUES (?, ?, 'queued')",
                       (now, task_id))
            db.commit()
            return True

    def get(self, task_id: str) -> dict | None:
        _check_id(task_id)
        with self._connect() as db:
            row = db.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
            return dict(row) if row else None

    def history(self, task_id: str) -> list[str]:
        _check_id(task_id)
        with self._connect() as db:
            return [row[0] for row in db.execute(
                "SELECT event FROM events WHERE task_id=? ORDER BY sequence", (task_id,))]

    def cancel(self, task_id: str) -> bool:
        _check_id(task_id)
        now = time.time()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            changed = db.execute("UPDATE tasks SET state='cancelled', finished_at=? "
                                 "WHERE task_id=? AND state='queued'", (now, task_id)).rowcount
            if changed:
                db.execute("INSERT INTO events(ts, task_id, event) VALUES (?, ?, 'cancelled')",
                           (now, task_id))
            db.commit()
            return bool(changed)

    def active(self) -> tuple[str, int] | None:
        """Only expose the current id and generation for operator reconciliation."""
        with self._connect() as db:
            db.execute("BEGIN")
            slot = self._slot(db)
            if slot["task_id"] is not None:
                return slot["task_id"], slot["generation"]
            return None

    def _claim_next(self, available: set[str]) -> _Claim | None:
        if not available:
            return None
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            slot = self._slot(db)
            if slot["task_id"] is not None:
                return None
            rows = db.execute("""SELECT task_id, estimated_bytes FROM tasks
                WHERE state='queued' ORDER BY priority ASC, sequence ASC""")
            row = next((r for r in rows if r["task_id"] in available), None)
            if row is None:
                return None
            task_id = row["task_id"]
            claim = _Claim(task_id, slot["generation"] + 1, row["estimated_bytes"],
                           secrets.token_hex(32))
            now = time.time()
            db.execute("UPDATE tasks SET state='running', started_at=? "
                       "WHERE task_id=? AND state='queued'", (now, task_id))
            db.execute("UPDATE queue_slot SET task_id=?, owner=?, generation=? WHERE singleton=1",
                       (task_id, claim.owner, claim.generation))
            db.execute("INSERT INTO events(ts, task_id, event) VALUES (?, ?, 'started')",
                       (now, task_id))
            db.commit()
            return claim

    def _finish(self, claim: _Claim, state: str) -> None:
        if state not in {"completed", "blocked_memory", "failed", "orphaned"}:
            raise ValueError("invalid final state")
        now = time.time()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._slot(db)
            changed = db.execute("""UPDATE queue_slot SET task_id=NULL, owner=NULL
                WHERE singleton=1 AND task_id=? AND owner=? AND generation=?""",
                (claim.task_id, claim.owner, claim.generation)).rowcount
            if changed != 1:
                raise RuntimeError("stale or foreign claim")
            db.execute("UPDATE tasks SET state=?, finished_at=? "
                       "WHERE task_id=? AND state='running'", (state, now, claim.task_id))
            db.execute("INSERT INTO events(ts, task_id, event) VALUES (?, ?, ?)",
                       (now, claim.task_id, state))
            db.commit()

    def reconcile(self, task_id: str, generation: int, *, verified_stopped: bool) -> None:
        """Manual recovery only. Externally verify all work has ended first."""
        if verified_stopped is not True:
            raise ValueError("independent stop verification required")
        _check_id(task_id)
        with self._connect() as db:
            db.execute("BEGIN")
            slot = self._slot(db)
            if type(generation) is not int or (task_id, generation) != (
                    slot["task_id"], slot["generation"]):
                raise RuntimeError("active claim changed")
            claim = _Claim(task_id, generation, 0, slot["owner"])
        self._finish(claim, "orphaned")

    def run_next(self, actions: Mapping[str, Callable[[], Any]], *,
                 reserve_bytes: int = DEFAULT_RESERVE_BYTES,
                 snapshot: Callable[[], MemorySnapshot] = memory_snapshot) -> Outcome | None:
        """Execute one attached synchronous callback, or return None if unavailable."""
        _bytes(reserve_bytes)
        attached = dict(actions)
        for key, fn in attached.items():
            _check_id(key)
            if (not callable(fn) or inspect.iscoroutinefunction(fn)
                    or inspect.isgeneratorfunction(fn) or inspect.isasyncgenfunction(fn)):
                raise TypeError("expected synchronous callbacks")
        claim = self._claim_next(set(attached))
        if claim is None:
            return None
        try:
            admitted = can_admit(snapshot(), reserve_bytes, claim.estimated_bytes)
            value = attached[claim.task_id]() if admitted else None
        except Exception:
            self._finish(claim, "failed")
            raise
        if (inspect.isawaitable(value) or inspect.isasyncgen(value)
                or inspect.isgenerator(value) or isinstance(value, Future)):
            if inspect.iscoroutine(value):
                value.close()
            raise TypeError("deferred result: slot held for manual reconciliation")
        state = "completed" if admitted else "blocked_memory"
        self._finish(claim, state)
        return Outcome(claim.task_id, state, value)
