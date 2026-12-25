# ORION Resource Manager

[English](README.md) · [Arquitetura e recuperação](ARCHITECTURE.md) · [MIT](LICENSE)

Fila experimental para funções Python síncronas que disputam memória na mesma
máquina. Processos cooperantes compartilham um arquivo SQLite e uma única vaga.
Uma tarefa começa se a memória disponível cobrir a estimativa e a reserva.

## Experimente

Use CPython 3.13 com SQLite no Windows ou Linux. Na raiz do projeto, execute

```sh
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

Mantenha `orion_queue.py` e sua licença junto do seu projeto. Use um banco local,
privado e exclusivo da fila.

```python
from orion_queue import ResourceQueue

q = ResourceQueue("jobs.sqlite3")
q.enqueue("batch_42", priority=5, estimated_bytes=64 * 1024**2)
resultado = q.run_next({"batch_42": lambda: sum(range(1000))})
print(q.get("batch_42")["state"], q.history("batch_42"))
```

A reserva padrão é 2 GiB. Números menores têm prioridade entre as tarefas com função
disponível. O ID é permanente. Para repetir uma tarefa bloqueada ou com falha, use
um ID novo. O banco registra os IDs em texto claro. Use identificadores sem significado.

A leitura de memória acontece uma vez. Outros programas e contêineres podem alterar
a disponibilidade. Use somente funções confiáveis que terminem todo o trabalho
antes de retornar ou lançar exceção. Não há servidor, inferência, controle de GPU
ou limite global. Se o processo cair, siga a [recuperação manual](ARCHITECTURE.md#recovery).

## Coleção de pesquisa

[Pesquisa de IA local, SDK de runtime e avaliação de IA](research/README.pt-BR.md): notas bilíngues, exemplos determinísticos e regressões. Sem inferência real ou fontes privadas.
