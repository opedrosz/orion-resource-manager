
import sqlite3
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event

from orion_queue import ExecutionUncertain, MemorySnapshot, ResourceQueue


def ample_memory():
    return MemorySnapshot(100, 100)


class CustodyTests(unittest.TestCase):
    def test_uncertain_callback_retains_slot_across_reopen(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "queue.db"
            queue = ResourceQueue(root)
            queue.enqueue("first", priority=0)
            queue.enqueue("next", priority=1)

            def unknown():
                raise ExecutionUncertain("caller could not prove completion")

            def snapshot():
                return MemorySnapshot(100, 100)

            with self.assertRaises(ExecutionUncertain):
                queue.run_next({"first": unknown}, snapshot=snapshot)
            reopened = ResourceQueue(root)
            self.assertEqual(reopened.active(), ("first", 1))
            self.assertEqual(reopened.history("first"), ["queued", "started", "execution_uncertain"])
            self.assertFalse(reopened.cancel("first"))
            self.assertIsNone(reopened.run_next({"next": lambda: None}, snapshot=snapshot))
            identity = reopened.active_identity()
            self.assertIsNotNone(identity)
            with self.assertRaises(RuntimeError):
                reopened.reconcile("first", 2, verified_stopped=True, identity=identity)
            reopened.reconcile("first", 1, verified_stopped=True, identity=identity)
            self.assertEqual(reopened.run_next({"next": lambda: 1}, snapshot=snapshot).value, 1)

    def test_reopen_refuses_unexpected_database_triggers(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "queue.db"
            ResourceQueue(root)
            conn = sqlite3.connect(root)
            try:
                conn.execute("CREATE TRIGGER extra AFTER INSERT ON tasks BEGIN SELECT 1; END")
            finally:
                conn.close()
            with self.assertRaises(ValueError):
                ResourceQueue(root)

    def test_parallel_workers_and_recovery_release_only_one_generation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "queue.db"
            queue = ResourceQueue(root)
            queue.enqueue("first")
            queue.enqueue("next")
            entered = Event()
            stop = Event()
            start_reconcile = Barrier(4)

            def interrupted():
                entered.set()
                if not stop.wait(10):
                    raise TimeoutError("test did not release the callback")
                raise KeyboardInterrupt

            def reconcile(_):
                reopened = ResourceQueue(root)
                start_reconcile.wait(timeout=10)
                try:
                    reopened.reconcile("first", 1, verified_stopped=True, identity=identity)
                except RuntimeError as error:
                    self.assertIn(str(error), ("active claim changed", "stale or foreign claim"))
                    return False
                return True

            with ThreadPoolExecutor(max_workers=4) as workers:
                active = workers.submit(
                    queue.run_next, {"first": interrupted}, snapshot=ample_memory
                )
                try:
                    self.assertTrue(entered.wait(10))
                    reopened = ResourceQueue(root)
                    self.assertEqual(reopened.active(), ("first", 1))
                    identity = reopened.active_identity()
                    self.assertIsNotNone(identity)
                    self.assertIsNone(reopened.run_next(
                        {"next": lambda: self.fail("slot is occupied")}, snapshot=ample_memory
                    ))
                finally:
                    stop.set()
                with self.assertRaises(KeyboardInterrupt):
                    active.result(timeout=10)
                self.assertEqual(queue.history("first")[-1], "execution_uncertain")
                self.assertEqual(sum(workers.map(reconcile, range(4))), 1)
            self.assertEqual(queue.history("first").count("orphaned"), 1)
            self.assertEqual(queue.run_next({"next": lambda: "value"}, snapshot=ample_memory).value,
                             "value")

    def test_process_exit_holds_generation_until_confirmed(self):
        snippet = """
import os
import sys
from orion_queue import MemorySnapshot, ResourceQueue
queue = ResourceQueue(sys.argv[1])
queue.run_next({"first": lambda: os._exit(17)}, snapshot=lambda: MemorySnapshot(100, 100))
"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "queue #1.db"
            queue = ResourceQueue(root)
            queue.enqueue("first")
            child = subprocess.run([sys.executable, "-B", "-c", snippet, str(root)], timeout=20)
            self.assertEqual(child.returncode, 17)
            reopened = ResourceQueue(root)
            self.assertEqual(reopened.active(), ("first", 1))
            self.assertEqual(reopened.history("first"), ["queued", "started"])
            identity = reopened.active_identity()
            self.assertIsNotNone(identity)
            reopened.reconcile("first", 1, verified_stopped=True, identity=identity)
            self.assertEqual(reopened.get("first")["state"], "orphaned")

    def test_rejects_wrong_application_and_view_only_database_without_initializing(self):
        from contextlib import closing

        with tempfile.TemporaryDirectory() as temp:
            for command in ("PRAGMA application_id=123", "CREATE VIEW example AS SELECT 1"):
                root = Path(temp) / ("application.db" if "PRAGMA" in command else "view.db")
                with closing(sqlite3.connect(root)) as conn:
                    conn.execute(command)
                before = root.read_bytes()
                with self.assertRaises(ValueError):
                    ResourceQueue(root)
                self.assertEqual(root.read_bytes(), before)

    def test_rejects_corrupt_or_missing_backing_file(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "queue.db"
            queue = ResourceQueue(root)
            queue.enqueue("first")
            root.rename(root.with_suffix(".saved"))
            with self.assertRaises(sqlite3.OperationalError):
                queue.active()
            self.assertFalse(root.exists())
            root.write_bytes(b"SQLite format 3\0" + bytes(120))
            before = root.read_bytes()
            with self.assertRaises(sqlite3.DatabaseError):
                ResourceQueue(root)
            self.assertEqual(root.read_bytes(), before)

    def test_stop_proof_does_not_transfer_across_snapshot_restore(self):
        def uncertain():
            raise ExecutionUncertain("synthetic unknown termination")

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "queue.db"
            queue = ResourceQueue(root)
            queue.enqueue("first")
            saved = shutil.copyfile(root, root.with_suffix(".saved"))
            with self.assertRaises(ExecutionUncertain):
                queue.run_next({"first": uncertain}, snapshot=ample_memory)
            original = queue.active_identity()

            shutil.copyfile(saved, root)
            restored = ResourceQueue(root)
            with self.assertRaises(ExecutionUncertain):
                restored.run_next({"first": uncertain}, snapshot=ample_memory)
            current = ResourceQueue(root).active_identity()
            self.assertEqual(restored.active(), (original.task_id, original.generation))
            self.assertNotEqual(original.claim_token, current.claim_token)

            with self.assertRaises(TypeError):
                restored.reconcile(*restored.active(), verified_stopped=True)
            self.assertEqual(restored.active_identity(), current)

            for invalid in (None, True, object(), original.claim_token):
                with self.subTest(invalid_type=type(invalid).__name__):
                    with self.assertRaisesRegex(RuntimeError, "identity changed"):
                        restored.reconcile(
                            *restored.active(), verified_stopped=True, identity=invalid
                        )
                    self.assertEqual(restored.active_identity(), current)

            with self.assertRaisesRegex(RuntimeError, "identity changed"):
                restored.reconcile(*restored.active(), verified_stopped=True, identity=original)
            self.assertEqual(restored.active_identity(), current)
            restored.reconcile(*restored.active(), verified_stopped=True, identity=current)
            self.assertIsNone(restored.active())
            self.assertEqual(restored.history("first").count("orphaned"), 1)

    def test_recovery_identity_cannot_be_replayed(self):
        with tempfile.TemporaryDirectory() as temp:
            queue = ResourceQueue(Path(temp) / "queue.db")
            queue.enqueue("first")
            queue.enqueue("next")
            queue._claim_next({"first"})
            identity = queue.active_identity()
            self.assertIsNotNone(identity)

            queue.reconcile(
                identity.task_id, identity.generation,
                verified_stopped=True, identity=identity
            )

            queue._claim_next({"next"})
            current = queue.active_identity()

            with self.assertRaises(RuntimeError):
                queue.reconcile(
                    identity.task_id, identity.generation,
                    verified_stopped=True, identity=identity
                )

            self.assertEqual(queue.active_identity(), current)
            self.assertEqual(queue.history("first").count("orphaned"), 1)

    def test_many_unattached_tasks_do_not_change_candidate_fifo(self):
        with tempfile.TemporaryDirectory() as temp:
            queue = ResourceQueue(Path(temp) / "queue.db")
            for i in range(60):
                queue.enqueue(f"other-{i}", priority=-10)
            queue.enqueue("first")
            queue.enqueue("second")
            actions = {"second": lambda: 2, "first": lambda: 1}
            self.assertEqual(queue.run_next(actions, snapshot=ample_memory).value, 1)
            self.assertEqual(queue.get("other-0")["state"], "queued")
