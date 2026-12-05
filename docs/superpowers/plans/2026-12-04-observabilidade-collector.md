# Observabilidade — Collector e preservação dos eventos essenciais — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Execução por funções paralelas já escolhida pelo usuário; respeitar as áreas e dependências do plano geral.

**Goal:** Medir e proteger a entrega dos eventos que explicam falhas e lentidão, sem PII, dentro do orçamento atual do Collector.

**Architecture:** O PR 2 entrega limiter, harness real, baseline e decisão verificável; se o baseline exigir, executa a comparação e adoção condicional de redução auxiliar da T4. `main=true` e desconhecidos permanecem integrais, fora do sampler sem estado e com fila própria. Os testes atravessam OTLP autenticado → Collector → OpenObserve, além de destino controlável para falhas.

**Tech Stack:** Python 3.14, pytest/Testcontainers, Collector contrib 0.162.0 e OpenObserve v1.1.2, com imagens e dependências fixadas no repositório.

**Spec:** [Desenho da observabilidade](../specs/2026-12-04-observabilidade-design.md), com o [mapa de fundamentos e adaptações do livro](../specs/2026-12-04-observabilidade-base-livro.md). Ler ambos antes da execução.

## Global Constraints

- Todos os caminhos abaixo são relativos a `/Users/01bipo/Documents/Projetos/Python/GoblinShift`; código, evidências e temporários permanecem nessa raiz.
- Este documento autoriza planejamento; sua execução começa somente depois da aprovação do desenho/plano pelo usuário.
- Limiter: `limit_mib: 180`, `spike_limit_mib: 40`, `check_interval: 1s`; memória do container `256M`, CPU `0.25`, processos `64`.
- Baseline integral antes de escolher percentual; `main=true` de SLO/alerta e desconhecidos jamais são descartados ou evictados pela redução. T4 só começa após `investigate_auxiliary`; sem ganho comprovado, conservar 100% sem ocultar déficit pendente.
- Em T4, a redução é de auxiliares reconhecidos, com decisão coerente pelo TraceID e probabilidade efetiva recuperável por evento. Essenciais/desconhecidos permanecem integrais; o conjunto exportado pode ter traces sem parte dos filhos SQL. Não interpretar contagens brutas dessa mistura como distribuição original nem usá-la para alterar SLIs.
- `180/40 MiB`, limites de container, taxas `100/75/50/25`, cargas, rodadas e prazos deste plano são requisitos locais ou propostas técnicas, não valores prescritos ou resultados medidos pelo livro.
- Diagnóstico sem PII: preservar allowlists/redação existentes; não exportar mensagens cruas, SQL real, tokens, cabeçalhos ou conteúdo de arquivos nos relatórios.
- Não alterar SDK/`ALWAYS_ON`, SQL/denominadores dos SLIs, dependências, digest de imagens, limites de produção, browser/API ou CI analítica nesta frente.
- Implementador Collector é o único escritor de `docker/otel-collector/` e `tests/openobserve/`; tarefas abaixo são sequenciais, com revisão própria por entrega.
- Preflight de `~/.codex/docs/TASK_CLEANUP.md` antes de bootstrap/gate: espaço − pico − folga > `140.000.000.000` bytes, swap observado e uma suíte pesada local por vez.
- Depois do preflight, criar temporário exclusivo com `GS_COLLECTOR_TMP=$(mktemp -d "$PWD/.preservacao-codex/collector-XXXXXX")`; usar `export TMPDIR="$GS_COLLECTOR_TMP"` e `export UV_CACHE_DIR="$PWD/.cache/uv"` antes dos comandos abaixo, incluindo pytest. Não copiar caches externos nem reutilizar basetemp de outro consumidor.
- Reutilizar ambientes somente com isolamento comprovado; nunca executar contra produção. Testes obrigatórios continuam bloqueantes, com `--fail-on-skip`.
- Sem TDD imposto: criar testes comportamentais e executá-los sobre o resultado; não há exigência local de ciclo red/green nesta frente.
- Nenhum commit, push, merge ou deploy é implícito neste plano; a integração segue as autorizações e gates do coordenador.

## Review Focus

- Pai `main=true` chega depois dos filhos SQL, com download/attempt >5 s: preservar IDs, duração e atributos, independentemente da ordem (T2).
- Destino 503 ou confirmação ambígua: distinguir retry observado, entrega única no cenário controlado e duplicata possível após perda do ACK (T2).
- Rajada auxiliar com lote misto: memória/CPU realmente limitadas; pressão não pode parecer sampling nem sucesso de entrega (T1/T2).
- `main` ausente/string fora dos auxiliares reconhecidos, ou evento desconhecido: classificar como desconhecido e conservar; nenhum cast permissivo cria autorização de descarte (T3).
- Falha da observação/baseline/comparação: métrica ou probabilidade ausente, relatório parcial, amostra com sobreviés oculto, candidato sem ganho ou essencial perdido impedem adotar redução e concluir o aceite com déficit pendente (T3/T4).

---

## Fontes e mapa de arquivos

Base inspecionada: `4471694f84f8f07ed85f786f2180b8831bd1eba5`. Revalidar HEAD e fontes antes da execução.

| Arquivo | Responsabilidade neste plano |
| --- | --- |
| `docker/otel-collector/config.yaml` | limiter; partição e sampler auxiliar somente se T4 aprovar candidato |
| `deploy/coolify/infra.json` | leitura dos limites reais; não modificar |
| `tests/openobserve/conftest.py` | fixtures compartilhadas e limites do Collector real |
| `tests/openobserve/collector_harness.py` — novo | ingestão Bearer, destino OTLP controlado, IDs e métricas |
| `tests/openobserve/test_collector_preservation.py` — novo | entrega real, falhas, pressão e equivalência dos SLIs |
| `tests/openobserve/collector_baseline.py` — novo | CLI local, relatório agregado e decisão conservadora |
| `tests/openobserve/test_collector_baseline.py` — novo | classificação, relatório e política de decisão sem Docker |
| `tests/openobserve/test_collector_sampling.py` — novo condicional | seleção de candidato e preservação com redução efetiva |
| `tests/openobserve/test_collector_config.py` | contrato de configuração junto aos testes atuais |
| `deploy/openobserve/README.md`, `docs/GoblinShiftPlan.md` §3.7 | decisão e percentual efetivamente entregues, inclusive conservar 100% |

Lacunas atuais: `conftest.py:224` entrega ao writer o endpoint direto do OpenObserve; `_collector()` não replica memória/CPU; `SpanWriter.flush()` espera todos os spans por contagem. Seu Basic auth e stream por teste não servem diretamente ao receptor Bearer, cujo exporter fixa `stream-name: default`.

### Fundamento no livro e adaptação ao projeto

Fonte lida: *Observability Engineering, Second Edition*, O'Reilly, junho de 2026, de Charity Majors, Liz Fong-Jones e George Miranda, com Austin Parker, no [PDF fornecido](</Users/01bipo/Documents/Books/Dev/Observability Engineering, Second Edition.pdf>). As citações abaixo usam página impressa e página física do PDF, numerada a partir de 1; neste trecho, PDF = impressa + 36.

| Fundamento e localização | Consequência verificável neste plano |
| --- | --- |
| Cap. 6, pp. 110–111 (PDF 146–147), especialmente Tabela 6-21: `main` distingue eventos amplos; incluir subrequests no cálculo de erro pode distorcer a taxa. | Manter seletores/denominadores dos SLIs e comparar os resultados em T2/T4. O livro apresenta uma convenção de consulta, não uma garantia de retenção: a preservação integral é requisito do usuário. |
| Cap. 4, pp. 60–62 (PDF 96–98), e cap. 15, pp. 275–279 (PDF 311–315): amostragem pode reduzir custo mesmo em escala menor, mas probabilidades simples podem perder eventos raros; a estratégia depende do tráfego e das perguntas. | Baseline antes de percentual; raros/erros e desconhecidos preservados. Conservar 100% quando couber é a decisão local autorizada, embora o cap. 4 recomende amostragem em geral; o livro não exige adotar uma das taxas candidatas. |
| Cap. 15, pp. 277–278 e 281–282 (PDF 313–314 e 317–318), Figuras 15-1/15-2: registrar taxa vigente por evento permite ponderar contagens e somas; probabilidades distintas também afetam distribuições. | T4 comprova metadado da amostra chegando ao backend e separa contagem observada de estimativa ponderada. A mistura de essenciais a 100% com SQL reduzido sobre-representa os primeiros por contagem bruta; percentis da mistura não herdam a ressalva válida para uma população com probabilidade uniforme. |
| Cap. 15, pp. 279–280, 283–284 e 290–291 (PDF 315–316, 319–320 e 326–327): decisões consistentes por trace mantêm contexto; decisões pelo resultado final exigem coordenação/buffer, com custo. | A partição por span antes do sampler é adaptação ao requisito de principais tardios e ao orçamento fixo. Coerência entre os auxiliares do mesmo trace reduz fragmentação, mas não promete trace completo nem recria filhos descartados. O livro não dimensiona o buffer deste projeto nem valida `routing` alpha. |
| Cap. 15, pp. 279 e 286–287 (PDF 315 e 322–323): proporções por chave podem se inverter e picos de erro invalidam premissas de volume. | T3/T4 incluem erro predominante e mistura com desconhecidos; se preservar esses eventos não couber, registrar déficit e investigar, sem aplicar descarte de emergência ou ampliar limites. |
| Cap. 16, pp. 295–299 e 303 (PDF 331–335 e 339), Figuras 16-1/16-2: resiliência e observação da própria pipeline acompanham coleta/redução/roteamento; filas, retries e backpressure precisam de visibilidade. | T1/T2 medem saúde e entrega de ponta a ponta; T3 reconcilia classes de descarte/falha e T4 compara topologia a 100% antes da redução. Persistência é opcional e distinta de filas em memória; não prometer durabilidade ou exactly-once. |

O cap. 16 é contribuição de Mike Kelly, fundador/CEO da Bindplane, declarada na p. 293 (PDF 329). As alegações de economia e casos comerciais nas pp. 307–309 (PDF 343–345), incluindo caso não publicado, não são evidência de ganho ou capacidade para GoblinShift e não motivam migrar a stack. A adoção gradual descrita nas pp. 304–307 (PDF 340–343) fundamenta a comparação/rollback local, sem adicionar gateways, control plane, serviços ou armazenamento.

### T1: Limiter e harness fiel ao caminho de produção

**Files:** modificar `docker/otel-collector/config.yaml`, `tests/openobserve/conftest.py`, `tests/openobserve/test_collector_config.py`; criar `tests/openobserve/collector_harness.py` e os testes de caminho em `tests/openobserve/test_collector_preservation.py`.

**Interfaces:**
- Em `conftest.py`, `collector_runtime_limits() -> dict[str, str | int]` retorna `mem_limit`, `nano_cpus`, `pids_limit`, derivados de `infra.json`; `0.25` CPU corresponde a `250_000_000` nanocpus.
- No harness, `SpanKey = tuple[str, str]` representa `(trace_id, span_id)`; `CapturedSpan(key: SpanKey, parent_span_id: str | None, name: str, start_ns: int, end_ns: int, status: Literal["UNSET", "OK", "ERROR"], scope: str, attributes: Mapping[str, AttributeValue], resource: Mapping[str, AttributeValue], links: tuple[SpanKey, ...] = (), trace_state: str = "")` é imutável; `AttributeValue` vem do OTel já instalado. Capturar `trace_state` nativo do protobuf, sem registrá-lo cru em relatório/log.
- `CollectorHarness.post(spans: Sequence[CapturedSpan], *, authenticated: bool = True) -> int`; `received() -> list[CapturedSpan]`; `wait_for_ids(expected: set[SpanKey], *, timeout_s: float = 60.0) -> list[CapturedSpan]`; `snapshot() -> CollectorSnapshot`.
- `CollectorSnapshot` contém RSS/cgroup, heap, CPU, throttling, OOM/restarts e contadores de receiver/exporter/fila, com instante monotônico; métrica indisponível é ausência explícita, nunca zero.
- Fixtures `collector_sink` e `collector_openobserve` entregam harnesses com destino controlado ou OpenObserve real; esta última também expõe `api` e `stream` exclusivos para consulta.

- [ ] **Passo 1:** aplicar os três valores fixados do limiter; manter o primeiro processor nas pipelines atuais e conservar auth, teto OTLP de 8 MiB e montagens de filesystem.
- [ ] **Passo 2:** fazer `_collector()` usar limites derivados da infra; conferir via Docker inspect memória `268435456`, NanoCpus `250000000` e PidsLimit `64`. Não reutilizar container/stream de outros testes.
- [ ] **Passo 3:** criar destino OTLP HTTP que decodifica protobuf e registra tentativas/IDs em memória, sem imprimir Authorization; resposta de sucesso somente após captura.
- [ ] **Passo 4:** construir configuração temporária a partir da configuração efetiva, mudando apenas endpoint/stream de teste e leitor de métricas interno. Validar que processors e limites permanecem idênticos.
- [ ] **Passo 5:** configurar Bearer de teste no ingresso; Basic de teste somente no destino OpenObserve. Usar stream exclusivo no exporter, sem encaminhar `stream-name` arbitrário do cliente.
- [ ] **Passo 6:** coletar métricas dentro da rede isolada; nenhuma porta pública nova. Se for necessário tornar `8888` alcançável no harness, fazê-lo somente na configuração temporária e rede de teste.
- [ ] **Passo 7:** `test_collector_entrega_span_autenticado`: enviar ID conhecido, esperar destino e assertar lista de chaves exatamente igual à enviada; HTTP 200 sozinho não aprova.
- [ ] **Passo 8:** `test_sem_token_nao_entrega_span`: sem Bearer dá 401 e destino permanece vazio; conservar testes atuais de token incorreto e corpo acima do teto.
- [ ] **Passo 9:** `test_limites_reais_e_limiter`: conferir Docker inspect, soft limit `140 MiB` por diferença e ausência de sampler no caminho dos eventos essenciais; verificar shutdown de todos os recursos próprios.
- [ ] **Passo 10:** após preflight, executar `uv run pytest tests/openobserve/test_collector_config.py tests/openobserve/test_collector_auth.py tests/openobserve/test_collector_preservation.py -q --fail-on-skip`; aprovação exige todos os casos selecionados passando.

**Conclusão/revisão T1:** configuração válida no binário fixado, captura atravessando Collector, nenhuma colisão de stream/porta, auth preservada e limites efetivos provados.

### T2: Preservação, erro e SLOs pelo Collector

**Files:** modificar `tests/openobserve/collector_harness.py`, `tests/openobserve/test_collector_preservation.py`; reutilizar `test_sql.py`, `test_alert_firing.py` e `deploy/openobserve/sql/*.sql` sem mudar regras.

**Interfaces:** consome harness T1; acrescenta `set_destination_mode(mode: Literal["ok", "unavailable", "ack_lost", "blocked"]) -> None`, `wait_for_attempts(count: int, *, timeout_s: float = 60.0) -> None` e `query_sli(name: str) -> tuple[int, int]` no harness OpenObserve. `unavailable` devolve 503 sem capturar; `ack_lost` captura e corta a resposta; `blocked` segura a resposta até troca de modo ou timeout do cliente.

- [ ] **Passo 1:** criar `test_todos_produtores_main_preservam_identidade`: lote com HTTP, `api.saturation`, `attempt`, `run.finished`, `maintenance.cycle` e auxiliares; comparar multiconjunto de IDs, nomes, atributos e links, não apenas totais.
- [ ] **Passo 2:** criar `test_download_e_attempt_longos_e_atrasados`: spans de `6000 ms`, auxiliares com mesmo trace chegando antes do pai e pai entregue após atraso de chegada real >5 s; verificar duração e IDs intactos.
- [ ] **Passo 3:** incluir attempt raiz com link à aceitação, não filho; separar duração sintética de tempo no Collector para não produzir uma prova falsa sobre late spans.
- [ ] **Passo 4:** criar `test_503_retentativa_e_recuperacao`: destino responde 503 sem capturar, aguardar duas tentativas completas, liberar 200, verificar todos os IDs uma vez no destino e incremento de falhas/retries observados. Assertar que throughput de saída/latência/fila mostram a degradação e a recuperação; receiver aceitar um envio não equivale a backend entregá-lo.
- [ ] **Passo 5:** criar `test_ack_perdido_nao_e_confundido_com_perda`: destino captura antes de interromper a resposta; aceitar retransmissão com o mesmo ID, demonstrar duplicata de transporte e nunca alegar exactly-once nesse cenário.
- [ ] **Passo 6:** criar `test_pressao_auxiliar_e_recuperacao`: destino temporariamente bloqueado, lotes OTLP válidos abaixo de 8 MiB, um envio em voo e teto de execução de 90 s; parar geração ao primeiro refuse/backpressure. Falta de pressão observável, OOM ou restart reprova o cenário, sem relaxar limite ou converter ausência em sucesso.
- [ ] **Passo 7:** no cenário de pressão, repetir somente os envios explicitamente recusados; após recuperação exigir todos os IDs essenciais, contar auxiliares e registrar duplicatas sem ocultá-las. Criar `test_saude_pipeline_distingue_recusa_de_amostragem`: no baseline sem sampler, nenhuma diferença de IDs pode ser atribuída a sampling; fila pendente, falha de export e recusas aparecem separadamente, e ausência de métrica torna a prova inconclusiva. T4 mantém o cenário como regressão e separa descartes deliberados auxiliares das falhas de transporte.
- [ ] **Passo 8:** criar `test_slos_iguais_apos_collector`: repetir casos dos SLIs atuais via fixture nova, com streams independentes; assertar aceitação `(6, 2)`, download `(6, 3)`, execução `(8, 3)` e entrada adulterada `(2, 1)`.
- [ ] **Passo 9:** executar consulta de causa de executor não iniciado sobre `attempt` e causa de manutenção sobre `maintenance.cycle`, com caso positivo/negativo e contagens conhecidas; conferir que atributo/SQL não foi renomeado.
- [ ] **Passo 10:** executar `uv run pytest tests/openobserve/test_collector_preservation.py -q --fail-on-skip -m openobserve` e depois `uv run pytest -m "openobserve and not needs_root" -q --fail-on-skip`, sem sobreposição de suítes pesadas.

**Conclusão/revisão T2:** mesmo resultado de SLIs, preservação por ID na janela testada, erro/retry realmente induzidos e recuperados; limites e lacunas de durabilidade declarados.

### T3: Baseline reproduzível e decisão que habilita ou dispensa T4

**Files:** criar `tests/openobserve/collector_baseline.py`, `tests/openobserve/test_collector_baseline.py`; consumir harness T1/T2; atualizar `deploy/openobserve/README.md` e somente o trecho aplicável de `docs/GoblinShiftPlan.md` §3.7.

**Interfaces:**
- `classify_span(span: CapturedSpan) -> Literal["essential", "auxiliary", "unknown"]`: booleano `main is True`, nome canônico essencial, `alert.*` ou status ERROR têm precedência de preservação; auxiliar somente SQLAlchemy PostgreSQL identificado pelo scope capturado, `main` ausente/booleano falso e chaves restritas ao catálogo SQL observado e fixado em teste. Chave nova, tipo inválido ou outro produtor → unknown e conservação, incluindo browser/CI `main=false`.
- `run_baseline(*, rounds: int, output_root: Path) -> Path` roda matriz sequencial e retorna JSON agregado em subpasta de SHA completo/instante UTC sob a raiz original.
- `decide_reduction(report: BaselineReport) -> SamplingDecision`: campos `status`, `reason_codes`, `sampling_percentage`; status `keep_all`, `investigate_auxiliary` ou `inconclusive`; percentual sempre `null` na decisão preliminar T3.

Matriz fixa para comparação, três rodadas sequenciais de cada linha; contagens abaixo são entradas sintéticas propostas, não medições de tráfego real:

| Cenário | Entrada e duração | Resultado a registrar |
| --- | --- | --- |
| Repouso | 30 s sem spans de teste | piso RSS/heap/CPU e filesystem metrics chegando |
| Misto | duas ocorrências de cada um dos cinco produtores principais + 20 SQL auxiliares | 30 IDs exatos e atributos/links preservados |
| Fluxo | 20 HTTP principais/s por 60 s; duas variantes, 0 e 16 SQL por principal | respectivamente 1200 e 20400 IDs, bytes, recursos e drenagem |
| Erro predominante | 20 HTTP/s por 60 s, 16 SQL por HTTP, todos em ERROR, mais 20 eventos de produtor desconhecido distribuídos na janela | 20420 IDs protegidos integrais; a mistura antes auxiliar passa a ser protegida; registrar déficit se ela não couber |
| Lote | 2048 spans SQL sintéticos com atributo de preenchimento de 2 KiB, protobuf sempre <8 MiB | bytes reais serializados, pico e entrega |
| Longo/tardio | cenário T2 de 6000 ms e chegada real posterior a 5 s | IDs essenciais e duração intactos |
| Rajada/pressão | cenário T2 limitado a 90 s e um envio em voo | primeiro backpressure, retries, limite efetivo e recuperação |
| Destino indisponível | duas tentativas 503 antes de liberar; ACK perdido em rodada distinta | entrega e duplicatas reconciliadas por ID, sem exactly-once alegado |

- [ ] **Passo 1:** definir `BaselineReport` com SHA/digests, plataforma, limites efetivos, configuração/hash sem segredos, cenário, número de rodadas, duração, IDs esperados/recebidos, bytes serializados, latência até consulta e snapshots; registrar dados ausentes e falhas. Acrescentar contagens por classe e resultado, proveniência `ALWAYS_ON` do corpus, probabilidade de inclusão `1.0` do baseline, descarte deliberado, recusa, falha de exportação, pendência final e duplicata como campos distintos. Uma diferença sem causa reconciliada recebe `unaccounted`, nunca a classificação sampling por subtração.
- [ ] **Passo 2:** preparar matriz local com repouso, fluxo de eventos das cinco classes, mistura de SQL representativa, erro predominante, lote de 2048 spans sintéticos, chegada tardia, rajada e 503/recuperação; reutilizar cenários T2. Nenhum dado de produção ou payload privado.
- [ ] **Passo 3:** executar a matriz acima; os 20 eventos/s usam a referência do comentário de `API_SPAN_QUEUE` em `telemetry.py`, e 0/16 auxiliares por evento são pontos sintéticos de comparação declarados. Registrar a configuração exata, sem converter esses pontos em alegação sobre produção.
- [ ] **Passo 4:** capturar RSS/cgroup e heap, CPU/throttling, ingress/egress/refused, tamanho/capacidade de filas, falhas de enqueue/export, bytes por classe e tempo de drenagem; medir por delta na mesma janela, considerando retries e filas pendentes.
- [ ] **Passo 5:** relatório final não contém SQL/payload/headers nem IDs individuais; a reconciliação por IDs permanece no harness. Arquivo incompleto recebe estado de erro e código de saída não zero; nunca sobrescrever evidência anterior.
- [ ] **Passo 6:** criar `test_classificacao_conserva_desconhecidos_e_erro`, cobrindo `main` ausente, `"true"`, `false`, erro, produtor desconhecido e `sampling.priority` fora do catálogo; assertar que nenhuma dessas entradas é descartada pelo baseline. Criar `test_erro_predominante_nao_habilita_descarte_protegido`: inversão da mistura não muda a classificação; déficit da população protegida não autoriza T4 a amostrá-la.
- [ ] **Passo 7:** criar `test_decisao_sem_baseline_completo_e_inconclusiva`: ausência de métricas, rodada, drenagem ou gate obrigatório → `inconclusive`, `sampling_percentage is None` e coleta integral.
- [ ] **Passo 8:** criar `test_baseline_sem_deficit_mantem_todos`: rodadas válidas, zero perda essencial, zero OOM/restart/refuse/enqueue_failed no cenário saudável, filas drenadas e limites respeitados → `keep_all`, com motivo e zero sampling implementado.
- [ ] **Passo 9:** criar `test_deficit_auxiliar_pede_investigacao_sem_percentual`: baseline completo, com todos os essenciais, mas refused/enqueue_failed ou drenagem >60 s repetidos nas três rodadas do fluxo saudável com auxiliares e ausentes na variante sem auxiliares → `investigate_auxiliary`. Falha essencial/OOM/restart bloqueia aprovação; diferença em cenário deliberadamente falho ou sem atribuição não autoriza redução. Não usar throttling isolado como motivo.
- [ ] **Passo 10:** executar `uv run pytest tests/openobserve/test_collector_baseline.py -q --fail-on-skip`; testar saída inválida fora da raiz, falha de Docker, relatório sem métrica e interrupção com cleanup dos recursos exclusivos.
- [ ] **Passo 11:** depois do preflight, executar `uv run python -m tests.openobserve.collector_baseline --output-root relatorios/observabilidade --rounds 3`; registrar código de saída, SHA e caminho real. Este comando é futuro e não foi executado ao escrever o plano.
- [ ] **Passo 12:** no runbook, explicar a decisão observada e limites de garantia: preservar contra redução não é persistência absoluta; SDK e batch/fila em memória podem perder dados em falha/restart. Registrar defaults de retry verificados e o 503 de até 20 min já documentado, sem prometer sobreviver a ele.

**Conclusão/revisão T3:** baseline reproduzível sem PII e decisão preliminar auditável. `keep_all` dispensa T4; `inconclusive` exige resolver medição/causa antes do aceite; `investigate_auxiliary` inicia T4 sem nova confirmação humana genérica de percentual.

### T4: Redução auxiliar condicional, comparação e escolha da maior retenção válida

**Condição:** executar somente com T3 `investigate_auxiliary`; revisão técnica independente desta entrega e do SHA final. Os percentuais abaixo são entradas propostas de comparação, nunca resultados medidos ou taxa já escolhida.

**Files:** modificar `docker/otel-collector/config.yaml`, `tests/openobserve/collector_baseline.py`, `tests/openobserve/collector_harness.py`, `tests/openobserve/test_collector_baseline.py`, `tests/openobserve/test_collector_config.py`; criar `tests/openobserve/test_collector_sampling.py`; atualizar runbook/plano do produto após a decisão.

**Interfaces:**
- `build_candidate_config(base: Mapping[str, object], report: BaselineReport, *, retention_percent: int) -> dict[str, object]`: apenas `100, 75, 50, 25`; configura partição, filas e sampler, preservando auth/limiter/destino/limites globais.
- `compare_candidates(baseline: BaselineReport, *, retention_percents: Sequence[int] = (100, 75, 50, 25), rounds: int = 3) -> list[CandidateReport]` reutiliza o mesmo corpus determinístico/IDs por cenário, com container/stream exclusivo por rodada.
- `CandidateReport` registra `retention_percent`, hash da configuração/corpus, recursos, três rodadas, IDs reconciliados, SLIs/alertas, déficits, métricas ausentes e gates. `select_retention(baseline: BaselineReport, candidates: Sequence[CandidateReport]) -> SamplingDecision` devolve `adopt_auxiliary`, `keep_all` ou `unresolved`; nunca seleciona dados incompletos.
- `sampling_probability(span: CapturedSpan) -> float | None` decodifica o limiar nativo `ot=th` de `trace_state`: completar à direita até 14 dígitos hexadecimais e calcular `(2**56 - threshold) / 2**56`; inválido/ausente na saída auxiliar amostrada retorna `None`. Para essential/unknown sem sampler, `p=1` é proveniência do caminho/corpus integral comprovado, não inferência geral da ausência de `th`. `CandidateReport` agrega probabilidades efetivas, contagens observadas, estimativas `sum(1/p)` e somas de duração `sum(duration/p)` separadas por classe/cenário; não exporta IDs ou `tracestate` cru. Não implementar novo serviço nem mudar SQL/denominadores de SLO.
- As fixtures novas aceitam variante `baseline` ou `candidate_N` por parametrização indireta validada. T1/T2 continuam executadas integralmente na variante baseline100; T4 prova novamente o caminho selecionado, contando IDs conservados sem esperar auxiliares descartados de propósito.

- [ ] **Passo 1:** fixar catálogo auxiliar a partir dos scopes/chaves sintéticos e contratos existentes; implementar partição **por span** no `routing` connector da imagem fixada, com condição equivalente a `classify_span`. Somente auxiliary vai à pipeline auxiliar; destino padrão preserva essential/unknown. Não particionar por trace/resource inteiro nem copiar spans para as duas pipelines.
- [ ] **Passo 2:** criar `traces/essential` e `traces/auxiliary` com batches/exporters `otlphttp/essential` e `otlphttp/auxiliary` distintos e filas independentes; manter logs/métricas no caminho existente. Essenciais/desconhecidos não atravessam sampler. Na auxiliar usar `probabilistic_sampler`, `mode: hash_seed`, `hash_seed: 0`, `sampling_precision: 4`, sem buffer/cache de traces e com retenção candidata explícita; tail sampling compartilhado permanece excluído. Verificar no binário fixado o registro de `ot=th` pelo sampler; não criar atributo livre redundante para taxa nem assumir que `sampling_percentage` é contagem exata de spans retidos.
- [ ] **Passo 3:** fixar capacidades de fila em `items` a partir dos picos de pendência por classe mais um lote máximo observado no baseline; registrar cálculo e valores no relatório. Limitar batches explicitamente e provar o consumo conjunto dentro de `256M/0.25CPU`; não presumir reserva de memória ou prioridade de CPU entre filas do mesmo processo.
- [ ] **Passo 4:** verificar componente/sintaxe na imagem 0.162.0 e documentar o `routing` alpha; fundamento conceitual no livro não comprova segurança de componente/versionamento. Erro/ausência de classificação preserva; condição inválida reprova configuração. Nenhum marcador interno usado pela partição pode vazar aos spans exportados; `tracestate` de amostragem é metadado intencional. Não atualizar imagem/dependências para viabilizar candidato.
- [ ] **Passo 5:** rodar primeiro controle 100% com a topologia candidata e comparar ao baseline integral; registrar custo da partição. Depois comparar 75/50/25 com o mesmo corpus e os mesmos cenários de T3, três rodadas por candidato, sem executar em paralelo.
- [ ] **Passo 6:** criar `test_particao_preserva_main_e_desconhecidos`: lote misto com `main=true`, ERROR, `alert.*`, string `"true"`, chave SQL nova, browser e CI; IDs/atributos de todos os conservados exatamente iguais. Só SQL auxiliar reconhecido pode faltar. Repetir chegada tardia, download/attempt >5 s, pressão/503, erro predominante e prova das filas independentes. Em `test_auxiliares_mesmo_trace_tem_decisao_consistente`, variar ordem/lotes e manter TraceIDs/seed: auxiliares equivalentes do mesmo trace têm a mesma decisão; o principal permanece mesmo no trace com SQL descartado. Mostrar essa incompletude no relatório, sem alegar que todo contexto de um erro foi conservado.
- [ ] **Passo 6a:** criar `test_probabilidade_efetiva_chega_ao_backend`: para auxiliares retidos de 75/50/25%, conferir `p=0.75/0.5/0.25` decodificado de `ot=th` na captura OTLP e em consulta ao OpenObserve; preservar as demais entradas legítimas de tracestate. Prova apenas no sink não basta. Metadado ausente/inválido ou backend que não permite recuperá-lo reprova a redução; manter100 e registrar `unresolved`, sem presumir suporte do OpenObserve. Corpus ou entrada já amostrados, sem proveniência compatível, invalidam a comparação em vez de serem tratados como 100%.
- [ ] **Passo 6b:** criar `test_relatorio_pondera_amostra_e_explica_sobrevies`: fixture analítica exata de 8 essenciais a `p=1` e 2 auxiliares de `10 ms` a `p=0.25` deve reportar 10 observados, estimativa de 16 eventos e soma auxiliar estimada de `80 ms`, sem apresentar 16 como contagem medida. Cobrir `p=0`, NaN e taxa ausente como dados inválidos. Isso testa aritmética, não promete reconstrução exata de uma amostra real. Não publicar percentil misto não ponderado como o da população; manter os SLIs calculados sobre os principais integrais. Conferir também que as perguntas diagnósticas de T2 seguem respondíveis; perda de contexto necessário a uma delas invalida o candidato.
- [ ] **Passo 7:** candidato válido exige, nas três rodadas saudáveis, zero perda de IDs essenciais/desconhecidos, mesmos SLIs/alertas e atributos, zero OOM/restart/refuse/enqueue_failed, fila drenada em até 60 s e limite efetivo intacto. O déficit que ativou T4 precisa desaparecer em todas as rodadas; métricas ausentes invalidam candidato. Casos 503/ACK mantêm as expectativas de T2, sem perda deliberada dos conservados.
- [ ] **Passo 8:** escolher a **maior retenção** válida que elimina o déficit reproduzido; comparar ao controle 100% com os mesmos IDs/workload e registrar deltas/intervalos entre repetições. Não reduzir mais por um ganho secundário de bytes/RSS se retenção maior já satisfizer todos os critérios.
- [ ] **Passo 9:** testes de `select_retention`: 75/50/25 válidos →75; taxas duplicadas válidas equivalentes → mesmo percentual, sem depender da ordem; duplicatas com resultados conflitantes, dado ausente ou corpus divergente → resultado `unresolved`. Candidato sem eliminação do déficit ou com um essencial perdido é rejeitado; nunca compensar perda com melhor desempenho.
- [ ] **Passo 10:** incluir casos em que o controle100 resolve o déficit → `keep_all`, sem afirmar sampling; nenhum candidato válido → `unresolved`, restaurar100%, investigar a causa e não concluir o objetivo enquanto o déficit impedir o aceite. Guardar todos os resultados rejeitados e motivos.
- [ ] **Passo 11:** após preflight, executar `uv run pytest tests/openobserve/test_collector_baseline.py tests/openobserve/test_collector_sampling.py -q --fail-on-skip`. Para comparar, definir `GS_COLLECTOR_BASELINE` como caminho real do relatório T3 e executar `uv run python -m tests.openobserve.collector_baseline --baseline-report "$GS_COLLECTOR_BASELINE" --compare-retention 100 75 50 25 --rounds 3 --output-root relatorios/observabilidade`; validar SHA/corpus/limites antes de reutilizar relatório.
- [ ] **Passo 12:** aplicar em `docker/otel-collector/config.yaml`, sem deploy, somente a configuração escolhida e revisada; em retenção100 retirar o sampler sem efeito e revalidar. Repetir o gate OpenObserve completo no estado final. Atualizar runbook/§3.7 com retenção auxiliar efetiva, seletor, metadado/ponderação da amostra, contexto auxiliar que pode faltar, limites de durabilidade, sinais de saúde da pipeline e motivo; em 100%, declarar coleta integral. Revisão independente confere escolha, segurança e evidência atual, sem pedir confirmação humana genérica por taxa.

**Conclusão/revisão T4:** candidato escolhido pelo critério acima, eventos essenciais/desconhecidos intactos e déficit eliminado com ganho medido, ou estado `unresolved` explicitamente pendente. Não criar volume nem ampliar durabilidade; indisponibilidade prolongada e restart continuam com os limites documentados.

## Integração e encerramento

- [ ] Revisão independente de cada tarefa e revisão integrada no SHA atual; nenhuma evidência de base anterior substitui a validação final.
- [ ] Executar gates do projeto aplicáveis: `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy --no-incremental`, `uv run lint-imports` e o gate OpenObserve completo acima; gate completo/CI e auditoria seguem o contrato do coordenador, sem skips/bypass.
- [ ] Conferir diff restrito, manifests/digests preservados, ausência de segredos, SLIs/alertas iguais e funcionamento das métricas de filesystem já existentes.
- [ ] Entregar SHA efetivamente testado, resultados/comandos, classificação da decisão, evidências e limitações; marcar testes falhos ou não executados com alcance real.
- [ ] Após salvar evidências, aplicar limpeza seletiva do anexo global; preservar recursos em uso, fontes, segredos, untracked e evidências, registrando dono/condição de liberação de qualquer retenção.

Revisão baseada no livro em 04/12/2026: leitura documental das páginas citadas concluída; comandos, testes, baseline, ganho e comportamento acima continuam **não executados** nesta revisão. A evidência anterior de hashes não aprova automaticamente esta nova versão. Nenhum ambiente, cache ou temporário foi criado nesta leitura; somente este plano foi escrito, retido como documento de trabalho sob responsabilidade do coordenador.

## Referências técnicas para o executor

- [Memory limiter 0.162.0](https://github.com/open-telemetry/opentelemetry-collector/blob/v0.162.0/processor/memorylimiterprocessor/README.md): limite suave = rígido − spike, heap versus RSS e backpressure dependente de retry.
- [Tail sampling 0.162.0](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/v0.162.0/processor/tailsamplingprocessor/README.md): estado, late spans e eviction antes de decisão; política `main=true` dentro desse buffer não evita a perda anterior à chegada do evento.
- [Probabilistic sampler 0.162.0](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/v0.162.0/processor/probabilisticsamplerprocessor/README.md) e [routing 0.162.0](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/v0.162.0/connector/routingconnector/README.md): decisão sem estado nos auxiliares e partição por span antes dela.
- [Exporter helper 0.162.0](https://github.com/open-telemetry/opentelemetry-collector/blob/v0.162.0/exporter/exporterhelper/README.md): defaults de fila/retry, falha de enqueue e persistência opcional.
- [Telemetria interna](https://opentelemetry.io/docs/collector/internal-telemetry/): verificar nomes/configuração suportados pela imagem fixada, sem atualizar componentes incidentalmente.
