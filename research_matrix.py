"""Deterministic admission experiment; byte counts are deliberately synthetic."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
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
    return rows


if __name__ == "__main__":
    print(json.dumps(experiment(), indent=2))
