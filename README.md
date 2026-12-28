# ORION Resource Manager

[Português](README.pt-BR.md) · [API reference](API_REFERENCE.md) · [Architecture and recovery](ARCHITECTURE.md) · [MIT](LICENSE)

A small Python queue for jobs that compete for memory on one computer.
Multiple processes can share one SQLite file. At most one cooperating caller
holds the slot. A job starts only when its estimate leaves the requested RAM
reserve available.

**Experimental.** Use synchronous, trusted functions that finish all work before
returning or raising. No network, model server, GPU utilities or background worker.

## Try it

Supports CPython 3.11–3.13 with SQLite on Windows or Linux. Install from the
repository checkout and run the example and tests:

```sh
python -m pip install .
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

The installed import remains `orion_queue`. Use a new private local database and
replace the example calculation with a synchronous function.

```python
from orion_queue import ResourceQueue

q = ResourceQueue("jobs.sqlite3")
q.enqueue("batch_42", priority=5, estimated_bytes=64 * 1024**2)
result = q.run_next({"batch_42": lambda: sum(range(1000))})
print(q.get("batch_42")["state"], q.history("batch_42"))
```

There is no hidden RAM reserve; the default reserve is zero. Set an application-
appropriate `reserve_bytes` explicitly when calling `run_next`. A lower priority
number runs first among attached jobs; waiting tasks gain one priority point per
minute to limit starvation.
A memory-blocked task remains visible and eligible for up to five admission
checks, with a bounded delay between checks. No worker runs in the background;
the application must call `run_next` again. A callback is never invoked when
admission is blocked. Once the retry limit is reached, `run_next` returns a
`failed` outcome and records it. After a callback/telemetry error, inspect the
terminal state and use a fresh ID for a new submission. If a worker exits
mid-job, follow the [recovery procedure](ARCHITECTURE.md#recovery).

Linux prefers `MemAvailable`; if absent, free-page telemetry is used as a
conservative fallback and does not include reclaimable cache. `free_bytes` and
`available_bytes` are separate; `used_bytes` means total minus available, an
admission estimate rather than process RSS. Windows reports available physical
memory and a system-wide commit estimate; it does not expose a directly
equivalent free-page counter here.

The check samples host memory immediately before admission, not continuously.
Other processes, containers, native code and detached work can exceed the
estimate after the decision. RAM is admission telemetry, not a reservation or
global limit. The queue cannot stop external work or enforce system-wide limits.
Use meaningless IDs. They are stored in clear text.

SQLite coordination applies only to cooperating callers of the same dedicated
local database. Database-file access is a trust boundary: anyone able to read or
write it can inspect metadata or bypass the protocol. Custody tokens protect
against stale cooperative completions, not a hostile local database writer.

## Research collection

[Local AI Research, Runtime Contract Lab and AI Evaluation](research/README.md): bilingual research notes, deterministic examples and regression tests. No live inference or private sources.

## Uncertain execution

A synchronous callback that starts externally managed work can raise
`ExecutionUncertain` if it cannot confirm that work has stopped. The queue
records the event and keeps the active generation across restarts. Use
`active()` to inspect it and reconcile only after independently confirming
that the underlying work has stopped. The queue uses physical RAM admission
with one cooperating execution slot. CPU, GPU and process supervision remain
the application's responsibility.
