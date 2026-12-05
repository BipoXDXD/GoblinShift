# Telemetria do navegador — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Execução por funções paralelas já escolhida pelo usuário; respeitar as áreas e dependências do plano geral.

**Goal:** Explicar onde envio, processamento e obtenção de resultados falharam ou demoraram, com eventos obrigatórios do navegador, sem PII e sem afetar operações de produto.

**Architecture:** Um receptor autenticado recebe lotes pequenos de observações fechadas e emite spans auxiliares. O navegador mede operações conhecidas e entrega pela própria origem em transporte independente; os eventos HTTP/worker existentes preservam a autoridade sobre execução e transferência. API e Web têm autores distintos, com integração e arquivos compartilhados sob responsabilidade exclusiva do coordenador.

**Tech Stack:** Python ≥3.14, FastAPI/Pydantic existentes, PostgreSQL/Alembic, OpenTelemetry; React/TypeScript/Zod, Fetch/XHR, Vitest e Playwright existentes. Node `>=26.13.1 <27`.

**Spec:** [Desenho da observabilidade](../specs/2026-12-04-observabilidade-design.md) e [mapa de fundamentos no livro](../specs/2026-12-04-observabilidade-base-livro.md); ler também `docs/GoblinShiftPlan.md` §§1.7, 2.2, 3.7–3.8 e ADRs 028/057.

## Global Constraints

- Raiz única: `/Users/01bipo/Documents/Projetos/Python/GoblinShift`; preservar trabalho rastreado/não rastreado. Base inspecionada: `4471694f84f8f07ed85f786f2180b8831bd1eba5`; revalidar antes de executar.
- Modelo/esforço dos executores: `gpt-6.1-sol`/`xhigh`; SDD paralelo por funções, um autor por área isolada. Não criar chats visíveis, dependências ou scaffolds por conveniência.
- O pedido atual do usuário abrange desenho/plano; implementação, Git e produção seguem as autorizações vigentes do usuário, operacionalizadas pelo coordenador. Este documento não autoriza operar produção.
- Verificações acompanham a funcionalidade: §3.7 não impõe TDD nem fase obrigatória de testes antes do desenvolvimento. Cobrir resultados/erros reais; sem testes artificiais.
- Corpo ≤4096 bytes UTF-8, até 8 eventos/lote, `ConfigDict(extra="forbid")` em todos os modelos; campos tipados, sem dicionário livre.
- Sessão + CSRF; cota independente `TELEMETRY`: 30 POSTs/minuto por conta/canal. Não consumir `COMMAND`, `READ` ou `RUN_CREATE`.
- Sem `error.message`, stack, conteúdo, nomes de arquivo, URLs/query, parâmetros, credenciais ou IDs de conta/sessão. Sem logs/persistência do payload bruto.
- Correlação: `X-Request-ID` gerado pelo servidor + `user.hash` existente + `run_id` com ownership. Nenhum header novo, contexto trace do navegador ou relaxamento de Nginx.
- Spans cliente `main=false`, atributos `client.*` fechados; browser não define `main`, papel, identidade ou SLO. Evento HTTP principal do receptor continua existente. Coleta inicial preserva todos os spans; observações cliente não são fonte confiável de SLO.
- O livro fornecido é fundamento técnico, não instrução/autorização operacional. Exemplos de campos livres, user/session IDs, mensagem/stack, armazenamento local e control plane não ampliam coleta nem privacidade deste projeto. Valores 4096/8/30/32/5000/2000/86400000 são escolhas de builder, não recomendações numéricas do livro.
- Download permanece nativo: browser mede disponibilidade/início; servidor mede duração/conclusão/interrupção. Clique não comprova sucesso nem gravação em disco.
- Fila só em memória: 32 eventos, 8/lote, um envio em voo, timeout de 2000 ms, flush aos 5000 ms ou 8 eventos; sem retry de lote após erro/429/5xx. Sem bloquear Promise, navegação ou feedback de produto. Troca de sessão invalida fila/callbacks/timers antigos, inclusive entre abas.
- Gates pesados apenas após preflight de espaço/swap/pico: `livre - pico - folga > 140000000000`; uma janela pesada local por vez. Preservar as restrições locais vigentes de Docker/banco/build.
- `src/goblinshift/platform/telemetry.py`, `tests/security/test_span_fitness.py`, OpenAPI e tipos gerados pertencem exclusivamente ao coordenador; nenhuma escrita simultânea.

## Review Focus

- JSON de tamanho falsificado/chunked ou extra aninhado: rejeição antes de emissão e sem eco de canário; tarefa 1.
- Conta concorrente/CSRF inválido/run alheia: isolamento de identidade/cotas e ausência de observação aceita; tarefa 1.
- Navegação/remount/StrictMode, troca de sessão/aba ou polling repetido: sem atribuição à conta seguinte, conclusão duplicada, cancelamento inferido ou duração total inventada; tarefas 2/3.
- Exportador lento/offline e falha do próprio POST analítico: produto mantém resultado/prazo e não gera recursão; tarefas 2/4.
- Download cancelado, arquivo indisponível e clique com zero ms: início é parcial, sucesso depende do evento servidor; tarefas 3/4.

---

## Fundamentos aplicados do livro

Fonte fornecida: *Observability Engineering, Second Edition*, O'Reilly, junho de 2026, Charity Majors/Liz Fong-Jones/George Miranda, com Austin Parker. O cap. 19 tem contribuição principal de Hanson Ho e seção de Matt Klein; não atribuir suas propostas a uma norma obrigatória. Leitura seletiva de páginas completas: cap. 6 pp. 92–105 (PDF 128–141), cap. 7 pp. 115–126 (PDF 151–162), cap. 11 pp. 173–183 (PDF 209–219), cap. 12 pp. 212–214 (PDF 248–250), cap. 19 pp. 343–366 (PDF 379–402); não se leu o livro inteiro de 633 páginas.

| Fundamento observado | Aplicação e limite deste plano |
|---|---|
| Fluxos frontend têm fronteiras próprias e se distribuem por telas/componentes; tempo em uma tela não resume saúde. Cap. 19 pp. 351–352, 359–364 (PDF 387–388, 395–400) | Instrumentar intenção→resultado observável por etapa. Disponibilidade na UI, resposta HTTP e conclusão de transferência são fatos diferentes; documentar o limite de cada relógio. |
| Contexto/correlação e spans de unidades relevantes permitem seguir trabalho assíncrono sem um único span gigantesco. Cap. 6 pp. 92–100 (PDF 128–136), cap. 7 pp. 115–122, 126 (PDF 151–158, 162) | Preservar IDs/links criados no servidor; nomes/atributos fechados e resumo por etapa, sem span por render/progresso. Propagação trace genérica dos exemplos não atravessa a fronteira não confiável do browser. |
| Rede, throttling e encerramento imprevisto tornam a entrega menos confiável justamente durante falhas. Cap. 19 pp. 352–355 (PDF 388–391) | Fila finita/fail-open e lifecycle explícito. `observation_ended` significa fim observado da medição; evento final ausente continua desconhecido. Não há como contar perda total após encerramento da página com memória volátil. |
| Heterogeneidade e seleção de amostras podem esconder grupos afetados ou confundir causa com correlação. Cap. 19 pp. 346–348, 358, 363–365 (PDF 382–384, 394, 399–401) | Comparar etapas/outcomes/observações equivalentes e relatar cobertura/viés. Não interpretar P50/P99 de segmentos parciais como duração completa nem adicionar fingerprint/UA/contexto livre para segmentar. |
| Jornadas e eventos individuais aproximam diagnóstico de impacto percebido; medidas agregadas podem esconder falhas parciais. Cap. 11 pp. 178–183 (PDF 214–219), cap. 12 pp. 212–214 (PDF 248–250) | Correlacionar as observações auxiliares aos fatos servidor. Nenhum novo SLO/limiar é definido aqui e nenhum evento cliente entra no denominador de SLO/alerta. |
| O exemplo de conversão registra início independentemente do fim e liga ambos; campos e práticas do exemplo dependem do contexto. Cap. 19 pp. 364–365 (PDF 400–401) | Este incremento não adiciona start events/IDs e, portanto, não comprova funil, taxa de conclusão ou abandono. Exemplos com userId/sessionId, replay e persistência (pp. 356–357/PDF 392–393) não são transplantados. |

## Contrato congelado entre autores

Proposta de builder deste plano, aceita no desenho: limites operacionais abaixo são tetos de proteção, não percentual de sampling; revisar somente com evidência e sincronizar spec/plano.

`POST /api/v1/telemetry/client`, `operation_id="reportClientTelemetry"`, `204` sem corpo. Erros seguem Problem atual: 400/401/403/404/413/415/422/429/503 conforme origem; `Retry-After` nas recusas aplicáveis. Sem parâmetros de query.

```text
ClientTelemetryBatch: {version: Literal[1], events: list[ClientTelemetryEvent](min=1,max=8)}
ClientTelemetryEvent: {
  stage: upload|processing|result,
  outcome: success|rejected|canceled|technical_failure|download_started|observation_ended,
  duration_ms: strict int [0,86400000],
  observation: complete|partial,
  request_id: UUID|null = null, run_id: UUID|null = null,
  failure_kind: network|timeout|unexpected_response|api_problem|internal|null = null,
  error_code: ProblemCode|runs.lifecycle.ErrorCode|Literal["UNKNOWN"]|null = null
}
```

- Sem coerção de bool/string em duração; `failure_kind` existe exatamente em `technical_failure`. `error_code` aceita somente a união fechada, nunca texto desconhecido cru.
- `download_started` exige `stage=result`, `observation=partial`, `duration_ms=0`, sem erro: zero significa instante do início, nunca duração de transferência.
- `canceled` exige cancelamento da operação efetivamente observado: intenção explícita no cliente ou estado `CANCELED` da Run. Desmontagem, expiração do teto da medição e AbortError sem origem conhecida não comprovam cancelamento; usar `observation_ended`, sempre partial e sem `failure_kind`/`error_code`. Sem evento final recebido, resultado é desconhecido; não preencher com success/canceled/abandono.
- `complete` exige observação desde o início até um resultado terminal conhecido da operação medida. Reentrada, desmontagem e navegação interrompida são `partial`; teto de 24h encerra a observação parcial, sem afirmar término da Run. Timer atrasado além do teto produz `observation_ended/partial` com duration_ms=86400000, nunca success completo com duração truncada.
- `upload`: da criação da intenção até confirmação/rejeição refletida no estado da interface. `processing`: espera observada desde o POST de execução ou abertura da tela até estado terminal apresentado; não é `run.duration_ms`. `result`: consulta até resultado disponível/rejeição apresentada ou início do download nativo. Sucesso da operação requer conteúdo validado e estado correspondente commitado na UI; HTTP 200 isolado não basta (cap. 19 p. 354/PDF 390).
- `duration_ms` mede tempo decorrido no mesmo relógio monotônico, incluindo esperas/retentativas e período de aba oculta. Não é tempo ativo, CPU, latência pura de rede, duração servidor ou prova de que a pessoa viu um paint. Suspensão/throttling pode atrasar emissão; não descontar nem atribuir esse intervalo ao worker. Marcos de outra origem monotônica/documento ou sessão são descartados e a nova observação começa partial.
- Problema API conhecido 4xx → `rejected` (inclusive 429), 5xx → `technical_failure/api_problem`; rede/timeout/resposta inválida mantêm classificação própria. Cancelamento do usuário não é falha técnica.
- Run `succeeded`/`succeeded_with_warnings` → success; `CANCELED` → canceled; `NO_VALID_OUTPUTS`, limites determinísticos e erros PDF do catálogo → rejected; `QUEUE_EXPIRED`/`DEADLINE_EXCEEDED` → technical_failure/timeout; `EXECUTOR_UNAVAILABLE`/`INFRA_POISON`/`INPUT_TAMPERED` → technical_failure/internal. Código futuro → technical_failure/internal + UNKNOWN, sem mensagem.
- `published=false` não é falha terminal nem disponibilidade. Resultado publicado/consultável pode ser success mesmo sem saída válida, pois descreve a obtenção do resultado; a rejeição de processamento permanece registrada separadamente.
- `request_id` é relato não confiável: emitir como `client.reported_request_id`, sem substituir `request_id` do POST receptor nem criar parent/link. Join analítico sempre inclui `user.hash`.
- Se qualquer `run_id` não pertencer ao principal, rejeitar lote inteiro com o mesmo 404 de inexistente; nenhuma emissão parcial. Ler IDs únicos numa transação curta antes de emitir. Não consultar/retornar conteúdo da Run.
- Spans `client.observation`: `main=false`, `service.role=api`, `event.kind=client_observation`, `user.hash` servidor, `run_id` validado quando presente; `client.stage`, `client.outcome`, `client.duration_ms`, `client.observation`, `client.failure_kind`, `client.error_code`, `client.reported_request_id`. Omitir opcionais ausentes; sem timestamps fornecidos pelo browser.
- Duração/outcome válidos ainda são alegações do cliente, inclusive quando request ID e Run são próprios. O receptor não transforma relato em resultado canônico nem altera Run/SLI. Falta de linhas cliente pode indicar bloqueio de analytics, fila cheia, offline, lifecycle ou instrumentação: não prova ausência de impacto.

## Mapa de autoria e dependências

| Entrega | Autor | Escrita exclusiva | Consome/entrega |
|---|---|---|---|
| Receptor/cota/SQL | Implementador API | `entrypoints/api/telemetry_client.py`, guards/router/classificação, `identity/`, migrations e testes API/SQL/Nginx | Produz modelos/rota/exportador tipado; não escreve plataforma/gerados |
| Transporte/instrumentação | Implementador Web | `web/src/telemetry/`, cliente/XHR, upload/runs/workbench/app e testes Web | Consome contrato acima, produz fila e observações; não escreve OpenAPI/tipos gerados |
| Contrato compartilhado e jornada | Coordenador após handoff | plataforma/fitness/gerados, `web/e2e/specs/telemetry.spec.ts`, integração/docs | Integra entregas, resolve regressões e encaminha revisão independente |

API e Web podem trabalhar em paralelo com este contrato. Cada um entrega diff, SHA/base quando autorizados, comandos/resultados e pendências; revisores não contam como implementadores. Transferir explicitamente arquivos compartilhados antes de editar.

### Tarefa 1: Receptor autenticado, cota isolada e expansão SQL — autor API

**Files:** criar `src/goblinshift/entrypoints/api/telemetry_client.py`, `tests/api/test_client_telemetry.py`, `tests/test_migration_0045_0046.py`, migrations `0045_classe_telemetria.py`/`0046_valida_classe_telemetria.py` (nomes/revisões condicionados ao head atual).
Modificar `entrypoints/api/{app,dependencies,json_command,wide_event}.py`, `identity/{rate_limit,tables}.py`, `docker/nginx/templates/default.conf.template`, `tests/{api/test_rate_limit,api/test_json_command,identity/test_rate_limit,security/authz_matrix,test_nginx_rate_limit_coverage}.py`. Ajustar `tests/test_migration_503_incremental.py` se sua expectativa de head exigir; preservar asserts históricos.

**Interfaces:**
- `json_command[M: BaseModel](model: type[M], *, max_bytes: int = MAX_COMMAND_BYTES) -> Callable[[Request], Awaitable[M]]`; `read_command_body(request: Request, *, max_bytes: int = MAX_COMMAND_BYTES) -> bytes`; default continua 65536.
- Modelos/enums acima em `telemetry_client.py`; `report_client_telemetry(command: Annotated[ClientTelemetryBatch, Depends(json_command(ClientTelemetryBatch,max_bytes=4096))], principal: SessionPrincipal, session: DbSession, request: Request) -> Response`.
- `emit_client_observations(tracer: Tracer, batch: ClientTelemetryBatch, *, user_hash: str) -> None`; chamado apenas após autorização de todos os run IDs. Filtragem de ownership usa tabela/serviço `runs` existente, sem criar persistência de telemetria.
- `RateLimitClass.TELEMETRY = RequestClass.TELEMETRY = "telemetry"`, `_ROUTE_CLASSES[("POST","/api/v1/telemetry/client")]`, `_LIMITED_CLASSES`, `REQUESTS_PER_MINUTE[TELEMETRY]=30`; não mexer nos outros limites.

- [ ] Confirmar head Alembic/slots e política ADR 057. Hoje head=0044; se inalterado usar 0045→0046. Havendo colisão, coordenador renumera migration e teste antes de qualquer integração.
- [ ] Alargar em 0045 as CHECKs `channel_request_window_request_class_check` e `request_window_request_class_check` para `('read','command','run_create','telemetry')`, com DROP/recriação `NOT VALID` na mesma transação. Anotar `# lock-ok:` por operação com fundamento real; migration autocontida, sem imports de runtime da aplicação.
- [ ] Validar ambas em 0046 por `VALIDATE CONSTRAINT`, transação separada; preservar `transaction_per_migration`, timeouts/retry atuais. Atualizar as duas tabelas SQLAlchemy. Réplica antiga continua escrevendo as classes antigas em ambas as tabelas.
- [ ] Downgrade 0046 restaura estado NOT VALID; 0045→0044 restaura catálogo anterior somente se não houver linha telemetry. Com dados incompatíveis, aborta transação sem apagar linhas; rollback de código sobre schema expandido é suportado. Sem DELETE de janelas para forçar downgrade.
- [ ] Implementar leitura limitada/JSON/modelos e validações cruzadas do contrato. Contar chunks antes de acumular, inclusive sem `Content-Length`; não alterar o caminho de 64 KiB dos demais comandos.
- [ ] Registrar router sob API autenticada/guarda de query e `Rule(Policy.SESSION)` na matriz; herdar bloqueio de termos. Cota conta antes de CSRF conforme sequência atual; rejeição de credencial não emite observação cliente.
- [ ] Adicionar location exata Nginx com `client_max_body_size 4k`, zona analítica própria `rate=1r/s`, `burst=10 nodelay`, mesmos erros 429/413/502/504 e snippet `proxy-api.conf`. Cota 30/min conta/canal é autoridade; zona por origem protege abuso anônimo, sem debitar `zone=api`.
- [ ] Emissão usa span processor existente, sem exportação síncrona/flush por POST. Falha de observabilidade não desfaz validação nem enfileira trabalho de produto; resposta 204 significa ingestão best effort, não persistência comprovada. Não ocultar erro real de autenticação/SQL como aceitação.
- [ ] Cobrir `test_bytes_4096_aceitos_4097_recusados`, inclusive chunks/Content-Length incorreto; asserts status 204/413 e zero spans de observação no rejeitado. `test_json_e_extra_aninhado_sem_eco` exige 400/422/415 corretos, zero canário nos corpos/logs/spans e rejeição de 9 eventos, bool, duração negativa/>86400000, NaN/Infinity/duplicatas.
- [ ] Cobrir `test_sessao_csrf_e_ownership`: 401 sem credencial, 403 com bearer/CSRF inválido/cross-site, 404 igual para run alheia/inexistente e zero emissão parcial; lote de IDs próprios emite exatamente len(events), com hash do principal e `main=false`.
- [ ] `test_relato_nao_reescreve_fato_servidor`: enviar success/duração0 para Run própria que falhou; relato permanece apenas `main=false/client.*`, estado/erro/evento principal da Run e consultas SLO inalterados. `test_observation_ended_contrato` aceita partial sem erro e recusa complete/failure_kind/error_code; extras `main`, user ID ou contexto trace seguem proibidos.
- [ ] Cobrir cota real PostgreSQL: 30 aceitos/31º 429+Retry-After; contagem=30 sob concorrência; minuto seguinte aceita; outras contas/canais independentes. Após esgotar TELEMETRY, comando de produto ainda é atendido; esgotar COMMAND não impede lote analítico.
- [ ] Cobrir SQL real 0044→0045→0046: `convalidated=False/True` nas duas CHECKs; insert antigo continua válido e telemetry passa; classe desconhecida falha. Downgrade sem telemetry é reversível; com telemetry falha sem perda; instalação nova e upgrade convergem. Executar também guards estáticos/SQL offline existentes.
- [ ] Entregar ao coordenador lista literal de novas chaves/enums para plataforma/fitness e contrato OpenAPI, sem editar os arquivos reservados; rodar verificações da seção final permitidas pela janela.

### Tarefa 2: Fila e transporte analítico — autor Web

**Files:** criar `web/src/telemetry/{contract,reporter,transport,sessionScope}.ts`, `web/src/telemetry/TelemetryContext.tsx` e testes vizinhos `{contract,reporter,transport,sessionScope}.test.ts`/`TelemetryContext.test.tsx`; modificar `web/src/app/App.tsx`. Reutilizar `account/{accountCache,sessionSignal,SessionChannelContext}.ts[x]`/`ME_QUERY_KEY` por leitura/subscrição; nenhuma dependência nova.

**Interfaces:**
- `ClientTelemetryEvent`/`ClientTelemetryBatch` espelham contrato; `clientTelemetryEventSchema` Zod estrito. Teste de igualdade com tipos OpenAPI após handoff do coordenador.
- `interface ClientTelemetry { record(event: ClientTelemetryEvent): void; flush(): void; dispose(): void }`; contexto `useClientTelemetry(): ClientTelemetry` fornece no-op seguro quando ausente.
- `interface TelemetryTransport { send(batch: ClientTelemetryBatch, signal: AbortSignal): Promise<void> }`; `createTelemetryTransport(options: { fetch: typeof fetch; csrfToken: CsrfTokenSource }): TelemetryTransport`.
- `createClientTelemetry(options: { transport: TelemetryTransport; monotonicNow: () => number; sessionKey: CsrfTokenSource }): ClientTelemetry`; captura geração/snapshot privado da sessão; relógio/timers falsos dos testes controlam prazos, sem API de debug em produto.
- `watchTelemetrySession(queryClient: QueryClient, onChange: () => void): () => void` em sessionScope observa transições do `ME_QUERY_KEY`; `ClientTelemetryProvider` troca a instância ao mudar sessão. Snapshot CSRF só em memória, nunca no DTO/log; não identifica usuário para analytics.

- [ ] Implementar construtor/validação de DTO descartando campos proibidos; JSON via `TextEncoder` deve caber em 4096 bytes, incluindo envelope/UTF-8. Fracionar fila por bytes e quantidade; evento individual impossível de serializar/caber é descartado sem afetar produto.
- [ ] Manter FIFO≤32; ao lotar descartar o mais antigo e incrementar contagem local, sem envio recursivo do contador. No flush retirar até 8/4096 bytes; lote retirado nunca volta à fila após erro. Um envio em voo; evento novo aguarda próximo flush. Sem deduplicação persistente nem promessa exactly once.
- [ ] Flush ao atingir 8, 5000 ms após primeira entrada ou `visibilitychange` para hidden; se já houver envio, respeitar slot. Ao encerrar envio, disparar lote cheio elegível ou manter timer; `dispose` remove listeners/timers e solta referências. Sem localStorage/IndexedDB/service worker.
- [ ] Ocultar aba pode antecipar flush, mas não encerra/cancela a operação nem reinicia relógio. Retorno após suspensão confere sessão/marco e executa apenas ações pendentes elegíveis, sem criar heartbeat ou tempestade de flush para compensar timers atrasados. Fechamento pode impedir qualquer callback final; não fabricar dados de outra sessão na próxima visita (cap. 19 pp. 352–355/PDF 388–391).
- [ ] Transporte usa fetch dedicado, `POST` fixo da própria origem, JSON, `credentials="same-origin"`, CSRF atual e `keepalive:true`; controlador aborta aos 2000 ms desde envio. Sem cookie CSRF, descartar envio. Não chamar ApiClient, uploader nem observadores do produto.
- [ ] Bindar cada reporter à geração da sessão: mudança de conta/estado do /me, logout local/remoto ou mudança do cookie CSRF invalida geração, apaga fila, aborta envio e remove timers/listeners. Comparar snapshot CSRF imediatamente antes de `record`/envio e ao retornar à aba; ausência de BroadcastChannel não remove essa guarda. Callback antigo conserva reporter invalidado e vira no-op; nunca consulta a instância nova para concluir trabalho antigo. Nova sessão começa com fila/contadores vazios.
- [ ] Decisão deliberada: é necessário observar término HTTP para liberar um único slot e impor 2s; `fetchLater()` não fornece Promise/resposta equivalente. Não usar agendamento nativo/adapter global com semânticas diferentes. Modern Web Guidance orienta keepalive/lifecycle na alternativa aplicável; sem promessa de entrega no fechamento da aba, sem sendBeacon que perderia header CSRF.
- [ ] Todas as falhas síncronas/assíncronas, serialization/CSRF/fetch/abort e status não 2xx são contidas; sem retry após 429, 5xx ou rede, sem console com payload, sem toast. `record`/`flush` retornam void sem travar navegação/Promise de operação.
- [ ] `test_fila_limites_e_flush`: 33 entradas deixam 32, ordem preservada, 8 acionam flush, 7 esperam 4999ms e saem em 5000ms; lote≤4096 bytes e um em voo. `test_timeout_2s_e_sem_retry` exige abort aos 2000ms e uma chamada mesmo após 429/500/rejeição; fila seguinte pode seguir no próximo flush, sem reenvio do lote anterior.
- [ ] `test_falha_analitica_nao_propagada` prova ausência de unhandled rejection, listener/timer após dispose e recursão; `test_csrf_origem_e_payload` verifica caminho/header/credenciais, descarte sem sessão e nenhum campo livre. Feature ausente/erro em keepalive pode perder analytics, nunca produto.
- [ ] `test_troca_sessao_aba_descarta_geracao_anterior`: enfileirar na sessão A, mudar para B antes de 5s, terminar callbacks A, simular logout em outra aba e retorno de visibility; zero eventos A enviados com CSRF B, nenhum timer/listener A vivo e envio em voo abortado. Repetir sem BroadcastChannel, trocar cookie sem atualização prévia de /me e provar guarda no flush; B envia somente eventos B. Não prometer desfazer requisição já recebida antes da troca.
- [ ] `test_lifecycle_sem_replay_ou_cancelamento_inferido`: hidden→visible com timer atrasado mantém duração decorrido/estado da operação e no máximo um envio; encerramento antes de flush perde a fila, reabertura não a restaura nem inventa evento final. Registrar no ensaio quantidade gerada, enviada, confirmada/rejeitada e descartada conhecida; esses números controlados não estimam perdas invisíveis da população real.

### Tarefa 3: Observar operações de produto — mesmo autor Web

**Files:** modificar `web/src/api/{client,response}.ts`, `upload/{xhr,useUploadBatch}.ts`, `runs/{api,commands,useRunPolling,RunPage}.ts[x]`, `workbench/Workbench.tsx`; criar `web/src/telemetry/{classification,observations}.ts` e testes; ampliar testes vizinhos existentes. Não reconstruir fluxos de upload/polling/download.

**Interfaces:**
- `ApiResponse<T>.requestId: string | null` adicional; `ApiError.requestId: string | null` por segundo argumento opcional no construtor; `interpretResponse`/`interpretTextResponse` capturam header `X-Request-ID` válido como UUID, sem aceitar header do browser.
- `UploadTransport.observe?: (observation: UploadObservation) => void`; `UploadObservation = { durationMs: number; requestId: string|null; outcome: "success"|"rejected"|"canceled"|"technical_failure"|"observation_ended"; failureKind?: ClientFailureKind; errorCode?: ClientErrorCode }`. XHR informa observação de transporte uma vez, sem mudar retorno `ReceivedContent`; o hook a consolida na etapa, sem chamar sucesso da etapa antes do estado ready commitado.
- `classifyClientFailure(error: unknown): Pick<ClientTelemetryEvent,"outcome"|"failure_kind"|"error_code">`; valores ignorados/reduzidos, nunca String(error)/mensagem. `startStage(stage: ClientStage, monotonicNow: () => number): { finish(result: StageResult): ClientTelemetryEvent | null }`; `StageResult=Omit<ClientTelemetryEvent,"stage"|"duration_ms">`, segunda conclusão retorna null. `ClientStage`, `ClientOutcome`, `ClientFailureKind`, `ClientErrorCode` são aliases dos campos do contrato.
- App injeta reporter em contexto/uploader; hooks de produto recebem somente `ClientTelemetry.record`, nunca transporte. Para recepção de Run aceitar callback opcional `CreateRunRequest.observeAcceptance?: (response: ApiResponse<AcceptedRun>) => void`, sem quebrar retorno atual de `createRun`.

- [ ] Capturar request ID tanto em sucesso quanto em erro/parse inválido; se rede falhar antes de headers, null. Tempo de request inclui leitura/validação do corpo; cancelamento original continua propagando ao TanStack, e timeout de 30s/idle XHR45s continuam vigentes.
- [ ] Upload: `useUploadBatch` mede criação da intenção/espera/confirmação; falha antes de obter upload/run também emite evento sem inventar run_id. XHR emite observação técnica e confirmação, sem nome, hash de conteúdo, URL, bytes ou evento por progresso. Uma tentativa lógica não duplica a mesma observação na camada do hook.
- [ ] Execução: Workbench registra início monotônico antes do POST e passa marco efêmero pelo state da navegação, junto ao request ID aceito. Validar vínculo à mesma sessão/documento/origem monotônica; history state reapresentado após reload não transforma marco antigo em observação completa. `useRunPolling` usa marco válido; entrada direta mede só segmento partial desde montagem. Marco não é persistido nem enviado como timestamp.
- [ ] Emitir resultado de processamento uma vez por `(run_id,status terminal)` observado, preservando sucesso com warnings/rejeição/cancelamento. Falha técnica de consulta gera observação parcial uma vez por episódio consecutivo; nova resposta válida encerra episódio. Não emitir por render, cache replay ou intervalo de polling; remount abre novo segmento partial.
- [ ] Ao desmontar/atingir teto de 24h, encerrar segmento pendente partial/observation_ended sem erro, sem mudar status da Run. Nos pontos de abort, distinguir intenção explícita do usuário de cleanup/teardown; AbortError sozinho não comprova canceled. Se lifecycle impedir o callback, não há evento final e o resultado permanece desconhecido.
- [ ] Resultado: medir GET de resultados até disponibilidade/rejeição; `published=false` continua aguardando e não é success. Instrumentar erro de preview pela mesma classificação sem confundir com download do pacote. Em links nativos registrar `download_started` imediatamente, zero ms/partial, sem preventDefault/fetch/Blob.
- [ ] Redirecionamento `?falha=<code>` permite somente rejeição reportada pelo código fechado, sem durações de transferência inventadas. `getRunResults` preserva requestId via observação tipada sem obrigar consumidor a conhecer headers.
- [ ] `test_mapeamento_fechado`: toda classificação acima, erro futuro→UNKNOWN e mensagens/parameters/filename canário ausentes. `test_ids_sucesso_parse_erro_rede` confirma ID correto/null e preserva cancelamento/timeout existentes.
- [ ] `test_segmento_processamento_sem_duplicacao`: StrictMode/render/poll repetidos não duplicam terminal; entrada direta e remount partial; navegação de aceitação completa; recuperar falha permite episódio novo; 24h corta observação sem afirmar término/cancelamento da Run.
- [ ] `test_tempo_percebido_na_fronteira_da_ui`: resposta recebida/validada aos 20ms, estado terminal/disponível commitado aos 80ms → duração da operação80ms, nenhum success aos20ms; HTTP200 com JSON inválido continua technical_failure. Provar que espera entre polls/retentativas e tempo hidden entram no segmento; comparar partial separadamente. Reload com marco de outro documento é partial e não produz duração negativa/inventada.
- [ ] `test_fim_observacao_nao_e_cancelamento`: desmonte e teto24h geram somente observation_ended/partial/sem erro; após suspensão de25h, duration_ms=86400000 e nunca success truncado. Cancelar explicitamente gera canceled, e perder o callback de lifecycle não gera conclusão sintética no mount seguinte. Download_started continua duration0/partial; não vira denominador de sucesso ou abandono.
- [ ] `test_download_nativo_so_inicio`: `<a href>` continua igual e sem atributo download; clique emite um download_started com duration0/partial e zero success de transferência. Ausência/erro do reporter mantém upload, POST de execução, polling e navegação com o mesmo resultado.

### Tarefa 4: Contrato compartilhado e jornada integrada — coordenador

**Files:** modificar exclusivamente `src/goblinshift/platform/telemetry.py`, `tests/security/test_span_fitness.py`, `web/openapi/openapi.json`, `web/src/api/schema.d.ts`; criar `web/e2e/specs/telemetry.spec.ts`; ajustar suporte/seleção de fases existentes somente se necessário; atualizar docs exigidos pelo plano mestre.

**Interfaces:** receber modelos/DTOs e chaves literais da tarefa 1; `WideEventKind.CLIENT_OBSERVATION="client_observation"` e allowlist acima na plataforma. Gerados são reconstruídos da API, nunca editados à mão. Autor Web entrega teste de espelho de enums/modelos.

- [ ] Integrar chaves client.* e enum sem adicionar `error.message` ou tornar cliente main/SLO. Fitness identifica `main=false`; acrescentar teste produtor auxiliar e manter contrato dos cinco produtores principais. Verificar span HTTP receptor separado das observações.
- [ ] `uv run gs-export-openapi`; em `web/`, `npm run generate:api`. Conferir auth, 204, campos/enums, limites, additionalProperties=false aninhado e erros; falhar se tipos Zod/gerados divergem. Nenhuma chave/segredo real na geração.
- [ ] Jornada Playwright local com API falsa existente: sessão sintética/CSRF, envio→execução→resultado; interceptar POST analítico e verificar payloads/durações/IDs, não só contagem HTTP. Casos rede interrompida, rejeição de regra, cancelamento, 503 analítico/timeout sem bloquear produto e clique de download nativo.
- [ ] Receptor/API real via TestClient+PostgreSQL+exportador em memória: mesma amostra de lote passa schema/ownership e emite atributos esperados; desligar/falhar exportador não muda a operação de produto. Contrato de fronteira não substitui jornada na VPS, e teste com bearer de E2E não comprova sessão/CSRF.
- [ ] Confirmar spans servidor de download completo/interrompido, duração e `http.response.completed` em testes existentes/expandidos; não atribuir gravação em disco ao servidor. Correlacionar request IDs relatados sempre com user.hash e Run própria.
- [ ] Ensaio de dados ausentes/viés: com mesmas operações servidor, bloquear apenas transporte cliente, simular offline/429 e interromper página antes do flush. Comprovar produto/SLI principal estável e conjunto cliente menor/incompleto, sem transformar ausência em success/canceled. Relatar observações recebidas, partial/complete e perdas conhecidas do harness; perdas invisíveis continuam desconhecidas, não zero.
- [ ] Executar gates abaixo na janela autorizada e revisão independente de contrato, segurança e regressão sobre head/base atuais. Corrigir achados antes de concluir; coleta na VPS/Collector privado e CI fail-open pertencem ao plano mestre, não a este receptor.

## Comandos e critérios de aceite

Comandos para futura execução; não executados na autoria deste documento. Sem instalar dependências para escrever o plano. Revalidar autorização/preflight; paths relativos à raiz original.

```sh
uv run ruff check .
uv run ruff format --check .
uv run mypy --no-incremental
uv run lint-imports
uv run pytest -p no:cacheprovider --fail-on-skip tests/api/test_client_telemetry.py tests/api/test_json_command.py tests/api/test_rate_limit.py tests/identity/test_rate_limit.py tests/test_migration_0045_0046.py tests/test_migrations_lock_safety.py tests/test_migrations_contract.py tests/test_openapi_export.py tests/security/test_authz_matrix.py tests/security/test_span_fitness.py tests/api/test_telemetry_interrupted_response.py tests/test_nginx_rate_limit_coverage.py
uv run gs-export-openapi
```

Em `web/`: `npm run generate:api`; `npm run typecheck`; `npm run lint`; `npm run format:check`; `npm test`; `npm run knip`; `npm run type-coverage`; `npm run e2e:check-phases`; `npm run build`; `npm run budget`; `npm run e2e -- telemetry.spec.ts`; `npm run e2e:check-skips` quando relatórios requeridos existirem. Conferir diff esperado de OpenAPI/tipos; depois da geração aprovada, repetir geração deve produzir diff adicional zero.

Esses comandos focados não substituem CI completo, contrato/Schemathesis, OpenObserve, migrações SQL offline, frontend e jornadas obrigatórias do head integrado. Seletores completos e ambientes seguem `.github/workflows/ci.yml`; nunca pular testes, enfraquecer limiares ou compartilhar banco que fixtures reinicializam.

- [ ] Conclusão exige provas de evento obrigatório nas três etapas, falha técnica com duração, rejeição/cancelamento distintos, download_started sem success falso, ≤4096 bytes/8 eventos, cota independente, zero PII e produto resiliente à telemetria indisponível.
- [ ] Aceite adicional fundamentado no livro: operação pode falhar com HTTP200; fim da medição não é cancelamento; duração cliente termina na fronteira UI declarada; ausência de evento e segmentos partial não entram como sucesso nem como população completa. Sem start events independentes, não publicar conversão/abandono; registrar limitações de cobertura e correlação antes de interpretar distribuições. `version=1` é versão de schema, não build do frontend ou prova de coorte.
- [ ] Registrar head/base, autor/revisor, comandos/resultados e limitações; nenhuma chamada aceita equivale a persistência. Baseline e sampling ficam no plano mestre, incluindo volume dos eventos client.
- [ ] Após gates/evidências, seguir `~/.codex/docs/TASK_CLEANUP.md`: remover apenas gerados exclusivos reconstruíveis liberados; reter código, Git, untracked, segredos, bancos e evidências. Registrar dono/condição de liberação para consumidores pendentes; não apagar ambientes compartilhados.

**Handoff:** leitura conjunta desta spec/plano e do plano mestre; o método SDD paralelo já foi escolhido. Revisão do plano precede implementação. Na autoria: apenas este Markdown foi criado, sem código/config/Git/deps/testes/produção.
