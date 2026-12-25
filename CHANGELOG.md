# Changelog

## 0.1.0-rc.1 · Release candidate

- Extracted memory sampling and SQLite queue primitives into a single Python module.
- Added synchronous admission, priority ordering, queued cancellation and event history.
- Bound completion to owner and generation. Interrupted jobs require operator review.
- Included a deterministic example and cross-process tests.

This source candidate has no migration path from other queue schemas. Start with
a dedicated file. There is no HTTP transport or model lifecycle management.
