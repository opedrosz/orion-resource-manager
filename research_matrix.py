"""Deterministic admission experiment; byte counts are deliberately synthetic."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from orion_queue import MemorySnapshot, ResourceQueue


def experiment():
    rows = []
    for available, estimate, reserve in ((16, 12, 4), (16, 13, 4), (3, 0, 4), (16, 0, 4)):
        with TemporaryDirectory() as work:
            q = ResourceQueue(Path(work) / "queue.sqlite3")
            calls = []
            q.enqueue("fixture", estimated_bytes=estimate)
            result = q.run_next({"fixture": lambda: calls.append("executed")},
                                reserve_bytes=reserve, snapshot=lambda: MemorySnapshot(32, available))
            rows.append({"available": available, "estimate": estimate, "reserve": reserve,
                         "state": result.state, "calls": len(calls), "slot_free": q.active() is None})
    with TemporaryDirectory() as work:
        q = ResourceQueue(Path(work) / "queue.sqlite3")
        calls = []
        clock = [100.0]
        q.enqueue("recovery", estimated_bytes=1)
        with patch("orion_queue.time.time", side_effect=lambda: clock[0]):
            first = q.run_next({"recovery": lambda: calls.append("executed")},
                               reserve_bytes=0,
                               snapshot=lambda: MemorySnapshot(32, 0))
            clock[0] += 1
            second = q.run_next({"recovery": lambda: calls.append("executed")},
                                reserve_bytes=0,
                                snapshot=lambda: MemorySnapshot(32, 32))
        rows.append({
            "available": [0, 32],
            "estimate": 1,
            "reserve": 0,
            "state": second.state,
            "initial_state": first.state,
            "history": q.history("recovery"),
            "calls": len(calls),
            "slot_free": q.active() is None,
        })
    return rows


if __name__ == "__main__":
    print(json.dumps(experiment(), indent=2))
