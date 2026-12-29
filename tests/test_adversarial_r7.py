"""R7 adversarial regressions: each confirmed defect gets a specific test."""
import json
import socket
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path

from contract_lab import MODEL, exchange, fixture
from orion_queue import MemorySnapshot, ResourceQueue


def post(port, token, **payload):
    status, body = exchange(port, token, "POST", "/v1/chat/completions",
                            {"model": MODEL, **payload})
    return status, body


def propose(port, token, request_id="req-1", generation=1, payload=None):
    return post(port, token, scenario="propose", request_id=request_id,
                generation=generation,
                payload={"values": [2, 3]} if payload is None else payload)


def result(port, token, grant, request_id="req-1", generation=1, payload=None, value=5):
    return post(port, token, scenario="result", grant=grant, request_id=request_id,
                generation=generation,
                payload={"values": [2, 3]} if payload is None else payload,
                tool_result={"id": "call-1", "value": value})[0]


class ContractAdversarialTests(unittest.TestCase):
    def test_1_superseded_grant_is_obsolete(self):
        with fixture() as (port, token):
            _, body = propose(port, token, generation=1)
            old_grant = json.loads(body)["grant"]
            self.assertEqual(propose(port, token, generation=2)[0], 200)
            self.assertEqual(result(port, token, old_grant, generation=1), 403)

    def test_2_generation_cannot_regress(self):
        with fixture() as (port, token):
            self.assertEqual(propose(port, token, generation=5)[0], 200)
            self.assertEqual(propose(port, token, generation=3)[0], 409)

    def test_3_result_must_match_payload(self):
        with fixture() as (port, token):
            _, body = propose(port, token, payload={"values": [10, 20]})
            grant = json.loads(body)["grant"]
            # sum is 30; the historical fixed value 5 is inconsistent
            self.assertEqual(
                result(port, token, grant, payload={"values": [10, 20]}, value=5), 400)
            self.assertEqual(
                result(port, token, grant, payload={"values": [10, 20]}, value=30), 200)

    def test_4_json_numeric_overflow_rejected_cleanly(self):
        with fixture() as (port, token):
            raw = (b'{"model":"fixture-model","scenario":"propose",'
                   b'"request_id":"ovf","generation":1,'
                   b'"payload":{"values":[1e999]}}')
            status, _ = exchange(port, token, "POST", "/v1/chat/completions", raw)
            self.assertEqual(status, 400)
            raw_big = (b'{"model":"fixture-model","scenario":"propose",'
                       b'"request_id":"ovf2","generation":1,'
                       b'"payload":{"values":[1' + b'0' * 100 + b']}}')
            status, _ = exchange(port, token, "POST", "/v1/chat/completions", raw_big)
            self.assertEqual(status, 400)
            # server still healthy afterwards
            self.assertEqual(propose(port, token, request_id="after")[0], 200)

    def test_5_slow_request_does_not_contaminate_subsequent(self):
        with fixture() as (port, token):
            slow = socket.create_connection(("127.0.0.1", port), timeout=3)
            try:
                slow.sendall(b"POST /v1/chat/completions HTTP/1.1\r\n"
                             b"Host: 127.0.0.1:" + str(port).encode() + b"\r\n"
                             b"Authorization: Bearer " + token.encode() + b"\r\n"
                             b"Content-Type: application/json\r\n"
                             b"Content-Length: 100\r\n\r\n{")
                stop = threading.Event()

                def drip():
                    while not stop.is_set():
                        try:
                            slow.sendall(b" ")
                        except OSError:
                            return
                        time.sleep(0.2)

                threading.Thread(target=drip, daemon=True).start()
                started = time.monotonic()
                try:
                    status, _ = propose(port, token, request_id="next")
                finally:
                    stop.set()
                elapsed = time.monotonic() - started
                self.assertEqual(status, 200)
                self.assertLess(elapsed, 2.0)
            finally:
                slow.close()

    def test_6_shutdown_bounded_despite_dripping_client(self):
        ctx = fixture()
        port, token = ctx.__enter__()
        drip_stop = threading.Event()

        def drip():
            try:
                s = socket.create_connection(("127.0.0.1", port), timeout=3)
                s.sendall(b"POST /v1/chat/completions HTTP/1.1\r\n"
                          b"Host: 127.0.0.1:" + str(port).encode() + b"\r\n"
                          b"Authorization: Bearer " + token.encode() + b"\r\n"
                          b"Content-Type: application/json\r\n"
                          b"Content-Length: 100\r\n\r\n{")
                while not drip_stop.is_set():
                    s.sendall(b" ")
                    time.sleep(0.2)
                s.close()
            except OSError:
                pass

        thread = threading.Thread(target=drip, daemon=True)
        thread.start()
        time.sleep(0.3)
        started = time.monotonic()
        try:
            ctx.__exit__(None, None, None)
        finally:
            drip_stop.set()
        self.assertLess(time.monotonic() - started, 3.0)


class QueueClockTests(unittest.TestCase):
    def test_7_clock_rollback_does_not_strand_blocked_task(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "queue.db"
            queue = ResourceQueue(path)
            queue.enqueue("job-1", estimated_bytes=10**9)
            snap = lambda: MemorySnapshot(10**6, 10**6)
            outcome = queue.run_next({"job-1": lambda: "ran"}, snapshot=snap)
            self.assertEqual(outcome.state, "blocked_memory")
            # Simulate wall clock having been far ahead when blocked, then
            # rolling back: finished_at is now an hour in the future.
            with closing(sqlite3.connect(path)) as db:
                db.execute("UPDATE tasks SET finished_at=? WHERE task_id='job-1'",
                           (time.time() + 3600,))
                db.commit()
            big = lambda: MemorySnapshot(10**12, 10**12)
            outcome = queue.run_next({"job-1": lambda: "ran"}, snapshot=big)
            self.assertIsNotNone(outcome)
            self.assertEqual((outcome.state, outcome.value), ("completed", "ran"))


if __name__ == "__main__":
    unittest.main()
