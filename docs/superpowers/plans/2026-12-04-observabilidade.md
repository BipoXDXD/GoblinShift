# GoblinShift — observabilidade: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. A execução paralela foi escolhida pelo usuário; aplique-a somente a áreas exclusivas e contratos congelados.

**Goal:** Entregar diagnóstico correlacionável de falha/lentidão, proteção do Collector, eventos obrigatórios do navegador e observação da CI na VPS.

**Architecture:** Preservar os eventos principais antes de qualquer redução auxiliar, validar observações do navegador na API e coletar metadados da CI pelo lado da VPS. Manter o Collector privado e os gates da CI independentes do envio analítico. Este índice coordena três planos de componente, cada um com tarefas verificáveis.

**Tech Stack:** Python 3.14, FastAPI/Pydantic, PostgreSQL/Alembic, React/TypeScript com Node 26, OpenTelemetry Collector/OpenObserve, imagem da aplicação e rede Docker existentes.

**Spec:** [Desenho da observabilidade](../specs/2026-12-04-observabilidade-design.md).

**Base técnica obrigatória:** [Observability Engineering — mapa de capítulos e páginas](../specs/2026-12-04-observabilidade-base-livro.md). A fonte fundamenta a abordagem, não concede autorização nem fixa os limites numéricos locais. Caps. 5–9 orientam eventos/análise, 11–12 os SLIs, 15–16 sampling/pipeline e 18–19 CI/frontend.

## Global Constraints

- Raiz exclusiva: `/Users/01bipo/Documents/Projetos/Python/GoblinShift`; toda escrita e todo artefato da tarefa ficam nela.
- Preservar trabalho existente, inclusive não rastreado, Git, hooks, manifests, lockfiles, assets, configurações, segredos, dados e evidências.
- Collector: `256M`, `0.25` CPU; limitador `180 MiB`, spike `40 MiB`, intervalo `1s`. Baseline antes de percentual de amostragem.
- Nenhum descarte deliberado/eviction de `main=true` SLO/alert causado pela redução. Não prometer perda zero durante falhas ou entrega exatamente uma vez.
- Navegador: eventos obrigatórios nas três etapas; corpo total `<=4096` bytes, esquema fechado, sessão/CSRF, cota independente, sem PII nem atributos livres.
- Download nativo: disponibilidade/início no cliente, transferência no servidor. Início não é sucesso nem prova de gravação em disco.
- CI: coleta na VPS do workflow `CI`, evento `push`, repositório esperado e `main`; Collector privado. Falhas analíticas não alteram conclusões ou gates obrigatórios.
- Python/Node e dependências seguem manifests e locks atuais. A orientação histórica de Node 24 não autoriza executar gates fora de `>=26.13.1 <27`.
- Antes de bootstrap/gates, aplicar `~/.codex/docs/TASK_CLEANUP.md`: medir livre/swap, estimar pico+folga e manter `livre - pico - folga > 140000000000` bytes. Conforme autorização posterior do usuário, suítes independentes podem rodar em paralelo com monitoramento de memória; bancos e volumes compartilhados continuam exigindo isolamento.
- Todos os subagentes autores, implementadores e revisores: `gpt-6.1-sol`, esforço `xhigh`, parâmetros reais e `fork_turns="none"` nos novos despachos. A seleção da conversa principal não é alterável pelas ferramentas disponíveis.
- Testes obrigatórios sem skips/bypass, no estado efetivamente integrado. Fonte local não impõe TDD; usar testes de resultado e erro adequados.
- Dados amostrados exigem probabilidade efetiva verificável e análise ponderada; não misturar contagem observada, estimativa e SLI principal. Ausência de evento cliente ou CI incompleta continua desconhecida.
- Esta entrega é documental. Nenhum bootstrap, implementação, commit, push, PR, merge ou alteração de produção foi executado na sua preparação.

## Review Focus

1. Filho auxiliar antes de um principal tardio: o principal continua íntegro e o SLI não muda; prova no plano Collector.
2. Corpo sem `Content-Length`, extras aninhados e canários privados: recusa limitada, sem eco em resposta/log/OTLP; prova no plano cliente/API.
3. Troca de sessão e polling repetido: eventos antigos não são atribuídos à nova pessoa e uma transição não gera volume por render; prova no plano cliente.
4. Download nativo e processamento aberto a meio: nenhuma inferência de conclusão/gravação ou duração total; prova no plano cliente e jornada correlacionada.
5. CI com reexecução, rate limit ou queda entre aceite e checkpoint: identidade estável, duplicatas reconhecíveis, backlog/falhas visíveis e gates intactos; prova no plano CI.

## Planos detalhados e entregas

| Plano | Entrega verificável | Dependência |
| --- | --- | --- |
| [Collector](2026-12-04-observabilidade-collector.md) | Limites seguros, harness pelo Collector real, baseline e decisão de redução comprovada | Preflight e configuração atual |
| [Navegador e API](2026-12-04-observabilidade-cliente.md) | Endpoint protegido, cota/migração, transporte e eventos obrigatórios, correlação de jornadas | Backend congela contrato antes de gerar tipos e integrar o frontend |
| [CI na VPS](2026-12-04-observabilidade-ci.md) | Coletor de metadados, checkpoint/outbox, OTLP interno e preparação de ativação | Envelope/logs e limites privados existentes; validação integrada após Collector |

O termo PR 2 designa o incremento Collector; PR 3 designa navegador/API e CI, conforme o handoff. São nomes de entregas previstas, não números de PRs criados. Preservar separação revisável dos componentes; publicar somente segundo a autorização vigente na execução.

## Funções e áreas exclusivas

Quatro implementadores, em ondas, e revisão independente posterior. Revisores não contam como implementadores. Há quatro vagas totais no runtime, incluindo o coordenador; no máximo três subagentes simultâneos.

| Papel | Responsabilidade | Área exclusiva de escrita futura |
| --- | --- | --- |
| Coordenador | Decisões, briefs, contratos, filas de recursos, integração, commits serializados, evidências e aceite final | Ledger/relatórios deste plano; arquivos compartilhados somente após transferência explícita |
| A — Collector | Limiter, harness, baseline, comparação e preservação de eventos/SLIs | `docker/otel-collector/`, testes `tests/openobserve/` e trecho pertinente do runbook |
| B — API/segurança | Endpoint, schema, sessão/CSRF/ownership, cota e migrações | Arquivos de API/identity/migrations e testes indicados no plano cliente; Nginx dessa rota |
| C — Navegador | Transporte, captura dos eventos obrigatórios e jornadas | `web/src/telemetry/`, pontos de instrumentação e testes web indicados no plano cliente |
| D — CI | Cliente GitHub, estado local, eventos CI, serviço privado e testes | Pacote CI dedicado e seus testes; alterações próprias no serviço de `deploy/coolify/app.json` |
| Revisor independente | Revisão de contrato e qualidade por tarefa e da integração final | Relatório de revisão; sem editar áreas dos autores |

Arquivos compartilhados: `src/goblinshift/platform/telemetry.py`, `pyproject.toml`, `.github/workflows/ci.yml`, OpenAPI e tipos gerados. O coordenador concede uma cessão por vez, registra quem escreve e integra após os autores pararem de editar esses alvos. Nenhum autor modifica a área de outro por conveniência.

Os quatro autores atuam no checkout original, em áreas exclusivas; não criar clones ou worktrees para este plano. O coordenador administra sozinho branch e índice Git; subagentes não fazem checkout, stage ou commit concorrentes. Essa adaptação atende ao pedido atual de trabalho na origem e à regra global de isolamento por área.

## Ordem, paralelismo e dependências

```mermaid
flowchart TD
  P[Preflight e contratos] --> A[Onda 1: A / Collector]
  P --> B[Onda 1: B / API]
  P --> D[Onda 1: D / CI]
  B --> F[Contrato API e migrações revisados]
  F --> C[Onda 2: C / navegador]
  A --> I[Integração e jornadas]
  C --> I
  D --> I
  I --> R[Revisão independente do estado final]
  R --> G[Gates completos e evidências]
```

Na onda 1, A e B podem avançar em código/testes leves enquanto D trabalha no pacote CI isolado. Os responsáveis coordenam recursos e cadência dos benchmarks; suítes independentes podem executar em paralelo com memória monitorada, sem escrita concorrente no mesmo banco ou volume. Quando B concluir e a revisão de seu contrato estiver limpa, C recebe o contrato e os tipos gerados, sem depender de leitura do plano inteiro.

As revisões das tarefas liberadas ocupam vagas depois de seus autores concluírem. Se uma correção for necessária, retomar o mesmo autor com `followup_task` e confirmar atividade. O coordenador não encerra uma execução autorizada enquanto houver trabalho independente útil ou subagentes indispensáveis pendentes.

## Task 0: preparar a execução sem alterar produto

**Dono:** coordenador. **Entrada:** este índice, desenho e planos de componente. **Saída:** snapshot, preflight, branch de execução, briefs e ledger com responsáveis.

- [ ] Ler `CONTINUACAO.md` pelo bloco mais recente, `docs/HANDOFF/retomada-goblinshift.md`, mapa do livro e instruções aplicáveis; conferir os manifests e a disponibilidade real dos recursos. Cada brief recebe somente a fundamentação pertinente, com capítulo/páginas e adaptações locais explícitas.
- [ ] Registrar raiz física, HEAD/base, branch, Git comum, worktrees/remotos, alterações rastreadas/não rastreadas, consumidores ativos e versão de Python/Node. Capturar manifesto dos arquivos locais antes de qualquer escrita.
- [ ] Medir `df -k .` e `sysctl vm.swapusage`; estimar pico e folga antes de bootstrap ou multiplicação de ambientes. Se não houver margem, avançar no trabalho leve permitido e replanejar recursos; não reduzir gates.
- [ ] Após liberar o preflight, preparar branch `codex/observabilidade-2026-12-04` no checkout original, se ainda não existir; preservar qualquer branch/alteração preexistente e registrar a decisão. Não começar implementação de produto na `main`.
- [ ] Criar ledger próprio sob `.superpowers/sdd/2026-12-04-observabilidade/` e uma tabela de cessão dos arquivos compartilhados. Todos os temporários, cache de tarefa e relatórios novos ficam ali ou no caminho interno indicado pelo componente.
- [ ] Executar a preparação prescrita de SDD: revisar `references/preflight.md`, registrar conflitos/rulings e extrair briefs por tarefa dos planos de componente. Adaptar o helper de workspace somente para manter os artefatos sob a raiz; nunca apagar evidências pela rotina genérica da skill.
- [ ] Conferir versões e lock antes de sincronizar dependências. Usar os scripts de setup existentes, caches internos e a instalação autorizada; não adotar Node 24 nem trocar locks para contornar ambiente.

**Conclusão:** snapshot íntegro, margem documentada, quatro áreas atribuídas, interfaces congeladas e nenhum efeito de produto confundido com preparação.

## Task 1: despachar e revisar as tarefas dos componentes

**Dono:** coordenador; implementadores A–D. **Consome:** briefs extraídos. **Produz:** entregas dos três planos, pareceres por tarefa e commits de escopo exato.

- [ ] Despachar A, B e D com `fork_turns="none"`, modelo/esforço fixados e brief contendo somente sua tarefa, restrições globais, interfaces e área permitida. Nenhum implementador cria seu próprio revisor.
- [ ] Cada autor implementa a tarefa atribuída, verifica resultado/erro, faz auto-revisão e registra comandos/saídas e manifesto do estado entregue. Testes planejados permanecem desmarcados até execução observada.
- [ ] Congelar os arquivos de uma entrega, receber a responsabilidade e criar pacote imutável de revisão com diff completo incluindo novos arquivos. O coordenador faz stage/commit somente dos caminhos entregues, preservando hooks e sem coautoria inventada.
- [ ] Despachar revisor diferente do autor com brief, relatório e pacote imutável. Exigir parecer de conformidade e qualidade; corrigir todos os achados materiais antes de admitir a tarefa. A ausência de imposição de TDD não dispensa testes de regressão quando necessários.
- [ ] Após B e seu contrato serem revisados, gerar OpenAPI/tipos sob cessão exclusiva; despachar C para transporte e instrumentação. Se o contrato mudar, regenerar e revisar antes de integrar consumidores.
- [ ] Registrar identidade dos autores/revisores, hashes/SHAs, achados e resolução no ledger. Manter autores em trabalho independente previsto enquanto outro gate/revisor ocupa recursos.

**Conclusão:** cada tarefa tem entrega imutável, revisão de contrato/qualidade limpa e evidências do estado correspondente. Paralelismo não substitui revisão nem validação da composição.

## Task 2: integrar os três componentes e verificar os cenários finais

**Dono:** coordenador, com cessões explícitas para os autores. **Entrada:** entregas revisadas. **Saída:** contrato integrado e provas das cinco classes de Review Focus.

- [ ] Conferir semântica e tipos entre o endpoint, mapper do navegador, atributos OTLP e consultas. Cliente não define campos SLO ou identidade; CI usa logs próprios, sem alterar os denominadores dos traces.
- [ ] Exercitar uma jornada de sucesso e uma de falha técnica por etapa, cancelamento/rejeição, abertura parcial do processamento, indisponibilidade analítica e início de download nativo correlacionado com transferência no servidor.
- [ ] Demonstrar o ciclo de análise do livro (cap. 8, pp. 138–143 / PDF 174–179): selecionar uma coorte lenta/falha e uma saudável, comparar por versão/receita/etapa/código permitidos, refinar a hipótese e inspecionar Run/links autorizados. Fixtures devem permitir localizar espera de fila, transferência ou processamento sem ler conteúdo privado; correlação não é prova automática de causa.
- [ ] Nos ensaios de perda, manter as operações servidor iguais e variar os eventos cliente recebidos; relatório deve declarar cobertura desconhecida, não melhora de sucesso ou cancelamento presumido. `observation_ended` é diferente de `canceled`. A CI distingue tempo visível de tentativa/job e não afirma DAG ou trace nativo a partir de logs correlacionados.
- [ ] Conferir na mesma composição: main tardio preservado, bytes sem Content-Length limitados, troca de sessão sem vazamento e CI com retentativa/queda de exportação. Usar os casos e comandos exatos dos planos de componente.
- [ ] Incluir o volume novo de observações cliente e logs CI na verificação de capacidade da composição. Repetir os cenários de baseline invalidados por esse acréscimo, preservando IDs/SLIs e o orçamento agregado de serviços; não reutilizar uma medição anterior como prova da carga nova.
- [ ] Conferir migrations com upgrade incremental e schema final, AuthMatrix, OpenAPI/tipos, fitness e SLIs/alertas. Não aceitar mock como prova de efeito que dependa de PostgreSQL, Nginx, Collector ou OpenObserve reais.
- [ ] Solicitar revisão independente de toda a composição, incluindo falhas e segurança, no HEAD/base final. Resolver achados e revalidar evidências invalidadas por mudanças.

**Conclusão:** comportamento integrado demonstra o objetivo do desenho, e as evidências apontam ao mesmo estado de código.

**Subtarefa de capacidade integrada (I1).** O coordenador cede a B um ensaio adicional em `tests/ci_telemetry/test_composition_capacity.py`, com apoio de A sobre o harness e revisão independente por R. Manter os dez cenários T3 intactos. Comparar três pares seriais de controle/composição, com os mesmos 1.200 eventos principais e auxiliares SQL em 60 s. Na composição, acrescentar 3.600 observações cliente (três etapas por operação; envelope de 40 contas × 30 lotes/minuto × três eventos) e backlog de 4.096 logs CI, em 128 lotes de 32 durante até 30 s. Usar emissores/serializadores reais e declarar os limites de qualquer transporte sintético, sem apresentar esse envelope como taxa observada em produção. Separar oferta de drenagem, reconciliar IDs/links/SLIs e medir os recursos e erros nos limites vigentes. Ausência de evidência ou perda sem causa mantém o aceite inconclusivo; não autoriza redução auxiliar. Execução e revisão permanecem pendentes até os respectivos recibos.

## Task 3: gates, entrega e eventual publicação autorizada

**Dono:** coordenador. **Saída:** evidências, estado de implementação e roteiro de ativação revisável.

- [ ] Executar `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy --no-incremental` e `uv run lint-imports` no ambiente admitido.
- [ ] Executar os seletores completos de pytest de `.github/workflows/ci.yml` e os gates específicos dos componentes, com `--fail-on-skip`, sem suítes concorrentes no mesmo banco. Os comandos integrais atuais do workflow são a fonte proprietária; registrar os seletores efetivamente usados.
- [ ] Em `web/`, executar `npm run generate:api` e conferir tipos versionados atualizados, `npm run typecheck`, `npm run lint`, `npm run format:check`, `npm test`, `npm run knip`, `npm run type-coverage`, `npm run build`, `npm run budget` e `npm run provenance`, mais as jornadas e verificações de skips obrigatórias da CI.
- [ ] Validar workflows com `scripts/ci-zizmor.sh` quando houver alteração pertinente, mantendo seu venv/cache/temporários próprios dentro da raiz e após preflight. Executar os demais jobs obrigatórios definidos pela CI/proteção vigente.
- [ ] Antes de qualquer merge autorizado, revalidar HEAD/base, revisor independente, gates completos e proteções reais. A autorização permanente de merge não exige nova confirmação genérica, mas não amplia permissão para implantação ou efeitos específicos externos.
- [ ] Produzir o diff/configuração/roteiro de ativação na VPS e pedir somente a autorização específica de produção exigida pelo handoff, após tudo estar revisável. Respeitar backup `00:00–01:00` BRT e aceitação de domingo `07:00–09:00` UTC.
- [ ] Se publicação fizer parte da autorização então vigente, acompanhar CI/release/jornadas até resultados efetivos no SHA publicado. Caso contrário, registrar exatamente o que está pronto e o que depende da ativação.
- [ ] Na publicação autorizada, responder às perguntas do cap. 9, pp. 153–154 / PDF 189–190: a versão faz o esperado, como se compara à anterior e quais anomalias/coortes surgiram? Registrar janelas, consultas, denominadores e dados faltantes; testes locais não são substituto dessa evidência, e o livro não autoriza o deploy por si.

**Conclusão:** nenhum resultado de produção ou de gate é inferido de uma chamada aceita, teste planejado, revisão estática ou SHA anterior.

## Task 4: preservar evidências e fechar recursos próprios

- [ ] Registrar commits/HEAD/base, autores/revisores, comandos/resultados, checks/CI e, se houver, merge e publicação. Registrar parâmetros medidos da amostragem ou a decisão de conservar 100%.
- [ ] Aplicar `TASK_CLEANUP.md` depois do checkpoint seguro: identificar gerados exclusivos/reconstruíveis, conferir consumidores/handles e limpar somente os comprovadamente liberados. Preservar código, Git, fontes locais, configurações, segredos, dados e evidências.
- [ ] Registrar retenções com caminho, consumidor, dono e condição de liberação; medir espaço/swap depois e comparar estado de Git/manifests/lockfiles e manifesto local com o inicial.
- [ ] Atualizar continuidade com resultados reais, riscos e pendências. Não apagar o ledger ou recibos únicos pela etapa genérica de encerramento da skill.

## Registro desta preparação documental

Em 04/12, a preparação constatou HEAD `4471694f84f8f07ed85f786f2180b8831bd1eba5`; os documentos novos ainda não representam comportamento implementado ou testado. Os testes, migrações, benchmarks e comandos acima são etapas futuras. O usuário depois indicou o PDF como base e os planos foram fundamentados com capítulos/páginas verificadas. A revisão e o encerramento da versão corrente ficam em `docs/superpowers/reviews/2026-12-04-observabilidade-livro.md` e `2026-12-04-observabilidade-livro-verificacao.md`. Os pareceres anteriores `2026-12-04-observabilidade-planos.md`, `2026-12-04-observabilidade-verificacao.md` e o builder-check continuam evidência histórica limitada aos hashes neles declarados, sem aprovar automaticamente esta revisão.
