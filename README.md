# ORION Resource Manager

[Português](README.pt-BR.md) · [Architecture and recovery](ARCHITECTURE.md) · [MIT](LICENSE)

A small Python queue for jobs that compete for memory on one computer.
Multiple processes can share one SQLite file. At most one cooperating caller
holds the slot. A job starts only when its estimate leaves the requested RAM
reserve available.

**Experimental.** Use synchronous, trusted functions that finish all work before
returning or raising. No network, model server, GPU utilities or background worker.

## Try it

Use standard CPython 3.13 with SQLite on Windows or Linux. From the checkout run

```sh
python -B example.py
python -B -m unittest discover -s tests -v
```

Expected example output

```text
small completed 10
large blocked_memory None
```

The example uses a temporary database and a simulated 16 available bytes.
With 4 reserved, 12 fits and 13 does not.

## Put it to work

Keep `orion_queue.py` and its license with your project. Use a new private local
database and replace the example calculation with a synchronous function.

```python
from orion_queue import ResourceQueue

q = ResourceQueue("jobs.sqlite3")
q.enqueue("batch_42", priority=5, estimated_bytes=64 * 1024**2)
result = q.run_next({"batch_42": lambda: sum(range(1000))})
print(q.get("batch_42")["state"], q.history("batch_42"))
```

The default reserve is 2 GiB. A lower priority number runs first among attached
jobs. A repeated ID never runs twice. Use a fresh ID after a blocked or failed job.
No automatic retry. If a worker exits mid-job, follow the [recovery procedure](ARCHITECTURE.md#recovery).

The check samples host memory once. Other processes, containers, native code and
detached work can exceed the estimate. The queue cannot stop external work or
enforce system-wide limits. Use meaningless IDs. They are stored in clear text.

## Research collection

[Local AI Research, Runtime SDK and AI Evaluation](research/README.md): bilingual research notes, deterministic examples and regression tests. No live inference or private sources.
