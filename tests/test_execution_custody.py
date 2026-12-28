
import sqlite3
import tempfile
import unittest
from pathlib import Path

from orion_queue import ExecutionUncertain, MemorySnapshot, ResourceQueue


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
            with self.assertRaises(RuntimeError):
                reopened.reconcile("first", 2, verified_stopped=True)
            reopened.reconcile("first", 1, verified_stopped=True)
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
