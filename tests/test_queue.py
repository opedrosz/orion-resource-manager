import ast
import multiprocessing as mp
import os
import sqlite3
import unittest
from concurrent.futures import Future
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from orion_queue import MemorySnapshot, ResourceQueue, can_admit, memory_snapshot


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

    def test_native_snapshot(self):
        snap = memory_snapshot()
        self.assertGreater(snap.total_bytes, 0)
        self.assertTrue(can_admit(snap, 0))

    def test_invalid_estimates(self):
        for n in [-1, 1.5, True, "9"]:
            with self.assertRaises(ValueError):
                self.q.enqueue("a", estimated_bytes=n)
            with self.assertRaises(ValueError):
                can_admit(enough(), n)
        with self.assertRaises(ValueError):
            can_admit(MemorySnapshot(3, 4), 0)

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

    def test_cancel_queued_only(self):
        self.q.enqueue("a")
        self.assertTrue(self.q.cancel("a"))
        self.assertFalse(self.q.cancel("a"))
        self.assertIsNone(self.run_one({"a": self.fail}))
        self.assertEqual(self.q.get("a")["state"], "cancelled")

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
        self.q.reconcile("a", 1, verified_stopped=True)
        current = self.q._claim_next({"b"})
        with self.assertRaises(RuntimeError):
            self.q._finish(stale, "completed")
        with self.assertRaises(RuntimeError):
            self.q.reconcile("a", 1, verified_stopped=True)
        self.assertEqual(self.q.active(), ("b", current.generation))

    def test_no_weak_recovery(self):
        self.q.enqueue("a")
        self.q._claim_next({"a"})
        for flag in (False, 1, "yes"):
            with self.assertRaises(ValueError):
                self.q.reconcile("a", 1, verified_stopped=flag)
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

    def test_dead_process_never_unlocks_automatically(self):
        self.q.enqueue("a")
        self.q.enqueue("b")
        worker = mp.get_context("spawn").Process(target=exit_early, args=(self.path,))
        worker.start()
        worker.join(20)
        self.assertEqual(worker.exitcode, 17)
        self.assertIsNone(self.run_one({"b": self.fail}))
        self.q.reconcile(*self.q.active(), verified_stopped=True)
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
