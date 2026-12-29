# Contrato de execução

[English](ARCHITECTURE.md)

Um banco SQLite local é a fronteira de coordenação. Use um arquivo novo em
sistema de arquivos local para cada fila independente e mantenha-o protegido por
permissões. Qualquer participante com acesso de escrita pode contornar o
protocolo. O banco cresce com cada tarefa única; defina retenção, incluindo
backups e journals.

1. `enqueue` valida um ID opaco, prioridade inteira com sinal e estimativa em
   bytes, ambos limitados ao intervalo inteiro assinado de 64 bits do SQLite.
   Uma duplicata com os mesmos dados retorna `False`; dados diferentes para o
   mesmo ID geram `ValueError`.
2. `run_next` recebe um mapeamento de callbacks locais e inicia uma transação
   `BEGIN IMMEDIATE`. A fila considera apenas IDs presentes nesse mapeamento,
   ordena por prioridade efetiva e ordem de inserção, e melhora a prioridade de
   tarefas antigas em um ponto por minuto. Vaga ocupada ou ausência de tarefa
   correspondente retorna `None`. Identidade do dono, geração incrementada e
   estado em execução são confirmados juntos antes do callback começar.
3. Sem manter lock SQLite, uma amostra recente de memória física verifica a
   estimativa mais a reserva escolhida pelo aplicativo; a reserva padrão é zero.
   Linux prioriza `MemAvailable`; se o campo estiver ausente, usa
   `SC_AVPHYS_PAGES`, um fallback conservador que não contabiliza cache
   recuperável. Contadores malformados ou inconsistentes bloqueiam a admissão.
   Windows usa `GlobalMemoryStatusEx`, valida contadores físicos e de commit e
   informa total, disponível, uso estimado e memória comprometida; essa interface
   não fornece um valor separado de páginas livres. As medidas não incluem
   orçamentos de GPU e podem diferir dos limites de contêineres.
4. Exceção síncrona registra `failed` e é propagada. Uma leitura baixa registra
   `blocked_memory` sem executar o callback nem liberar a identidade da tarefa.
   Um `run_next` posterior pode tentar de novo após espera exponencial, por no
   máximo cinco verificações de admissão; a próxima passagem registra `failed`
   quando esse limite foi esgotado. Nenhum worker ou timer tenta novamente em
   segundo plano. Retorno normal registra `completed`. Cada finalização compara
   ID, dono e geração em uma transação. Um escritor obsoleto não pode liberar uma
   reivindicação mais recente. Tarefas em fila ou bloqueadas por memória podem
   ser canceladas com `q.cancel(id)`.

O ledger armazena tempos, ID, prioridade, estimativa, estado, eventos e o marcador
do dono atual. Código de callback, argumentos, resultados e mensagens de exceção
não são gravados. Use IDs opacos com 1–64 letras ASCII, dígitos, sublinhados ou
hífens. Callbacks devem concluir de forma síncrona, inclusive o tratamento de
erros. Um `Future` ou gerador retornado pode indicar trabalho adiado e mantém a
vaga ocupada. Um aplicativo que inicia trabalho em segundo plano silenciosamente
viola o contrato.

O arquivo do banco é uma fronteira de confiança local, não um sandbox. Quem pode
lê-lo vê IDs, horários e metadados de custódia; quem pode escrevê-lo pode
contornar a coordenação ou corromper o ledger. Token aleatório do dono e geração
evitam finalizações cooperantes obsoletas, mas não autenticam um escritor do banco
nem protegem contra substituição do arquivo. Use permissões do sistema, um arquivo
local dedicado e uma aplicação confiável. Locks do SQLite não reservam recursos
do sistema nem protegem contra não participantes. Todos os participantes devem
usar o mesmo arquivo local; sistemas de arquivos de rede e cópias independentes
estão fora do escopo suportado.

## Recuperação

Uma queda, interrupção ou falha no commit final pode deixar uma reivindicação
ativa. Timeout, PID ou socket desconectado não provam que a tarefa terminou.

1. Pause novas submissões e pare workers concorrentes pela aplicação.
2. Capture `identity = q.active_identity()` antes de verificar o encerramento.
   Se retornar None, não há reserva ativa para reconciliar. Verifique de forma
   independente que a tarefa identificada e todos os seus efeitos terminaram.
   Se houver dúvida, mantenha a custódia.
3. Só depois da verificação, chame
   `q.reconcile(identity.task_id, identity.generation, verified_stopped=True, identity=identity)`.
   Essa é uma declaração confiável do operador; a biblioteca não consegue
   verificá-la. Uma identidade alterada rejeita a ação. Não atualize a identidade
   registrada para reutilizar uma prova anterior. O ID antigo vira órfão no banco atual.
4. Inspecione o histórico e reconcilie efeitos colaterais antes de enviar um ID
   novo.

Pressão transitória de memória não é falha imediata: a fila mantém a tarefa em
`blocked_memory`, libera a vaga e permite verificações limitadas após espera.
`run_next` precisa ser chamado novamente; não existe repetição em segundo plano.
Ao esgotar as cinco verificações, o estado muda para `failed` e o histórico
registra o evento. `cancel` também pode encerrar uma tarefa ainda bloqueada.

## Release e rollback

Execute os comandos documentados de instalação, exemplo e testes em ambiente
limpo. O runtime usa apenas a biblioteca padrão do Python. A CI prepara runners
com actions `checkout` e `setup-python` fixadas por SHA; credenciais de
provedores não são usadas. Antes de atualizar, pare workers e faça backup do banco
fechado. Faça rollback do código somente com schema compatível. Restaurar um banco
antigo pode duplicar efeitos e exige reconciliação.
