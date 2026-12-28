import ast
import multiprocessing as mp
import os
import sqlite3
import threading
import unittest
from concurrent.futures import Future
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from orion_queue import (
    SQLITE_INTEGER_MAX,
    MemorySnapshot,
    ResourceQueue,
    can_admit,
    memory_snapshot,
)


def enough():
    return MemorySnapshot(32, 16)


def compete(path, ready, release):
    def wait():
        ready.set()
        if not release.wait(15):
            raise TimeoutError("parent did not acknowledge")
    ResourceQueue(path).run_next({"a": wait}, reserve_bytes=0, snapshot=enough)


def exit_early(path):
    ResourceQueue(path).run_next({"a": lambda: os._exit(17)}, reserve_bytes=0, snapshot=enough)


class QueueTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "queue.sqlite3"
        self.q = ResourceQueue(self.path)

    def run_one(self, actions, snapshot=enough):
        return self.q.run_next(actions, reserve_bytes=4, snapshot=snapshot)

    def test_threshold_inclusive(self):
        self.assertTrue(can_admit(enough(), 4, 12))
        self.assertFalse(can_admit(enough(), 4, 13))

    def test_default_admission_has_no_hidden_reserve(self):
        self.q.enqueue("a")
        result = self.q.run_next(
            {"a": lambda: "ran"},
            snapshot=lambda: MemorySnapshot(32, 0),
        )
        self.assertEqual((result.state, result.value), ("completed", "ran"))

    def test_native_snapshot(self):
        snap = memory_snapshot()
        self.assertGreater(snap.total_bytes, 0)
        self.assertTrue(can_admit(snap, 0))

    def test_windows_memory_snapshot_uses_physical_and_commit_telemetry(self):
        def populate(pointer):
            state = pointer._obj
            state.ullTotalPhys = 1000
            state.ullAvailPhys = 600
            state.ullTotalPageFile = 2000
            state.ullAvailPageFile = 750
            return 1

        windll = SimpleNamespace(
            kernel32=SimpleNamespace(GlobalMemoryStatusEx=populate))
        with patch("orion_queue._backend", return_value="windows"), \
                patch("orion_queue.ctypes.windll", windll, create=True):
            snapshot = memory_snapshot()
        self.assertEqual(snapshot, MemorySnapshot(1000, 600, 1250, None, 400))

    def test_windows_memory_snapshot_rejects_failed_or_inconsistent_telemetry(self):
        def telemetry(**values):
            def populate(pointer):
                fields = {
                    "ullTotalPhys": 100,
                    "ullAvailPhys": 50,
                    "ullTotalPageFile": 200,
                    "ullAvailPageFile": 75,
                    **values,
                }
                for name, value in fields.items():
                    setattr(pointer._obj, name, value)
                return 1
            return populate

        cases = (
            (lambda _pointer: 0, "GlobalMemoryStatusEx failed"),
            (telemetry(ullTotalPhys=0, ullAvailPhys=0), "invalid total"),
            (telemetry(ullTotalPhys=100, ullAvailPhys=101), "available exceeds total"),
            (telemetry(ullTotalPageFile=1, ullAvailPageFile=2), "invalid commit"),
        )
        for populate, label in cases:
            with self.subTest(label=label):
                windll = SimpleNamespace(
                    kernel32=SimpleNamespace(GlobalMemoryStatusEx=populate))
                with patch("orion_queue._backend", return_value="windows"), \
                        patch("orion_queue.ctypes.windll", windll, create=True):
                    with self.assertRaises(OSError):
                        memory_snapshot()

    def test_invalid_estimates(self):
        for n in [-1, 1.5, True, "9"]:
            with self.assertRaises(ValueError):
                self.q.enqueue("a", estimated_bytes=n)
            with self.assertRaises(ValueError):
                can_admit(enough(), n)
        with self.assertRaises(ValueError):
            can_admit(MemorySnapshot(3, 4), 0)
        with self.assertRaises(ValueError):
            self.q.enqueue("too_large", estimated_bytes=SQLITE_INTEGER_MAX + 1)
        with self.assertRaises(ValueError):
            self.q.enqueue("priority_overflow", priority=SQLITE_INTEGER_MAX + 1)

    def test_linux_memavailable_is_not_memfree(self):
        contents = "MemTotal: 1000 kB\nMemFree: 100 kB\nMemAvailable: 600 kB\n"
        with patch("orion_queue._backend", return_value="linux"), \
                patch("orion_queue.Path.read_text", return_value=contents):
            snapshot = memory_snapshot()
        self.assertEqual(snapshot.total_bytes, 1000 * 1024)
        self.assertEqual(snapshot.free_bytes, 100 * 1024)
        self.assertEqual(snapshot.available_bytes, 600 * 1024)
        self.assertEqual(snapshot.used_bytes, 400 * 1024)
        self.assertTrue(can_admit(snapshot, reserve_bytes=500 * 1024))

    def test_linux_memavailable_fallback_is_free_pages(self):
        contents = "MemTotal: 1000 kB\nMemFree: 200 kB\n"
        values = {"SC_PAGE_SIZE": 1024, "SC_AVPHYS_PAGES": 300}
        with patch("orion_queue._backend", return_value="linux"), \
                patch("orion_queue.Path.read_text", return_value=contents), \
                patch("orion_queue._sysconf", side_effect=lambda key: values[key]):
            snapshot = memory_snapshot()
        self.assertEqual(snapshot.free_bytes, 200 * 1024)
        self.assertEqual(snapshot.available_bytes, 300 * 1024)

    def test_linux_missing_memfree_does_not_invent_a_value(self):
        contents = "MemTotal: 1000 kB\nMemAvailable: 600 kB\n"
        with patch("orion_queue._backend", return_value="linux"), \
                patch("orion_queue.Path.read_text", return_value=contents):
            snapshot = memory_snapshot()
        self.assertIsNone(snapshot.free_bytes)
        self.assertEqual(snapshot.available_bytes, 600 * 1024)

    def test_linux_malformed_memory_fails_closed(self):
        contents = "MemTotal: 1000 kB\nMemFree: 100 kB\nMemAvailable: -1 kB\n"
        with patch("orion_queue._backend", return_value="linux"), \
                patch("orion_queue.Path.read_text", return_value=contents):
            with self.assertRaises(OSError):
                memory_snapshot()

    def test_opaque_ids(self):
        for key in ["", "private text", "a/b", "x" * 65, 42]:
            with self.assertRaises(ValueError):
                self.q.enqueue(key)

    def test_duplicate_metadata(self):
        self.assertTrue(self.q.enqueue("a"))
        self.assertFalse(self.q.enqueue("a"))
        with self.assertRaises(ValueError):
            self.q.enqueue("a", 4)
        self.assertEqual(self.q.history("a"), ["queued"])

    def test_priority_then_fifo(self):
        for key, n in [("a", 5), ("b", 1), ("c", 1)]:
            self.q.enqueue(key, n)
        callbacks = dict.fromkeys("cba", int)
        self.assertEqual([self.run_one(callbacks).task_id for _ in range(3)], list("bca"))
        self.assertIsNone(self.run_one(callbacks))

    def test_unattached(self):
        self.q.enqueue("waiting", 0)
        self.q.enqueue("b")
        self.assertEqual(self.run_one({"b": int}).task_id, "b")
        self.assertIsNone(self.run_one({}))

    def test_resume_after_reopen(self):
        self.q.enqueue("a")
        self.q = ResourceQueue(self.path)
        self.assertEqual(self.run_one({"a": lambda: 7}).value, 7)
        self.assertFalse(self.q.enqueue("a"))
        self.assertIsNone(self.run_one({"a": self.fail}))
        self.assertEqual(self.q.history("a"), ["queued", "started", "completed"])

    def test_blocked_task_retries_after_cooldown_and_recovers(self):
        clock = [100.0]
        with patch("orion_queue.time.time", side_effect=lambda: clock[0]):
            self.q.enqueue("a")
            blocked = self.run_one({"a": lambda: self.fail},
                                   lambda: MemorySnapshot(32, 2))
            self.assertEqual(blocked.state, "blocked_memory")
            self.assertEqual(self.q.get("a")["state"], "blocked_memory")
            clock[0] += 1
            completed = self.run_one({"a": lambda: "ok"})
        self.assertEqual(completed.state, "completed")
        self.assertEqual(completed.value, "ok")
        self.assertEqual(self.q.history("a"),
                         ["queued", "started", "blocked_memory", "started", "completed"])

    def test_memory_retry_count_is_bounded(self):
        clock = [100.0]
        with patch("orion_queue.time.time", side_effect=lambda: clock[0]):
            self.q.enqueue("a")
            for attempt in range(5):
                result = self.run_one({"a": lambda: self.fail},
                                      lambda: MemorySnapshot(32, 2))
                self.assertEqual(result.state, "blocked_memory")
                clock[0] += 3
            terminal = self.run_one({"a": lambda: self.fail})
        self.assertEqual(terminal.state, "failed")
        self.assertEqual(self.q.get("a")["state"], "failed")
        self.assertEqual(self.q.history("a").count("blocked_memory"), 5)

    def test_priority_aging_prevents_permanent_starvation(self):
        clock = [0.0]
        with patch("orion_queue.time.time", side_effect=lambda: clock[0]):
            self.q.enqueue("waiting", priority=10)
            clock[0] = 600
            self.q.enqueue("new", priority=0)
            result = self.run_one({"waiting": lambda: "aged", "new": lambda: "new"})
        self.assertEqual(result.task_id, "waiting")

    def test_cancel_queued_only(self):
        self.q.enqueue("a")
        self.assertTrue(self.q.cancel("a"))
        self.assertFalse(self.q.cancel("a"))
        self.assertIsNone(self.run_one({"a": self.fail}))
        self.assertEqual(self.q.get("a")["state"], "cancelled")

    def test_cancel_temporarily_blocked_task(self):
        self.q.enqueue("a")
        self.assertEqual(self.run_one({"a": self.fail},
                                      lambda: MemorySnapshot(32, 2)).state,
                         "blocked_memory")
        self.assertTrue(self.q.cancel("a"))
        self.assertEqual(self.q.get("a")["state"], "cancelled")
        self.assertEqual(self.q.history("a")[-1], "cancelled")

    def test_running_cannot_cancel(self):
        self.q.enqueue("a")
        self.assertFalse(self.run_one({"a": lambda: self.q.cancel("a")}).value)

    def test_admission_precedes_callback(self):
        self.q.enqueue("a", estimated_bytes=13)
        self.assertEqual(self.run_one({"a": self.fail}).state, "blocked_memory")
        self.assertIsNone(self.q.active())

    def test_snapshot_error(self):
        self.q.enqueue("a")
        with self.assertRaises(ZeroDivisionError):
            self.run_one({"a": self.fail}, lambda: 1 / 0)
        self.assertEqual(self.q.get("a")["state"], "failed")
        self.assertIsNone(self.q.active())

    def test_no_payload_or_error_persisted(self):
        self.q.enqueue("a")
        self.q.enqueue("b")
        sentinel = "private-example-do-not-store"
        self.run_one({"a": lambda: sentinel})
        def fail():
            raise LookupError(sentinel)
        with self.assertRaises(LookupError):
            self.run_one({"b": fail})
        self.assertNotIn(sentinel.encode(), self.path.read_bytes())
        self.assertEqual(self.q.history("b")[-1], "failed")
        self.assertIsNone(self.q.active())

    def test_wrong_owner(self):
        self.q.enqueue("a")
        claim = self.q._claim_next({"a"})
        with self.assertRaises(RuntimeError):
            self.q._finish(replace(claim, owner="wrong"), "completed")
        self.assertEqual(self.q.active(), ("a", 1))

    def test_wrong_generation(self):
        self.q.enqueue("a")
        claim = self.q._claim_next({"a"})
        with self.assertRaises(RuntimeError):
            self.q._finish(replace(claim, generation=0), "completed")
        self.assertEqual(self.q.active(), ("a", 1))

    def test_stale_completion_after_reconciliation(self):
        self.q.enqueue("a")
        self.q.enqueue("b")
        stale = self.q._claim_next({"a"})
        identity = self.q.active_identity()
        self.assertIsNotNone(identity)
        self.q.reconcile("a", 1, verified_stopped=True, identity=identity)
        current = self.q._claim_next({"b"})
        with self.assertRaises(RuntimeError):
            self.q._finish(stale, "completed")
        with self.assertRaises(RuntimeError):
            self.q.reconcile("a", 1, verified_stopped=True, identity=identity)
        self.assertEqual(self.q.active(), ("b", current.generation))

    def test_no_weak_recovery(self):
        self.q.enqueue("a")
        self.q._claim_next({"a"})
        identity = self.q.active_identity()
        self.assertIsNotNone(identity)
        for flag in (False, 1, "yes"):
            with self.assertRaises(ValueError):
                self.q.reconcile("a", 1, verified_stopped=flag, identity=identity)
        self.assertEqual(self.q.active(), ("a", 1))

    def test_two_processes_one_slot(self):
        ctx = mp.get_context("spawn")
        ready, release = ctx.Event(), ctx.Event()
        self.q.enqueue("a")
        self.q.enqueue("b")
        worker = ctx.Process(target=compete, args=(self.path, ready, release))
        worker.start()
        try:
            self.assertTrue(ready.wait(15))
            self.assertIsNone(self.run_one({"b": self.fail}))
        finally:
            release.set()
            worker.join(20)
        self.assertEqual(worker.exitcode, 0)
        self.assertEqual(self.run_one({"b": int}).state, "completed")

    def test_two_threads_do_not_claim_two_tasks_at_once(self):
        entered, release = threading.Event(), threading.Event()
        outcomes = []
        self.q.enqueue("a")
        self.q.enqueue("b")

        def first_action():
            entered.set()
            if not release.wait(5):
                raise TimeoutError("test release was not signalled")

        worker = threading.Thread(
            target=lambda: outcomes.append(self.run_one({"a": first_action})))
        worker.start()
        try:
            self.assertTrue(entered.wait(5))
            self.assertIsNone(self.run_one({"b": self.fail}))
        finally:
            release.set()
            worker.join(10)
        self.assertFalse(worker.is_alive())
        self.assertEqual(outcomes[0].task_id, "a")
        self.assertEqual(self.run_one({"b": int}).task_id, "b")

    def test_incompatible_schema_is_rejected(self):
        incompatible_path = self.path.with_name("incompatible.sqlite3")
        db = sqlite3.connect(incompatible_path)
        try:
            with db:
                db.execute("CREATE TABLE tasks (task_id TEXT)")
                db.execute("CREATE TABLE events (sequence INTEGER)")
                db.execute("CREATE TABLE queue_slot (singleton INTEGER)")
                db.execute("PRAGMA user_version=1")
        finally:
            db.close()
        with self.assertRaises(ValueError):
            ResourceQueue(incompatible_path)

    def test_locked_database_surfaces_bounded_timeout(self):
        lock = sqlite3.connect(self.path, timeout=0)
        try:
            lock.execute("BEGIN EXCLUSIVE")
            with self.assertRaises(sqlite3.OperationalError):
                self.q.enqueue("locked")
        finally:
            lock.rollback()
            lock.close()

    def test_write_failure_does_not_leave_partial_submission(self):
        db = sqlite3.connect(self.path)
        try:
            db.execute("""CREATE TRIGGER reject_task BEFORE INSERT ON tasks
                BEGIN SELECT RAISE(ABORT, 'write rejected'); END""")
        finally:
            db.close()
        with self.assertRaises(sqlite3.IntegrityError):
            self.q.enqueue("a")
        self.assertIsNone(self.q.get("a"))
        self.assertEqual(self.q.history("a"), [])

    def test_interrupted_finalization_keeps_claim_custody(self):
        self.q.enqueue("a")
        db = sqlite3.connect(self.path)
        try:
            db.execute("""CREATE TRIGGER reject_completion BEFORE UPDATE ON tasks
                WHEN NEW.state='completed'
                BEGIN SELECT RAISE(ABORT, 'finalization interrupted'); END""")
        finally:
            db.close()
        with self.assertRaises(sqlite3.IntegrityError):
            self.run_one({"a": lambda: "done"})
        self.assertEqual(self.q.active(), ("a", 1))
        self.assertEqual(self.q.get("a")["state"], "running")

    def test_dead_process_never_unlocks_automatically(self):
        self.q.enqueue("a")
        self.q.enqueue("b")
        worker = mp.get_context("spawn").Process(target=exit_early, args=(self.path,))
        worker.start()
        worker.join(20)
        self.assertEqual(worker.exitcode, 17)
        self.assertIsNone(self.run_one({"b": self.fail}))
        identity = self.q.active_identity()
        self.assertIsNotNone(identity)
        self.q.reconcile(
            identity.task_id, identity.generation,
            verified_stopped=True, identity=identity
        )
        self.assertEqual(self.q.get("a")["state"], "orphaned")
        self.assertEqual(self.run_one({"b": int}).state, "completed")

    def test_deferred_result_retains_slot(self):
        self.q.enqueue("a")
        with self.assertRaises(TypeError):
            self.run_one({"a": Future})
        self.assertEqual(self.q.active(), ("a", 1))

    def test_async_function_rejected(self):
        async def job():
            pass
        self.q.enqueue("a")
        with self.assertRaises(TypeError):
            self.run_one({"a": job})
        self.assertEqual(self.q.get("a")["state"], "queued")

    def test_interrupted_callback_retains_slot(self):
        def stop():
            raise KeyboardInterrupt
        self.q.enqueue("a")
        with self.assertRaises(KeyboardInterrupt):
            self.run_one({"a": stop})
        self.assertEqual(self.q.active(), ("a", 1))

    def test_damaged_slot_fails_closed(self):
        self.q.enqueue("a")
        db = sqlite3.connect(self.path)
        try:
            with db:
                db.execute("DELETE FROM queue_slot")
        finally:
            db.close()
        with self.assertRaises(RuntimeError):
            self.run_one({"a": self.fail})

    def test_foreign_database_refused(self):
        db = sqlite3.connect(self.path)
        try:
            with db:
                db.execute("PRAGMA user_version=9")
        finally:
            db.close()
        with self.assertRaises(ValueError):
            ResourceQueue(self.path)

    def test_no_transport_or_process_control(self):
        source = Path(__file__).resolve().parents[1] / "orion_queue.py"
        tree = ast.parse(source.read_text(encoding="utf-8"))
        modules = {a.name.split(".")[0] for n in ast.walk(tree)
                   if isinstance(n, ast.Import) for a in n.names}
        modules.update(n.module.split(".")[0] for n in ast.walk(tree)
                       if isinstance(n, ast.ImportFrom))
        self.assertFalse(modules & {"http", "urllib", "socket", "requests", "subprocess"})
