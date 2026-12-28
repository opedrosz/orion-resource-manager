# Referência da API

O nome de import instalado é `orion_queue`. As dependências de runtime se limitam
à biblioteca padrão do Python.

## Tipos e telemetria

```python
MemorySnapshot(
    total_bytes: int,
    available_bytes: int,
    committed_bytes: int | None = None,
    free_bytes: int | None = None,
    used_bytes: int | None = None,
)
```

`memory_snapshot()` coleta memória do host. Linux prioriza `MemAvailable` e usa
telemetria de páginas livres como fallback se o campo estiver ausente. Windows
informa memória física disponível e estimativa de commit do sistema. Falhas de
coleta geram `OSError`; valores inválidos ou inconsistentes não são substituídos
por números inventados.

`can_admit(snapshot, reserve_bytes=0, estimated_bytes=0)` informa se
`available_bytes >= reserve_bytes + estimated_bytes`. Valores inválidos geram
`TypeError` ou `ValueError`. É uma decisão pontual de admissão, não uma reserva
nem um limite global.

## Fila

```python
ResourceQueue(path: str | pathlib.Path)
```

Use um arquivo persistente, local e novo, dedicado a uma fila. Bancos em memória,
schemas incompatíveis e arquivos com tabelas não relacionadas são rejeitados. A
coordenação cobre somente participantes cooperantes que usam o mesmo arquivo local.

| Método | Contrato |
|---|---|
| `enqueue(task_id, priority=50, estimated_bytes=0) -> bool` | IDs têm 1–64 letras ASCII, dígitos, `_` ou `-`. Prioridade e bytes devem caber em inteiros SQLite com sinal de 64 bits. Retorna `False` para duplicata com metadados idênticos; o mesmo ID com metadados diferentes gera `ValueError`. |
| `run_next(actions, *, reserve_bytes=0, snapshot=memory_snapshot) -> Outcome \| None` | Considera apenas IDs enfileirados presentes em `actions`, seleciona no máximo um, coleta memória antes de executar o callback síncrono e registra o resultado. Retorna `None` quando não há tarefa elegível vinculada ou a vaga está ocupada. Pressão de memória retorna `Outcome(..., "blocked_memory")` sem executar o callback; chamadas posteriores podem tentar novamente com espera e quantidade limitadas. |
| `get(task_id) -> dict \| None` | Retorna a linha de metadados da tarefa ou `None`. |
| `history(task_id) -> list[str]` | Retorna eventos de estado na ordem de gravação. |
| `cancel(task_id) -> bool` | Cancela somente tarefas `queued` ou `blocked_memory`; não interrompe código em execução. |
| `active() -> tuple[str, int] \| None` | Retorna o ID e a geração ativos para revisão do operador. |
| `reconcile(task_id, generation, *, verified_stopped, identity) -> None` | Libera uma reivindicação interrompida correspondente somente se o chamador passar `True` literal após verificar independentemente que todos os efeitos da tarefa terminaram. A biblioteca não verifica essa declaração. |
| `active_identity() -> RecoveryIdentity \| None` | Captura a identidade exata da reserva ativa. |

Uma interrupção cooperativa do callback como `KeyboardInterrupt` registra
`execution_uncertain`. Se o processo encerrar abruptamente, a reserva
persiste e esse evento pode estar ausente. Só uma reconciliação concorrente
consegue finalizar a geração ativa.

Use `active_identity()` antes de confirmar a parada e passe a identidade
retornada em `reconcile(..., identity=identity, verified_stopped=True)`.
O vínculo distingue reservas que recebem o mesmo ID e geração após
restauração de um snapshot anterior, quando os tokens são diferentes.
Desde 0.1.0rc3, a identidade é obrigatória; sua omissão gera TypeError.
Não atualize a identidade depois da verificação nem substitua a reserva
verificada por outra. Restaurar um snapshot que já contém a mesma
identidade ativa está fora dessa proteção. Pare todos os escritores antes
de restaurar o banco e reconcilie os efeitos externos independentemente.

`Outcome` expõe `task_id`, `state` e `value`. A conclusão normal do callback
registra `completed`; exceções do callback ou da telemetria registram `failed` e
são propagadas. Resultado adiado não é suportado e mantém a custódia para
reconciliação manual. Entrada inválida gera `TypeError` ou `ValueError`; erros
SQLite, inclusive timeout limitado de lock, são propagados ao chamador.
