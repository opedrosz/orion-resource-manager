# ORION Resource Manager

[English](README.md) · [Referência da API](API_REFERENCE.pt-BR.md) · [Arquitetura e recuperação](ARCHITECTURE.pt-BR.md) · [MIT](LICENSE)

Fila experimental para funções Python síncronas que disputam memória na mesma
máquina. Processos cooperantes compartilham um arquivo SQLite e uma única vaga.
Uma tarefa começa se a memória disponível cobrir a estimativa e a reserva.

## Experimente

Compatível com CPython 3.11–3.13, SQLite, Windows e Linux. Instale a partir do
checkout e execute o exemplo e os testes:

```sh
python -m pip install .
python -B example.py
python -B -m unittest discover -s tests -v
```

O exemplo usa um banco temporário e simula 16 bytes disponíveis. Com reserva de 4,
a tarefa de 12 cabe. A de 13 termina bloqueada sem executar a função.

```text
small completed 10
large blocked_memory None
```

## Uso

O import instalado continua sendo `orion_queue`. Use um banco local, privado e
exclusivo da fila.

```python
from orion_queue import ResourceQueue

q = ResourceQueue("jobs.sqlite3")
q.enqueue("batch_42", priority=5, estimated_bytes=64 * 1024**2)
resultado = q.run_next({"batch_42": lambda: sum(range(1000))})
print(q.get("batch_42")["state"], q.history("batch_42"))
```

Não há reserva de RAM oculta; a reserva padrão é zero. Defina `reserve_bytes`
conforme a aplicação ao chamar `run_next`. Números menores têm prioridade entre
tarefas elegíveis; tarefas antigas ganham um ponto por minuto para limitar starvation.
Uma tarefa bloqueada por memória permanece visível e pode passar por até cinco
verificações de admissão, com espera limitada entre elas. Não há worker em segundo
plano: o aplicativo precisa chamar `run_next` novamente. A função da tarefa não é
executada quando a admissão é bloqueada. Ao atingir o limite, `run_next` retorna
`failed` e registra o evento. Após erro de callback/telemetria, confira o estado
terminal e use um ID novo para uma nova submissão. Se um worker cair durante a
tarefa, siga a [recuperação manual](ARCHITECTURE.md#recovery).

No Linux, `MemAvailable` tem preferência. Se não existir, páginas livres são usadas
como fallback conservador, sem incluir cache recuperável. `free_bytes` e
`available_bytes` são distintos; `used_bytes` significa total menos disponível,
uma estimativa para admissão, não RSS de processo. No Windows, a biblioteca coleta
memória física disponível e uma estimativa de commit do sistema; não há aqui um
contador de páginas livres diretamente equivalente.

A coleta acontece imediatamente antes da admissão, não continuamente. Outros
programas, contêineres, código nativo e trabalho destacado podem consumir mais
memória depois da decisão. RAM é telemetria de admissão, não reserva nem limite
global. Use somente funções confiáveis que terminem o trabalho antes de retornar
ou lançar exceção. A fila não interrompe trabalho externo. IDs são armazenados
em texto claro; use identificadores sem significado.

A coordenação SQLite vale apenas para participantes cooperantes que usam o mesmo
banco local dedicado. O arquivo do banco é uma fronteira de confiança: quem pode
lê-lo ou escrevê-lo vê metadados ou pode contornar o protocolo. Tokens de custódia
impedem finalizações cooperantes obsoletas, não um escritor local hostil.

## Coleção de pesquisa

[Pesquisa de IA local, Runtime Contract Lab e avaliação de IA](research/README.pt-BR.md): notas bilíngues, exemplos determinísticos e regressões. Sem inferência real ou fontes privadas.

## Encerramento incerto

Quando um callback não consegue confirmar a parada do trabalho externo, ele
pode lançar `ExecutionUncertain`. A fila registra o evento e retém o slot da
geração mesmo após reabrir o banco. A reconciliação exige prova independente
de encerramento. A fila coordena um slot cooperativo com admissão por RAM.
CPU, GPU e supervisão de processos pertencem à aplicação.
