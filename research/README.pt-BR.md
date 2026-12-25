# Pesquisa ORION — IA local, SDK de runtime e avaliação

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

As quatro vagas terminam livres. São casos sintéticos de fronteira, não RAM medida, throughput, qualidade de modelo ou prova de exclusividade global. Processos cooperantes precisam compartilhar o banco; um subprocesso destacado pode sobreviver à função. Em pesquisas futuras, fixe máquina e versão do runtime, repita ensaios, verifique árvore de processos e listeners encerrados e reporte mediana, latência de cauda, falhas e cancelamentos. Presença do arquivo não comprova capacidade.

## 2. SDK de runtime — laboratório de contrato HTTP

A proposta de arquitetura separa modelo (propõe), autoridade determinística (valida e autoriza), executor (recebe apenas entradas estruturadas autorizadas) e verificação dos resultados. Catálogo autenticado, perfil qualificado e autorização explícita são gates diferentes. Um runtime pode estar presente e não qualificado, ou estar globalmente desabilitado. Loopback não equivale a sandbox.

```sh
python -B contract_lab.py
python -B -m unittest discover -s tests -p test_contract_lab.py -v
```

A fixture HTTP usa IPv4 loopback e porta efêmera, com credencial gerada e não persistida. Exercita descoberta, credenciais inválidas, origem e host, ID incorreto, corpo limitado, proposta estruturada de ferramenta, resultado sintético correspondente e terminal em formato SSE. A resposta é fixa, não gerada por IA. Não executa ferramentas, não consulta ambiente do usuário nem aciona provedores. **Não é SDK compatível integralmente com OpenAI**, servidor de segurança de produção ou parser SSE genérico. Integrações reais requerem testes adicionais de framing, cancelamento, retentativas, supervisão e autenticação. Os clientes da fixture são controlados; não a exponha.

Saída esperada: anonymous 401; authenticated 200; stream fixture. Terminal ausente ou dados posteriores significam falha de contrato, não inferência concluída.

## 3. Avaliação de IA — níveis de evidência

| Nível | Pergunta | Evidência | Não comprova |
|---|---|---|---|
| Unitário determinístico | A decisão está correta? | Entradas explícitas, saídas esperadas, casos negativos | Capacidade do modelo |
| Transporte sintético | Cliente e servidor concordam? | HTTP local, limites, terminais | Compatibilidade real |
| Mock nativo | O aplicativo aplica o contrato? | IPC, ACL e custódia reais, provider simulado | Qualidade de modelo |
| Live controlado | Runtime qualificado funciona? | Versões, recursos, saída e encerramento | Generalização |
| Cognitivo | Modelo resolve a tarefa? | Prompts reservados, votação cega, repetição e amostragem declarada | Autorização de segurança |

Um ledger deve registrar escopo, identidade da fixture, runtime/modelo/versão quando aplicável, esperado e observado, digest das evidências, prazo e falhas. Registre também casos inconclusivos. Separe conformidade técnica de qualidade cognitiva. Não use a fixture como benchmark de modelo.

### Proveniência histórica e limitações

Relatos internos de dezembro de 2026 e snapshots selecionados do Core inspiraram descoberta autenticada, ciclo de vida sob demanda, vaga exclusiva cooperativa, cancelamento versus encerramento e regressão sintética. Relatório Windows fornecido pelo fundador registrou 44 testes de Gateway e 7 de lifecycle/CLI aprovados, além de sessão autenticada exclusivamente simulada. São relatos históricos, não reproduzidos independentemente neste repositório; logs privados e código original foram omitidos. O laboratório é novo, não uma exportação daqueles testes. Suas afirmações se restringem ao que pode ser reexecutado aqui.

## Contribuição

Comece por reprodução determinística mínima, declare resultado esperado, dependências, casos negativos e limpeza. Nunca anexe credenciais, arquivos de modelo, dados pessoais ou logs privados. Integração nativa e live estão fora do escopo. Pesquisa não promove experimentos à operação.
