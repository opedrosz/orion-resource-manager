"""V1.2C Windows-compatibility regressions (run on Linux, construct for Windows)."""
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import orion_queue
from contract_lab import MODEL, exchange, fixture
from orion_queue import MemorySnapshot, ResourceQueue, memory_snapshot


class WindowsCompatTests(unittest.TestCase):
    def test_sysconf_absent_fails_closed_not_attribute_error(self):
        with patch.object(orion_queue.os, "sysconf", None, create=True):
            with self.assertRaises(OSError):
                orion_queue._sysconf("SC_PAGE_SIZE")

    def test_windows_telemetry_uses_global_memory_status_ex(self):
        def fake_status(state_ref):
            state = state_ref._obj
            state.ullTotalPhys = 16 * 1024**3
            state.ullAvailPhys = 8 * 1024**3
            state.ullTotalPageFile = 20 * 1024**3
            state.ullAvailPageFile = 12 * 1024**3
            return 1
        fake_windll = SimpleNamespace(
            kernel32=SimpleNamespace(GlobalMemoryStatusEx=fake_status))
        with patch.object(orion_queue, "_backend", return_value="windows"), \
                patch.object(orion_queue.ctypes, "windll", fake_windll, create=True):
            snap = memory_snapshot()
        self.assertEqual(snap.total_bytes, 16 * 1024**3)
        self.assertEqual(snap.available_bytes, 8 * 1024**3)
        self.assertEqual(snap.committed_bytes, 8 * 1024**3)

    def test_sqlite_temp_directory_removable_after_operations(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "queue.sqlite3"
            q = ResourceQueue(path)
            q.enqueue("a")
            result = q.run_next({"a": lambda: "done"}, reserve_bytes=0,
                                snapshot=lambda: MemorySnapshot(32, 16))
            self.assertEqual(result.state, "completed")
            self.assertTrue(path.exists())
        # TemporaryDirectory cleanup succeeded: no locked SQLite handle remained.

    def test_expected_sum_overflow_rejected_and_next_request_recovers(self):
        with fixture() as (port, token):
            def propose(rid, values):
                return exchange(port, token, "POST", "/v1/chat/completions",
                                {"model": MODEL, "scenario": "propose",
                                 "request_id": rid, "generation": 1,
                                 "payload": {"values": values}})[0]
            self.assertEqual(propose("ovf-sum", [1e308, 1e308]), 400)
            self.assertEqual(propose("after-ovf", [2, 3]), 200)

    def test_fixture_shutdown_closes_sockets_and_workers_bounded(self):
        started = time.monotonic()
        with fixture() as (port, token):
            drip = socket.create_connection(("127.0.0.1", port), timeout=3)
            try:
                drip.sendall(b"POST /v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1:"
                             + str(port).encode()
                             + b"\r\nContent-Length: 100\r\n\r\n{")
            finally:
                pass
        elapsed = time.monotonic() - started
        drip.close()
        self.assertLess(elapsed, 3.0)
        alive = [t.name for t in threading.enumerate()
                 if t.name == "orion-contract-lab" and t.is_alive()]
        self.assertEqual(alive, [])
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", port), timeout=1)


if __name__ == "__main__":
    unittest.main()


class WindowsTargetedFixV12DTests(unittest.TestCase):
    def test_linux_backend_exercised_even_when_os_name_is_nt(self):
        # V1.2D: os.name == 'nt' must not shadow the Linux backend in tests.
        contents = "MemTotal: 1000 kB\nMemFree: 100 kB\nMemAvailable: 600 kB\n"
        with patch.object(orion_queue.os, "name", "nt"), \
                patch.object(orion_queue, "_backend", return_value="linux"), \
                patch.object(orion_queue, "Path") as path:
            path.return_value.read_text.return_value = contents
            snap = memory_snapshot()
        path.assert_called_once_with("/proc/meminfo")
        self.assertEqual(snap.total_bytes, 1000 * 1024)
        self.assertEqual(snap.available_bytes, 600 * 1024)

    def test_backend_dispatch_windows_precedence(self):
        with patch.object(orion_queue.os, "name", "nt"):
            self.assertEqual(orion_queue._backend(), "windows")
