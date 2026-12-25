"""Run with python example.py from the repository root."""
from pathlib import Path
from tempfile import TemporaryDirectory

from orion_queue import MemorySnapshot, ResourceQueue


def main():
    with TemporaryDirectory() as work:
        queue = ResourceQueue(Path(work) / "queue.sqlite3")
        queue.enqueue("large", priority=10, estimated_bytes=13)
        queue.enqueue("small", priority=1, estimated_bytes=12)
        actions = {"large": lambda: 99, "small": lambda: sum(range(5))}
        for _ in actions:
            item = queue.run_next(actions, reserve_bytes=4, snapshot=lambda: MemorySnapshot(32, 16))
            print(item.task_id, item.state, item.value)


if __name__ == "__main__":
    main()
