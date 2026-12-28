# API reference

The installed import name is `orion_queue`. Runtime dependencies are limited to
the Python standard library.

## Types and telemetry

```python
MemorySnapshot(
    total_bytes: int,
    available_bytes: int,
    committed_bytes: int | None = None,
    free_bytes: int | None = None,
    used_bytes: int | None = None,
)
```

`memory_snapshot()` samples host memory. Linux prefers `MemAvailable` and falls
back to free-page telemetry if it is absent. Windows reports available physical
memory and a system-wide commit estimate. Collection errors raise `OSError`;
invalid or inconsistent values are not replaced with invented numbers.

`can_admit(snapshot, reserve_bytes=0, estimated_bytes=0)` returns whether
`available_bytes >= reserve_bytes + estimated_bytes`. Invalid values raise
`TypeError` or `ValueError`. This is a point-in-time admission decision, not a
reservation or global limit.

## Queue

```python
ResourceQueue(path: str | pathlib.Path)
```

Use a new, persistent local database file dedicated to one queue. In-memory
databases, incompatible schemas and files containing unrelated tables are
rejected. Coordination covers only cooperating users of that same local file.

| Method | Contract |
|---|---|
| `enqueue(task_id, priority=50, estimated_bytes=0) -> bool` | IDs are 1–64 ASCII letters, digits, `_` or `-`. Priority and byte counts must fit SQLite signed 64-bit integers. Returns `False` for identical duplicate metadata; a duplicate ID with different metadata raises `ValueError`. |
| `run_next(actions, *, reserve_bytes=0, snapshot=memory_snapshot) -> Outcome \| None` | Considers only queued IDs present in `actions`, selects at most one, samples memory immediately before invoking its synchronous callback, and records the result. Returns `None` when no attached task is eligible or the slot is occupied. Memory pressure returns `Outcome(..., "blocked_memory")` without invoking the callback; a later call may retry with bounded delay and attempts. |
| `get(task_id) -> dict \| None` | Returns the task metadata row or `None`. |
| `history(task_id) -> list[str]` | Returns recorded state events in insertion order. |
| `cancel(task_id) -> bool` | Cancels only `queued` or `blocked_memory` tasks. It does not stop running code. |
| `active() -> tuple[str, int] \| None` | Returns the active task ID and generation for operator review. |
| `reconcile(task_id, generation, *, verified_stopped, identity) -> None` | Releases a matching interrupted claim only when the caller passes literal `True` after independently verifying all task effects have stopped. The library cannot verify this assertion. |
| `active_identity() -> RecoveryIdentity \| None` | Captures the ID, generation and local identity of the exact reservation. |

`Outcome` exposes `task_id`, `state` and `value`. Normal callback completion
records `completed`; callback or telemetry exceptions record `failed` and
propagate. A deferred callback result is unsupported and leaves custody held for
manual reconciliation. Invalid input raises `TypeError` or `ValueError`; SQLite
errors, including bounded lock timeouts, propagate to the caller.

## Explicitly retain an uncertain claim

Raise `orion_queue.ExecutionUncertain` from a callback only when that callback
cannot establish that its work stopped. The exception propagates, and
`history(task_id)` gains an `execution_uncertain` event. The task remains
`running` and `active()` continues to expose its ID and generation.
Recovery requires the exact previously observed identity and independent
stop verification, as described below. Ordinary callback errors
keep their existing failed-and-release behavior. The same event is recorded
when a callback returns an unsupported deferred result or is interrupted
by a non-ordinary exception such as `KeyboardInterrupt`. If the process
exits abruptly, the persisted claim stays active. The event may be absent.
Concurrent reconciliation of the same generation changes it only once.

For every manual recovery, obtain
`identity = queue.active_identity()` **before** verifying that the identified
workload stopped. If there is an active claim, pass
`queue.reconcile(identity.task_id, identity.generation, verified_stopped=True, identity=identity)`.
The identity also distinguishes two claims with the same ID and generation
created after restoring an older snapshot. An earlier proof cannot release
a replacement claim with a different token. Since 0.1.0rc3, identity is
mandatory; calls omitting it raise TypeError. Do not refresh the identity
after verification or substitute a new claim for the verified one.
Restoring a snapshot that already contains the same active identity is
outside this protection. Quiesce all writers before restoring a database
and independently reconcile external effects. Never release a claim based
on elapsed time alone.
