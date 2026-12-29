# Security

This project is experimental and is not a sandbox or global resource boundary.
Use a dedicated local directory, trusted inputs and synthetic identifiers.
Review [the architecture and database trust boundary](ARCHITECTURE.md) before
using real data. The SQLite file exposes IDs and timing to readers; a writer can
bypass or corrupt cooperative custody. The random owner token is not an
authentication boundary against local database access.

If available, use **Security → Report a vulnerability** in this repository.
Otherwise open a minimal issue asking the maintainer for a private channel.
Keep reproduction details private until coordinated disclosure. Include the commit,
Python version, operating system and a small synthetic reproducer in the private report.
Never post credentials, personal paths, runtime files or production traces.
Revoke exposed secrets before attempting cleanup.

## Português

O projeto é experimental e não é sandbox nem limite global de recursos. O banco
SQLite expõe IDs e horários a quem pode lê-lo; quem pode escrevê-lo pode
contornar ou corromper a custódia cooperativa. O token aleatório não autentica
um escritor local do banco.

Use dados fictícios e um diretório exclusivo. Informe falhas em privado na aba
Security, se disponível. Caso contrário, peça um canal privado em uma issue sem
detalhes da falha. Não anexe arquivos de execução ou credenciais.

Use a dedicated database on a local filesystem under a trusted account. Report
uncertain external shutdown with ExecutionUncertain and retain the slot until
independent stop verification. The queue rejects unexpected schema objects on
reopen. This validation does not establish the integrity of an adversarially
modified database.

When verifying a workload stopped, capture `active_identity()` before
verification and pass it back to `reconcile` as a mandatory argument.
Never reuse a proof for a different claim. A restored snapshot containing
the same active identity is not distinguished by this mechanism.
Treat the identity as local
operational metadata. Stop all cooperating writers before restoring a queue
database and verify effects that may already have occurred.

## Secret detection

See the [secret detection pipeline](tools/security/README.md) for local checks,
release gates and incident handling.
