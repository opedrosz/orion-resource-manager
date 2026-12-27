# Pesquisa ORION — IA local, Runtime Contract Lab e avaliação

[English](README.md) · [Biblioteca](../README.pt-BR.md) · [Projeto complementar](https://github.com/opedrosz/auto-failover)

Esta coleção transforma lições de experimentos do ORION Genesis em exemplos pequenos e reproduzíveis de forma independente. Não distribui a aplicação privada, pesos, adaptadores operacionais nem logs privados. Os exemplos foram criados para esta coleção pública; a fila já existente é a biblioteca pública real. A licença MIT se aplica aos arquivos. Não foi importado código ou peso de terceiros.

## 1. Pesquisa de IA local — admissão e ciclo de vida

Em hardware restrito, separar escalonamento de inferência permite operar sem modelo residente em repouso. Carregamento, geração, descarregamento e liberação confirmada são estados distintos. A fila SQLite pública oferece uma vaga cooperativa e estimativa de admissão, não um limite de RAM do sistema. Além dos pesos, cache KV, contexto, buffers de lote, projetores visuais e overhead do backend afetam o consumo. Uma medição isolada não comprova descarregamento: compare memória antes da carga, pico e estado após a saída.

Execute na raiz com CPython e biblioteca padrão:

```sh
python -B research_matrix.py
python -B -m unittest discover -s tests -v
```

O experimento usa a fila pública real com entradas determinísticas em bytes; cada linha utiliza um banco temporário.

| Disponível | Estimativa | Reserva | Estado | Chamadas |
|---:|---:|---:|---|---:|
| 16 | 12 | 4 | completed | 1 |
| 16 | 13 | 4 | blocked_memory | 0 |
| 3 | 0 | 4 | blocked_memory | 0 |
| 16 | 0 | 4 | completed | 1 |
| 0, depois 32 | 1 | 0 | blocked_memory → completed | 1 |

As cinco vagas terminam livres. São casos sintéticos de fronteira, não RAM
medida, latência da decisão, throughput, qualidade de modelo ou prova de
exclusividade global. Processos cooperantes precisam compartilhar o banco; um
subprocesso destacado pode sobreviver à função. Em pesquisas futuras, fixe
máquina e versão do runtime, repita ensaios, verifique árvore de processos e
listeners encerrados e reporte mediana, latência de cauda, falhas e cancelamentos.
Presença do arquivo não comprova capacidade.
Para medir latência de decisão, use `perf_counter_ns()` em chamadas repetidas
de `run_next`, separe setup da fila do intervalo de decisão, declare contenção e
fonte de telemetria e publique amostras brutas ou digest com mediana/p95. Esta
matriz sintética não afirma valores de latência.

## 2. Runtime Contract Lab — fixture HTTP sintética

A fixture separa uma proposta sintética, um grant de uso único em memória e a
verificação de um resultado determinístico. Rejeita requisições obsoletas ou
replay; trata-se de um contrato executável de teste, não autorização de produção.
Loopback não equivale a sandbox.

```sh
python -B contract_lab.py
python -B -m unittest discover -s tests -p test_contract_lab.py -v
```

A fixture usa somente IPv4 loopback em porta efêmera e gera token bearer não
persistente. `GET /v1/models` retorna o único modelo sintético.
`POST /v1/chat/completions` aceita exatamente `application/json`, corpo limitado
e um dos cenários:

| Cenário | Campos necessários | Comportamento |
|---|---|---|
| `stream` | `model` | Retorna delta SSE fixa e terminal `[DONE]` |
| `propose` | `request_id`, `generation`, objeto `payload` | Retorna proposta fixa `sum` e grant em memória |
| `result` | `grant`, `request_id`, `generation`, `payload` correspondentes e `tool_result` fixo | Aceita o resultado uma vez e consome o grant |

Grants são vinculados ao ID da requisição, geração e digest SHA-256 canônico do
payload proposto. Um par request/generation não pode ser proposto duas vezes.
Grants ausentes, obsoletos, com payload incompatível ou já consumidos são
rejeitados. Chaves JSON duplicadas, `NaN` não padrão, framing inválido, corpo
grande demais e Content-Type inesperado são rejeitados. Sockets aceitos têm
timeout finito de leitura; o encerramento do contexto fecha o listener e aguarda
a thread do servidor dentro de um limite finito. Testes exercitam requisições
parciais, desconexão do cliente, inicialização/encerramento repetidos e liberação
efetiva da porta.

A resposta é fixa, não gerada por IA. Não executa ferramentas, não consulta o
ambiente do usuário nem aciona provedores. **Não é SDK ou servidor de segurança
de produção**, nem parser SSE genérico. Não a exponha.

Saída esperada: anonymous 401; authenticated 200; stream fixture. Terminal ausente ou dados posteriores significam falha de contrato, não inferência concluída.

## 3. Avaliação de IA — níveis de evidência

| Nível | Pergunta | Evidência | Não comprova |
|---|---|---|---|
| Unitário determinístico | A decisão está correta? | Entradas explícitas, saídas esperadas, casos negativos | Capacidade do modelo |
| Transporte sintético | Cliente e servidor concordam? | HTTP local, limites, terminais | Compatibilidade real |
| Mock nativo | O aplicativo aplica o contrato? | IPC, ACL e custódia reais, provider simulado | Qualidade de modelo |
| Live controlado | Runtime qualificado funciona? | Versões, recursos, saída e encerramento | Generalização |
| Cognitivo | Modelo resolve a tarefa? | Prompts reservados, votação cega, repetição e amostragem declarada | Autorização de segurança |

O schema do ledger está em
[`evidence-ledger.schema.json`](evidence-ledger.schema.json). Cada registro
inclui experimento, commit completo, ambiente, configuração, tipo de teste,
resultado esperado e observado, estado PASS/FAIL/PARTIAL/BLOCKED, limitações e
referência à evidência. O registro das execuções locais está em
[`evidence-ledger.jsonl`](evidence-ledger.jsonl); ele separa a árvore não
commitada testada do commit-base e registra verificações bloqueadas
explicitamente. Registre tentativas inconclusivas e separe conformidade técnica
de qualidade cognitiva. Testes de infraestrutura não avaliam modelos.

### Proveniência histórica e limitações

Relatos internos de dezembro de 2026 e snapshots selecionados do Core inspiraram descoberta autenticada, ciclo de vida sob demanda, vaga exclusiva cooperativa, cancelamento versus encerramento e regressão sintética. Relatório Windows fornecido pelo fundador registrou 44 testes de Gateway e 7 de lifecycle/CLI aprovados, além de sessão autenticada exclusivamente simulada. São relatos históricos, não reproduzidos independentemente neste repositório; logs privados e código original foram omitidos. O laboratório é novo, não uma exportação daqueles testes. Suas afirmações se restringem ao que pode ser reexecutado aqui.

## Contribuição

Comece por reprodução determinística mínima, declare resultado esperado, dependências, casos negativos e limpeza. Nunca anexe credenciais, arquivos de modelo, dados pessoais ou logs privados. Integração nativa e live estão fora do escopo. Pesquisa não promove experimentos à operação.
