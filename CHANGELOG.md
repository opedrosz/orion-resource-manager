# Changelog

## Unreleased

- Breaking recovery API change: require the exact previously observed
  `RecoveryIdentity` in every manual reconciliation.
- Reject omitted, invalid and stale identities without releasing custody.
- Preserve the SQLite schema; database rollback still requires external
  reconciliation. Restoring the same active identity is outside this protection.
- Candidate version: 0.1.0rc3; publication and full CI qualification pending.

### Mudança de contrato (Português)

- Identidade da reserva obrigatória em toda reconciliação manual.
- Identidades ausentes, inválidas ou obsoletas não liberam a custódia.
- Schema SQLite preservado; restauração exige reconciliação externa.
- Count retry events only for attached, memory-blocked tasks.

- Retain the active generation and record an audit event when external shutdown is explicitly uncertain.
- Record cooperative interruption and retain the generation after abrupt process exit.
- Refuse incompatible database identities, hidden columns and missing live backing files.
- Pin the qualified packaging backend.

## 0.1.0-rc.2 · Proposed candidate

- Prefer Linux `MemAvailable`, expose separate free/available/used telemetry, and
  fail closed for invalid memory readings.
- Remove the implicit 2 GiB admission reserve; callers choose an application-
  appropriate reserve explicitly.
- Keep memory-blocked tasks recoverable through delayed, bounded admission checks;
  add priority aging and cancellation while blocked.
- Validate signed 64-bit SQLite inputs and existing queue schema; retain the
  current schema version and document the local database custody boundary.
- Add the initial installable package metadata and evidence-ledger schema.
- Harden the synthetic Runtime Contract Lab with strict JSON parsing,
  request-bound one-time grants, replay rejection, content-type checks and
  finite request/shutdown timeouts.

This version is a proposal only. The Linux test suite passed locally; the
Windows/Python matrix and the declared pinned build backend remain unverified.
No artifact or release has been published.

### 0.1.0-rc.2 · Candidata proposta (Português)

- Prioriza `MemAvailable` no Linux, separa telemetria de memória e falha de modo
  seguro diante de leituras inválidas.
- Remove a reserva implícita de 2 GiB; o aplicativo escolhe sua reserva.
- Mantém tarefas bloqueadas por memória recuperáveis com tentativas limitadas.
- Valida limites de inteiros SQLite e schema existente, sem alterar a versão do
  schema; documenta a fronteira de confiança do banco local.
- Adiciona metadados iniciais de pacote instalável e schema para ledger de evidências.
- Endurece o Runtime Contract Lab sintético com JSON estrito, grants de uso único
  vinculados à requisição, rejeição de replay, validação de Content-Type e timeouts
  finitos para requisições e encerramento.

Esta versão é apenas uma proposta. A suíte Linux passou localmente; a matriz
Windows/Python e o backend de build fixado declarado ainda não foram verificados.
Nenhum artefato ou release foi publicado.

## 0.1.0-rc.1 · Release candidate

- Extracted memory sampling and SQLite queue primitives into a single Python module.
- Added synchronous admission, priority ordering, queued cancellation and event history.
- Bound completion to owner and generation. Interrupted jobs require operator review.
- Included a deterministic example and cross-process tests.

This source candidate has no migration path from other queue schemas. Start with
a dedicated file. There is no HTTP transport or model lifecycle management.
