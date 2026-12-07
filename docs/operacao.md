# Modo de operação

Modo: autonomo
Desde: 2026-12-01
Decidido por: usuario
Duelo: não
Dev externo: opencode (plano B: pi) — em tudo o que der para ir por harness externo, inclusive a fila do v1.8.1 (ordem do operador de 2026-11-26: "é para ir pelo harness ext como tudo o q der"). Nas tarefas #2264 e #2270, depois do desenho do arquiteto e dos testes do QA. Cursor (composer-2.5, sem fast) executa o restante do T1 na PR épica #2436, por ordem do operador de 2026-12-01 (velocidade; o opencode parava em pedidos de permissão), com o opencode só na documentação. Fora disso, o Cursor segue eventual: só em tarefa crítica (o PM propõe com justificativa escrita na issue; o operador confirma) ou quando o autor pedir. Todo patch de dev externo passa, antes do merge, por uma segunda opinião somente leitura de um harness diferente do que escreveu (hoje, em geral, o Hermes).
Harness por papel: todos os papéis (arquiteto, QA, devs, revisor, cyber, documentador e os demais) são agnósticos de harness e podem ir por opencode, Cursor, codex, agy, grok, pi, zero ou outro, à escolha do operador (ordem de 2026-11-26). Só o adversarial está combinado com o Hermes, para dar diversidade, e o operador pode mudar isso também. Quem audita ou revisa segue somente leitura.
Pausa: não

Este arquivo é a fonte do modo do projeto: uma sessão nova do PM lê **este** arquivo no `main`, não a memória. Só o operador muda o modo ("desliga o modo supervisionado") e só ele muda a linha `Dev externo`.

## Regras vigentes

- **Merge no modo autônomo**: o PM mescla somente com `merge-green --pm data-boar#<n>`, o modo de um wrapper do host que recusa quando falta uma condição (merge-commit; nunca `gh pr merge`, squash ou `--admin`, porque o squash apaga a ordem dos commits que mostra o TDD; nunca responder a confirmação do modo manual no lugar do operador). **Enquanto esse modo não estiver instalado, o PM não mescla**: entrega ao operador o comando `merge-green data-boar#<n>`. Com o modo instalado, o PM mescla só quando **todas** valem:
  1. PR do fluxo do time (nunca Dependabot ou PR de outro autor), pronta, com ID no plano e dentro do escopo aprovado;
  2. no SHA atual: `check-all.sh --enforced` com saída 0, pré-voo verde, estado `CLEAN` e CI verde, isto é, todos os checks do SHA concluídos sem falha, inclusive os marcados como só sinal;
  3. revisões do fluxo concluídas nesse SHA: revisor-senior com `pode-mesclar` ou `ressalvas`; cyber-senior com `sem-achados`, ou com `achados` e cada um corrigido ou com tarefa criada (`bloqueio` e `inconclusivo` não passam); segunda opinião somente leitura entregue, quando o patch vem de dev externo;
  4. todo achado e sugestão com destino (corrigido, tarefa criada ou descartado com motivo), e só o operador descarta um achado de segurança; nenhuma asserção, teste ou gate afrouxado;
  5. `Closes` só com prova dos critérios de aceitação.
- **Sempre o operador mescla**: PR que exige `Gate-Change-Approved-By` ou toca arquivo de gate (inclusive `scripts/check-all*`); `docs/operacao.md`, ADRs e regras de agentes; segurança, autenticação, dados, migração ou licenciamento; release ou tag; tarefa de risco alto; tema novo. No modo supervisionado, todo merge é do operador.
- **Na dúvida, não mesclar**: revisão `inconclusivo`, `bloqueio` ou ausente, achado contestado, condição que não dá para conferir ou três rodadas de correção. O PM avisa em todos os canais (`notify-fanout.sh`, Slack e push) com tipo, URL, uma linha, o que falta e o comando `merge-green data-boar#<n>`. Silêncio não é aprovação; o restante da fila segue.
- Todo merge feito pelo PM gera o evento `merge` na issue da tarefa, com a base da decisão, e só depois de confirmado que a PR está `MERGED`.
- **Push e abertura de PR não pedem "vai" nem confirmação** (ordem do operador, 2026-12-01: "NAO TEM DE ME PEDIR PORRA DE VAI <SHA>"). Trabalho mandado fazer é empurrado e aberto em PR pronta pelo PM, assim que o `check-all` deu saída 0 lida no SHA exato e o pré-voo ficou verde. Os portões de qualidade seguem; a pergunta ao operador não.
- **Uma PR épica por tema**, com `Closes #N` (uma palavra-chave por linha). `Refs` só quando fechar a issue for de fato impossível, com a linha "Why not Closes". Cada PR reroda o pipeline inteiro: agrupar o trabalho de um tema numa PR só.
- **Commits assinados (SSH)**, sem `Co-Authored-By` nem trailer de sessão de ferramenta (os hooks do repo recusam). `scripts/check-all.sh` verde, lido pela linha `CHECK_ALL_EXIT`, antes de qualquer push.
- **Arquivos de gate** (`.github/workflows/**`, `.github/actions/**`, `scripts/gate_*`, `.pre-commit-config.yaml`) só em PR dedicada, por último, e com o selo do operador. O fluxo está na skill `pedir-selo`: ensaio `attest-kombi <PR> -n` com o clone canônico limpo no branch da PR, comando colado na janela `selos:<repo>` do tmux sem Enter, aviso por todos os canais. O PM nunca roda o selo de verdade e **não faz push depois do pedido** (invalida o selo). O check `SSHSIG attestation when gated` só reavalia em abrir, sincronizar, reabrir ou mudar rótulo: depois do selo, um `gh run rerun` do workflow de atestação resolve, sem push.
- **NUNCA worktree, e nunca cópia ou clone do repositório** (ordem do operador, 19 e 24/nov/2026), em nenhuma pasta. Vale para o PM, subagentes, revisores e devs externos, inclusive o `--worktree`/`-w` de qualquer harness, e vence qualquer skill ou documento que mande o contrário. O trabalho é feito num **branch** no clone canônico (`git switch -c <branch>`); para trocar de branch, a árvore fica limpa antes (commit no branch). Um agente por branch. Antes de trocar o branch, confira que nenhum outro agente está usando o clone.
- **Consolidar e agregar**: antes de criar arquivo, branch ou PR, procurar o que já existe e estender. `/tmp` é memória: só temporário pequeno, apagado por quem criou.
- **Escrita no clone**: o PM tem escrita por ordem do operador (19/nov/2026), sob todas as regras deste arquivo. Nunca `reset --hard` nem descarte de trabalho alheio.
- **Novas funcionalidades nascem Enterprise** (regra pública do projeto); só descem de tier por decisão do operador, com validação.
- **Honestidade comercial**: evidência, não conclusão jurídica; nenhuma capacidade ou desempenho afirmado sem artefato. Este repositório é público: nenhum parceiro, cliente, preço, plano comercial ou vetor sob embargo entra em issue, PR, documento ou commit.
- **Corrigir o que está errado, não só deixar verde**: sem correção frágil, sem teste flaky, sem relaxar uma verificação para passar.
- **Nenhuma trava de hook impede git ou escrita de agente** (ordem do operador, 2026-12-01: "NUNCA MANDEI IMPEDIR GIT"). Cursor, opencode e Claude Code escrevem, commitam e empurram branch de tarefa neste clone, sob todas as regras acima (ADRs, rituais, um agente por branch, `check-all` com saída 0 lida, pré-voo, merge só por `merge-green`). O `guard-ops.py` está desligado por ordem do operador; ninguém o reativa nem cria trava nova. Se uma regra ou hook barrar o trabalho, o agente avisa o operador na hora, em vez de contornar.
- **Uma épica por trilha T, fluxo completo e merge pelo PM** (ordem do operador, 2026-12-01): cada trilha do plano (T1, T3, T8 e seguintes) vira uma PR épica, que passa por revisor-senior, cyber-senior, adversarial-senior, pré-voo no Buildbot e `check-all` no SHA exato. Pronta, o PM mescla com `merge-green --pm data-boar#<n>`, que confere as condições deste arquivo e recusa se faltar alguma (inclusive as de "Sempre o operador mescla", que o wrapper barra por conta própria). Sem merge-green que aceite, o comando vai ao operador.
- **Não tocar** em PRs de outros agentes ou autores.
- **Gates só ao publicar** (ordem do operador, 2026-12-02; `.cursor/rules/check-all-gate.mdc`, ADR-0080): `check-all.sh --enforced` e o pré-voo do Buildbot rodam **uma vez**, no SHA final, quando a PR está pronta para ir ao GitHub (`git push` ou `gh pr create`). **Commit local roda só os hooks do repo** (ruff, lint, guards de documentação e plano) e as checagens rápidas da fatia: nunca `check-all` nem pré-voo, nem em edição, nem em desenho, nem em plano. Brief de dev, QA e arquiteto não manda rodar `check-all`: o PM roda uma vez ao publicar. Sem exceção para PR só de documentação; por isso desenho e plano **não ganham PR própria**: viajam na PR épica da trilha.
- **Sem Postgres, Docker ou contêiner em workflow nem no `check-all`** (ordem do operador, 2026-12-02): o teste live (`DATA_BOAR_TEST_PG_URL`) roda no Maestro, no bump de versão, com PostgreSQL descartável (#2451).

## Documentos: quem responde o quê

| Documento | Responde |
| --- | --- |
| `docs/plans/PLANS_TODO.md` (com `PLANS_HUB.md` e `PLAN_*.md`) | Estratégia, situação dos planos e sequência oficial do backlog (inglês) |
| `docs/plano.md` | Tático e operacional: o que vem agora na versão corrente, em que ordem e com quem |
| `docs/operacao.md` (este) | Como agir: modo, pausa, autorizações e regras; sem estado de tarefas |
| `AGENTS.md` e `.cursor/rules/` | Contrato dos agentes, palavras de sessão e guardrails |
| GitHub | Estado vivo de issues, PRs e CI; vence os documentos |

## Skills por momento

| Momento | Skill |
| --- | --- |
| Abrir sessão, liberar tarefa, fechar rodada | `coordenar-fluxo` |
| Plano, visão e perguntas ao cliente | `planejar` |
| Dev externo | `operar-dev-externo` e `operar-opencode` |
| Segunda opinião somente leitura | `operar-hermes` |
| Revisão de código e de segurança | `revisar-pr`, `revisar-seguranca` |
| Selo de arquivos de gate | `pedir-selo` |
| Auditoria e acompanhamento | `auditar-projeto`, `acompanhar-projeto` |
| Registro das passagens | `registrar-evento` |

## Custo

Cada chamada ao modelo relê a sessão inteira: sessões curtas, uma rodada por vez, estado no GitHub e neste arquivo. Sem subagentes grandes; no máximo dois ao mesmo tempo.
