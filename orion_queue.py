"""One cooperative execution slot for short, synchronous Python jobs."""
from __future__ import annotations

import ctypes
import inspect
import os
import re
import secrets
import sqlite3
import sys
import time
from collections.abc import Callable, Mapping
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_RESERVE_BYTES = 0
SQLITE_INTEGER_MAX = 2**63 - 1
SQLITE_INTEGER_MIN = -(2**63)
MAX_MEMORY_ATTEMPTS = 5
MEMORY_RETRY_BASE_SECONDS = 0.1
MEMORY_RETRY_MAX_SECONDS = 2.0
PRIORITY_AGING_SECONDS = 60


@dataclass(frozen=True)
class MemorySnapshot:
    total_bytes: int
    available_bytes: int
    committed_bytes: int | None = None
    free_bytes: int | None = None
    used_bytes: int | None = None


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def _backend() -> str:
    """Single platform-dispatch point: 'windows', 'linux' or 'posix'.

    Tests mock this function to exercise a specific backend on any host;
    mocking sys.platform alone cannot override the os.name check.
    """
    if os.name == "nt":
        return "windows"
    if sys.platform == "linux":
        return "linux"
    return "posix"


def memory_snapshot() -> MemorySnapshot:
    """Read physical/commit memory at call time; never controls another process.

    Linux prefers MemAvailable. If the kernel does not expose it, free pages are
    used as a conservative fallback; that value excludes reclaimable cache.
    """
    backend = _backend()
    if backend == "windows":
        state = _MEMORYSTATUSEX()
        state.dwLength = ctypes.sizeof(state)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(state)):
            raise OSError("GlobalMemoryStatusEx failed")
        total = state.ullTotalPhys
        available = state.ullAvailPhys
        if total <= 0 or available > total:
            raise OSError("GlobalMemoryStatusEx returned inconsistent physical memory")
        if state.ullTotalPageFile < state.ullAvailPageFile:
            raise OSError("GlobalMemoryStatusEx returned inconsistent commit memory")
        committed = state.ullTotalPageFile - state.ullAvailPageFile
        return MemorySnapshot(total, available, committed, None, total - available)

    if backend == "linux":
        try:
            lines = Path("/proc/meminfo").read_text(encoding="ascii").splitlines()
        except OSError:
            lines = []
        if lines:
            values = {}
            for line in lines:
                if line.startswith(("MemTotal:", "MemFree:", "MemAvailable:")):
                    match = re.fullmatch(
                        r"([A-Za-z_()]+):\s+([0-9]+)\s+kB", line)
                    if match is None:
                        raise OSError("/proc/meminfo contains malformed memory telemetry")
                    values[match.group(1)] = int(match.group(2)) * 1024
            total = values.get("MemTotal")
            if total is None or total <= 0:
                raise OSError("/proc/meminfo has no valid MemTotal")
            free = values.get("MemFree")
            available = values.get("MemAvailable")
            if available is None:
                available = _free_pages_bytes()
                if free is None:
                    free = available
            if available > total or (free is not None and free > total):
                raise OSError("/proc/meminfo returned inconsistent physical memory")
            return MemorySnapshot(total, available, None, free, total - available)

    total, available = _sysconf_memory()
    return MemorySnapshot(total, available, None, available, total - available)


def _sysconf(name: str) -> int:
    """Single mockable point for POSIX sysconf; absent on Windows."""
    fn = getattr(os, "sysconf", None)
    if fn is None:
        raise OSError("os.sysconf is not available on this platform")
    return fn(name)


def _free_pages_bytes() -> int:
    page = _sysconf("SC_PAGE_SIZE")
    free_pages = _sysconf("SC_AVPHYS_PAGES")
    if type(page) is not int or page <= 0 or type(free_pages) is not int or free_pages < 0:
        raise OSError("system returned invalid free-page telemetry")
    return page * free_pages


def _sysconf_memory() -> tuple[int, int]:
    page = _sysconf("SC_PAGE_SIZE")
    total = _sysconf("SC_PHYS_PAGES") * page
    available = _sysconf("SC_AVPHYS_PAGES") * page
    if page <= 0 or total <= 0 or available < 0 or available > total:
        raise OSError("system returned inconsistent physical memory")
    return total, available


def _bytes(n: int) -> int:
    if type(n) is not int or n < 0 or n > SQLITE_INTEGER_MAX:
        raise ValueError("expected nonnegative signed 64-bit integer bytes")
    return n


def can_admit(snapshot: MemorySnapshot, reserve_bytes: int = DEFAULT_RESERVE_BYTES,
              estimated_bytes: int = 0) -> bool:
    if not isinstance(snapshot, MemorySnapshot):
        raise TypeError("expected a MemorySnapshot")
    total = _bytes(snapshot.total_bytes)
    available = _bytes(snapshot.available_bytes)
    if total == 0:
        raise ValueError("total must be positive")
    if available > total:
        raise ValueError("available exceeds total")
    if snapshot.free_bytes is not None:
        if _bytes(snapshot.free_bytes) > total:
            raise ValueError("free exceeds total")
    if snapshot.used_bytes is not None and _bytes(snapshot.used_bytes) != total - available:
        raise ValueError("used must equal total minus available")
    if snapshot.committed_bytes is not None:
        _bytes(snapshot.committed_bytes)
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
class _Terminal:
    task_id: str
    state: str


@dataclass(frozen=True)
class Outcome:
    task_id: str
    state: str
    value: Any = field(default=None, repr=False)


class ExecutionUncertain(RuntimeError):
    """Signal that a callback cannot confirm its work has stopped."""


@dataclass(frozen=True)
class RecoveryIdentity:
    """Local identity of the reservation observed before stop verification."""

    task_id: str
    generation: int
    claim_token: str = field(repr=False)


class ResourceQueue:
    """Durable metadata. Callbacks stay with each cooperating caller."""

    def __init__(self, path: str | Path):
        if str(path) in ("", ":memory:"):
            raise ValueError("use a persistent local file")
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect(create=True) as db:
            db.execute("BEGIN IMMEDIATE")
            objects = {(row[0], row[1]) for row in db.execute(
                "SELECT type, name FROM sqlite_master WHERE name NOT GLOB 'sqlite_*'")}
            tables = {name for kind, name in objects if kind == "table"}
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if db.execute("PRAGMA application_id").fetchone()[0]:
                raise ValueError("use a dedicated queue file")
            if objects or version:
                if tables != {"tasks", "events", "queue_slot"} or version != 1:
                    raise ValueError("use a new, dedicated queue file")
                self._validate_schema(db)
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

    @staticmethod
    def _validate_schema(db):
        if db.execute("SELECT 1 FROM sqlite_master WHERE type IN ('trigger', 'view')").fetchone():
            raise ValueError("queue database must not contain triggers or views")
        expected = {
            "tasks": [
                ("sequence", "INTEGER", 0, 1), ("task_id", "TEXT", 1, 0),
                ("priority", "INTEGER", 1, 0), ("estimated_bytes", "INTEGER", 1, 0),
                ("state", "TEXT", 1, 0), ("submitted_at", "REAL", 1, 0),
                ("started_at", "REAL", 0, 0), ("finished_at", "REAL", 0, 0),
            ],
            "events": [
                ("sequence", "INTEGER", 0, 1), ("ts", "REAL", 1, 0),
                ("task_id", "TEXT", 1, 0), ("event", "TEXT", 1, 0),
            ],
            "queue_slot": [
                ("singleton", "INTEGER", 0, 1), ("task_id", "TEXT", 0, 0),
                ("owner", "TEXT", 0, 0), ("generation", "INTEGER", 1, 0),
            ],
        }
        for table, columns in expected.items():
            actual = [
                (row["name"], row["type"].upper(), row["notnull"], row["pk"])
                for row in db.execute(f"PRAGMA table_xinfo({table})")
            ]
            if actual != columns:
                raise ValueError(f"incompatible {table} table schema")
        unique_task_id = False
        for index in db.execute("PRAGMA index_list(tasks)"):
            if not index["unique"] or index["partial"]:
                continue
            quoted = '"' + index["name"].replace('"', '""') + '"'
            names = [row["name"] for row in db.execute(f"PRAGMA index_info({quoted})")]
            unique_task_id |= names == ["task_id"]
        if not unique_task_id:
            raise ValueError("tasks.task_id must be unique")
        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("queue database integrity check failed")

    @contextmanager
    def _connect(self, *, create: bool = False):
        mode = "rwc" if create else "rw"
        db = sqlite3.connect(
            f"{self.path.as_uri()}?mode={mode}", uri=True, timeout=5.0, isolation_level=None
        )
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA synchronous=FULL")
            yield db
        finally:
            db.close()

    @staticmethod
    def _slot(db):
        slots = db.execute("SELECT * FROM queue_slot LIMIT 2").fetchall()
        running = db.execute("SELECT task_id FROM tasks WHERE state='running' LIMIT 2").fetchall()
        if len(slots) != 1 or slots[0]["singleton"] != 1:
            raise RuntimeError("invalid execution slot metadata")
        slot = slots[0]
        if (type(slot["generation"]) is not int
                or not 0 <= slot["generation"] <= SQLITE_INTEGER_MAX):
            raise RuntimeError("invalid execution slot metadata")
        if (slot["task_id"] is None) != (slot["owner"] is None):
            raise RuntimeError("inconsistent execution slot custody")
        if slot["task_id"] is not None and (
                not isinstance(slot["task_id"], str) or not isinstance(slot["owner"], str)
                or not slot["owner"] or slot["generation"] == 0):
            raise RuntimeError("invalid execution slot custody")
        if [r[0] for r in running] != (
                [] if slot["task_id"] is None else [slot["task_id"]]):
            raise RuntimeError("inconsistent execution slot")
        return slot

    def enqueue(self, task_id: str, priority: int = 50, estimated_bytes: int = 0) -> bool:
        """Return False for an identical submission. IDs cannot be recycled."""
        _check_id(task_id)
        _bytes(estimated_bytes)
        if type(priority) is not int or not SQLITE_INTEGER_MIN <= priority <= SQLITE_INTEGER_MAX:
            raise ValueError("priority must be a signed 64-bit integer")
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
                                 "WHERE task_id=? AND state IN ('queued', 'blocked_memory')",
                                 (now, task_id)).rowcount
            if changed:
                db.execute("INSERT INTO events(ts, task_id, event) VALUES (?, ?, 'cancelled')",
                           (now, task_id))
            db.commit()
            return bool(changed)

    def active(self) -> tuple[str, int] | None:
        """Return the legacy ID and generation within the current database history."""
        identity = self.active_identity()
        return (identity.task_id, identity.generation) if identity else None

    def active_identity(self) -> RecoveryIdentity | None:
        """Observe the exact current claim for a subsequent stop verification."""
        with self._connect() as db:
            db.execute("BEGIN")
            slot = self._slot(db)
            if slot["task_id"] is not None:
                return RecoveryIdentity(slot["task_id"], slot["generation"], slot["owner"])
            return None

    def _claim_next(self, available: set[str]) -> _Claim | _Terminal | None:
        if not available:
            return None
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            slot = self._slot(db)
            if slot["task_id"] is not None:
                db.commit()
                return None
            now = time.time()
            rows = db.execute("""SELECT task_id, estimated_bytes, state, priority,
                    sequence, submitted_at, finished_at FROM tasks
                WHERE state IN ('queued', 'blocked_memory') ORDER BY sequence""").fetchall()
            candidates = []
            for row in rows:
                if row["task_id"] not in available:
                    continue
                if row["state"] == "blocked_memory":
                    attempts = db.execute(
                        "SELECT COUNT(*) FROM events WHERE task_id=? AND event='blocked_memory'",
                        (row["task_id"],),
                    ).fetchone()[0]
                    if attempts >= MAX_MEMORY_ATTEMPTS:
                        db.execute("UPDATE tasks SET state='failed', finished_at=? "
                                   "WHERE task_id=? AND state='blocked_memory'",
                                   (now, row["task_id"]))
                        db.execute("INSERT INTO events(ts, task_id, event) "
                                   "VALUES (?, ?, 'failed')", (now, row["task_id"]))
                        db.commit()
                        return _Terminal(row["task_id"], "failed")
                    delay = min(MEMORY_RETRY_BASE_SECONDS * 2 ** (attempts - 1),
                                MEMORY_RETRY_MAX_SECONDS)
                    # Clock rollback: a finished_at implausibly far in the
                    # future must not strand the task; treat retry as due.
                    if row["finished_at"] is None or (
                            row["finished_at"] <= now + delay
                            and now < row["finished_at"] + delay):
                        continue
                age = max(0, int((now - row["submitted_at"]) // PRIORITY_AGING_SECONDS))
                candidates.append((row["priority"] - age, row["sequence"], row))
            if not candidates:
                db.commit()
                return None
            row = min(candidates, key=lambda candidate: candidate[:2])[2]
            task_id = row["task_id"]
            generation = slot["generation"] + 1
            if generation > SQLITE_INTEGER_MAX:
                raise OverflowError("queue generation exhausted SQLite integer range")
            claim = _Claim(task_id, generation, row["estimated_bytes"],
                           secrets.token_hex(32))
            changed = db.execute("UPDATE tasks SET state='running', started_at=?, finished_at=NULL "
                                 "WHERE task_id=? AND state=?",
                                 (now, task_id, row["state"])).rowcount
            if changed != 1:
                raise RuntimeError("selected task is no longer eligible")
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
            changed = db.execute("UPDATE tasks SET state=?, finished_at=? "
                                 "WHERE task_id=? AND state='running'",
                                 (state, now, claim.task_id)).rowcount
            if changed != 1:
                raise RuntimeError("claimed task is no longer running")
            db.execute("INSERT INTO events(ts, task_id, event) VALUES (?, ?, ?)",
                       (now, claim.task_id, state))
            db.commit()

    def _record_uncertain(self, claim: _Claim) -> None:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            slot = self._slot(db)
            if (slot["task_id"], slot["owner"], slot["generation"]) != (
                claim.task_id, claim.owner, claim.generation
            ):
                raise RuntimeError("stale or foreign claim")
            db.execute("INSERT INTO events(ts, task_id, event) VALUES (?, ?, 'execution_uncertain')",
                       (time.time(), claim.task_id))
            db.commit()

    def reconcile(self, task_id: str, generation: int, *, verified_stopped: bool,
                  identity: RecoveryIdentity | None = None) -> None:
        """Manual recovery only. Externally verify all work has ended first."""
        if verified_stopped is not True:
            raise ValueError("independent stop verification required")
        _check_id(task_id)
        if type(generation) is not int or not 1 <= generation <= SQLITE_INTEGER_MAX:
            raise ValueError("generation must be a positive signed 64-bit integer")
        with self._connect() as db:
            db.execute("BEGIN")
            slot = self._slot(db)
            if (task_id, generation) != (slot["task_id"], slot["generation"]):
                raise RuntimeError("active claim changed")
            if identity is not None and (
                type(identity) is not RecoveryIdentity
                or identity != RecoveryIdentity(task_id, generation, slot["owner"])
            ):
                raise RuntimeError("active claim identity changed")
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
        if isinstance(claim, _Terminal):
            return Outcome(claim.task_id, claim.state)
        if claim is None:
            return None
        try:
            admitted = can_admit(snapshot(), reserve_bytes, claim.estimated_bytes)
        except Exception:
            self._finish(claim, "failed")
            raise
        try:
            value = attached[claim.task_id]() if admitted else None
        except ExecutionUncertain:
            self._record_uncertain(claim)
            raise
        except Exception:
            self._finish(claim, "failed")
            raise
        except BaseException:
            # Cooperative interruption does not establish that the workload stopped.
            self._record_uncertain(claim)
            raise
        if (inspect.isawaitable(value) or inspect.isasyncgen(value)
                or inspect.isgenerator(value) or isinstance(value, Future)):
            self._record_uncertain(claim)
            if inspect.iscoroutine(value):
                value.close()
            raise TypeError("deferred result: slot held for manual reconciliation")
        state = "completed" if admitted else "blocked_memory"
        self._finish(claim, state)
        return Outcome(claim.task_id, state, value)
