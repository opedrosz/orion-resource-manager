# Execution contract

[Português](ARCHITECTURE.pt-BR.md)

One local SQLite database is the coordination boundary. Use a fresh file on a
local filesystem for each independent queue. Keep it under access control.
Every participant with write access can bypass the protocol. The database grows
with each unique task. Keep a retention plan, including backups and journals.

1. `enqueue` validates an opaque ID, signed 64-bit integer priority and byte estimate
   (bounded to SQLite's signed 64-bit range). A matching
   duplicate returns False. Different metadata for the same ID raises ValueError.
2. `run_next` takes a mapping of local callbacks and enters `BEGIN IMMEDIATE`.
   The queue looks only at attached IDs, sorts by effective priority and insertion
   order, and ages waiting work by one priority point per minute.
   A busy slot or no matching job returns None. The owner identity, incremented
   generation and running state commit together before the callback starts.
3. With no SQLite lock held, a fresh physical-memory snapshot checks the estimate
   plus caller-selected reserve; the default reserve is zero. Linux prefers `MemAvailable`; if the field is absent, `SC_AVPHYS_PAGES`
   is a conservative fallback that does not count reclaimable cache. Malformed or
   inconsistent counters fail closed. Windows uses `GlobalMemoryStatusEx`, validates
   physical and commit counters, and reports total, available, estimated used, and
   committed memory; it has no separate free-page value in this interface.
   Measurements exclude GPU budgets and may differ from container limits.
4. A synchronous exception records failed and propagates. A low reading records
   `blocked_memory` without invoking the callback or releasing the task identity.
   A later `run_next` may retry after exponential delay, at most five admission
   checks total; the next queue pass records `failed` and returns a failed Outcome
   once that bound is exhausted. No worker or timer retries in the background.
   Normal return records completed.
   Every completion matches
   ID, owner and generation within one transaction. A stale writer cannot release
   a newer claim. Queued and memory-blocked jobs can be cancelled with `q.cancel(id)`.

The ledger stores timing, ID, priority, estimate, state, events and the current
owner marker. Callback code, arguments, results and exception messages are not
written. Use opaque IDs of 1–64 ASCII letters, digits, underscores or hyphens.
Callbacks must complete synchronously, including error handling. A returned
Future or generator can indicate deferred work and leaves the slot held.
An application that silently starts background work breaks the contract.

The database file is a local trust boundary, not a security sandbox. Anyone who
can read it can inspect IDs, timing and custody metadata; anyone who can write it
can bypass coordination or corrupt the ledger. The random owner token and
generation prevent stale cooperative completion, but do not authenticate a
database writer or protect the file from replacement. Use filesystem permissions,
a dedicated local file, and a trusted application boundary. Do not treat SQLite
locks as a system-wide resource reservation or as protection against nonparticipants.
All participants must use the same local database file; network filesystems and
independently copied database files are outside the supported coordination scope.

## Recovery

A crash, interrupt or failed final commit can leave a claim active. Do not use
a timeout, process ID or a disconnected socket as proof of termination.

1. Pause submissions and stop competing workers through your application.
2. Capture `identity = q.active_identity()` before verifying termination.
   If it is None, there is no active claim to reconcile. Independently verify
   that all effects of the identified job have ended. If uncertain, keep custody.
3. Only after verification, call
   `q.reconcile(identity.task_id, identity.generation, verified_stopped=True, identity=identity)`.
   This is a trusted operator assertion. The library cannot verify it.
   A changed identity rejects the action. Do not refresh the recorded identity
   to reuse an earlier proof. The old ID becomes orphaned in the current database.
4. Inspect history and reconcile any side effects before submitting a new ID.

## Release and rollback

Run the documented install, example and test commands in a clean environment. Runtime
use requires only the Python standard library. CI uses pinned checkout and
setup-python actions to prepare runners. No provider credentials are used. Before an upgrade, quiesce
workers and back up the closed database. Roll back code only against a compatible
schema. Restoring an old database can duplicate effects and requires reconciliation.

## Explicit uncertainty

The task stays running when the synchronous adapter reports uncertain shutdown.
This preserves the version 1 schema and the claim owner until reconciliation.
An audit event distinguishes reported uncertainty from an ordinary running job.
It carries the opaque task ID and event kind. No runtime-specific identity or
exception message is stored.
