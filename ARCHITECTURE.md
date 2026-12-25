# Execution contract

One local SQLite database is the coordination boundary. Use a fresh file on a
local filesystem for each independent queue. Keep it under access control.
Every participant with write access can bypass the protocol. The database grows
with each unique task. Keep a retention plan, including backups and journals.

1. `enqueue` validates ID, integer priority and nonnegative byte estimate. A matching
   duplicate returns False. Different metadata for the same ID raises ValueError.
2. `run_next` takes a mapping of local callbacks and enters BEGIN IMMEDIATE.
   The queue looks only at attached IDs, breaking ties by insertion order.
   A busy slot or no matching job returns None. The owner identity, incremented
   generation and running state commit together before the callback starts.
3. With no SQLite lock held, a physical memory snapshot checks the estimate plus
   reserve. Linux uses available physical pages and Windows uses GlobalMemoryStatusEx.
   Measurements exclude GPU budgets and may differ from container limits.
4. A synchronous exception records failed and propagates. A low reading records
   blocked_memory. A normal return records completed. Every completion matches
   ID, owner and generation within one transaction. A stale writer cannot release
   a newer claim. Only queued jobs can be cancelled with `q.cancel(id)`.

The ledger stores timing, ID, priority, estimate, state, events and the current
owner marker. Callback code, arguments, results and exception messages are not
written. Use opaque IDs of 1–64 ASCII letters, digits, underscores or hyphens.
Callbacks must complete synchronously, including error handling. A returned
Future or generator can indicate deferred work and leaves the slot held.
An application that silently starts background work breaks the contract.

## Recovery

A crash, interrupt or failed final commit can leave a claim active. Do not use
a timeout, process ID or a disconnected socket as proof of termination.

1. Pause submissions and stop competing workers through your application.
2. Inspect `q.active()`. Record its exact ID and generation. Verify independently
   that all effects of that job have ended. If uncertain, keep the slot held.
3. Only after verification, call `q.reconcile(recorded_id, recorded_generation, verified_stopped=True)`.
   This is a trusted operator assertion. The library cannot verify it. A changed
   generation rejects the action. The old ID becomes orphaned and cannot replay.
4. Inspect history and reconcile any side effects before submitting a new ID.

Em caso de queda, suspenda as submissões e confira o ID e a geração de `q.active()`.
Só confirme o encerramento depois de verificar externamente que a tarefa e seus
efeitos terminaram. Em caso de dúvida, mantenha a vaga bloqueada. Nunca substitua
o banco em uso nem repita automaticamente uma operação interrompida.

## Release and rollback

Run both documented commands in a fresh checkout. The source distribution requires
only the Python standard library. CI uses pinned checkout and setup-python actions
to prepare runners. No provider credentials are used. Before an upgrade, quiesce
workers and back up the closed database. Roll back code only against a compatible
schema. Restoring an old database can duplicate effects and requires reconciliation.
