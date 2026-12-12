# SLOs e alertas no OpenObserve (runbook)

SLOs e alertas de [3.7](../../docs/GoblinShiftPlan.md#s3-7) como código: as consultas em `sql/`, o catálogo em `catalog.py` e um provisionamento idempotente pela API do OpenObserve ([ADR 013](../../docs/adr/013-openobserve-telemetria.md)). Só biblioteca padrão: roda no notebook, pelo túnel SSH, ou no Python 3.12 da VPS.

## O que é provisionado

Todos os nomes começam com `gs-`. O que tem esse prefixo e saiu do catálogo é removido; o resto do OpenObserve não é tocado.

| Alerta | Consulta | Período / avaliação | Destino |
|---|---|---|---|
| `gs-slo-<slo>-aviso` | `queima.sql` sobre `<slo>.eventos.sql`, taxa 2x | 60 min / a cada 5 min | `gs-aviso` |
| `gs-slo-<slo>-urgente` | `queima.sql` sobre `<slo>.eventos.sql`, taxa 4x | 60 min / a cada 5 min | `gs-urgente` |
| `gs-causa-fila-cheia` | `causa-fila-cheia.sql` | 15 min / a cada 5 min | `gs-urgente` |
| `gs-causa-disco` | `causa-disco.sql` (stream de métricas) | 10 min / a cada 5 min | `gs-urgente` |
| `gs-causa-execucao-presa` | `causa-execucao-presa.sql` (span da manutenção) | 10 min / a cada 5 min | `gs-urgente` |
| `gs-causa-fila-parada` | `causa-fila-parada.sql` (span da manutenção) | 10 min / a cada 5 min | `gs-urgente` |
| `gs-causa-retencao-atrasada` | `causa-retencao-atrasada.sql` (span da manutenção, três voltas seguidas de acúmulo) | 10 min / a cada 5 min | `gs-aviso` |
| `gs-causa-limitador-de-exclusoes` | `causa-limitador-de-exclusoes.sql` (span da manutenção) | 10 min / a cada 5 min | `gs-aviso` |
| `gs-causa-exclusao-de-conta-atrasada` | `causa-exclusao-de-conta-atrasada.sql` (span da manutenção) | 10 min / a cada 5 min | `gs-urgente` |
| `gs-causa-auditoria-atrasada` | `causa-auditoria-atrasada.sql` (span da manutenção) | 10 min / a cada 5 min | `gs-aviso` |
| `gs-causa-capacidade-global` | `causa-capacidade-global.sql` (span da manutenção) | 15 min / a cada 5 min | `gs-aviso` |
| `gs-causa-storage-sem-sentinela` | `causa-storage-sem-sentinela.sql` (span da manutenção) | 10 min / a cada 5 min | `gs-aviso` |
| `gs-causa-limitador-de-ausentes` | `causa-limitador-de-ausentes.sql` (span da manutenção) | 10 min / a cada 5 min | `gs-aviso` |
| `gs-causa-objetos-ausentes` | `causa-objetos-ausentes.sql` (span da manutenção) | 10 min / a cada 5 min | `gs-aviso` |
| `gs-causa-objetos-ilegiveis` | `causa-objetos-ilegiveis.sql` (span da manutenção) | 10 min / a cada 5 min | `gs-aviso` |
| `gs-causa-arquivos-nao-removidos` | `causa-arquivos-nao-removidos.sql` (span da manutenção) | 10 min / a cada 5 min | `gs-aviso` |
| `gs-causa-varredura-falhou` | `causa-varredura-falhou.sql` (span da manutenção, três voltas ou mais) | 10 min / a cada 5 min | `gs-aviso` |
| `gs-causa-temporarios-no-storage` | `causa-temporarios-no-storage.sql` (span da manutenção, três voltas ou mais) | 10 min / a cada 5 min | `gs-aviso` |
| `gs-causa-ciclos-falhando` | `causa-ciclos-falhando.sql` (span da manutenção, três voltas ou mais) | 10 min / a cada 5 min | `gs-urgente` |
| `gs-causa-capacidade-divergente` | `causa-capacidade-divergente.sql` (contadores de eventos) | 10 min / a cada 5 min | `gs-aviso` |
| `gs-causa-sem-reserva` | `causa-sem-reserva.sql` (contadores de eventos) | 10 min / a cada 5 min | `gs-aviso` |
| `gs-causa-login-anonimo-no-teto` | `causa-login-anonimo-no-teto.sql` (contadores de eventos, um evento basta) | 10 min / a cada 5 min | `gs-aviso` |
| `gs-causa-executor-nao-iniciou` | `causa-executor-nao-iniciou.sql` (span `attempt`, três tentativas ou mais) | 10 min / a cada 5 min | `gs-urgente` |
| `gs-causa-entrada-adulterada` | `causa-entrada-adulterada.sql` (span `attempt` ou `maintenance.cycle`, um evento basta) | 10 min / a cada 5 min | `gs-urgente` |
| `gs-causa-google-sem-auth-time` | `causa-google-sem-auth-time.sql` (evento amplo do callback, um evento basta) | 10 min / a cada 5 min | `gs-aviso` |
| `gs-causa-imagem-executor-ausente` | `causa-imagem-executor-ausente.sql` (span da manutenção, uma volta basta) | 10 min / a cada 5 min | `gs-urgente` |
| `gs-causa-sonda-imagem-falhou` | `causa-sonda-imagem-falhou.sql` (span da manutenção, dez voltas ou mais) | 10 min / a cada 5 min | `gs-aviso` |
| `gs-causa-api-saturada` | `causa-api-saturada.sql` (span `api.saturation`, recusas em três minutos ou mais) | 10 min / a cada 5 min | `gs-urgente` |
| `gs-causa-manutencao-sem-ciclo` | `causa-manutencao-sem-ciclo.sql` (ausência do span da manutenção) | 30 min / a cada 5 min | `gs-urgente` |
| `gs-causa-sem-traces` | `causa-sem-traces.sql` (ausência de eventos no stream) | 30 min / a cada 5 min | `gs-urgente` |
| `gs-causa-borda-sem-ip-real` | `causa-borda-sem-ip-real.sql` (stream de logs `edge_refusals`, 429 da borda com IP privado ou faixa da Cloudflare) | 10 min / a cada 5 min | `gs-urgente` |
| `gs-causa-borda-limitando` | `causa-borda-limitando.sql` (stream de logs `edge_refusals`, 5+ clientes distintos em 3+ min) | 10 min / a cada 5 min | `gs-aviso` |
| `gs-causa-webhooks-atrasados` | `causa-webhooks-atrasados.sql` (span da manutenção, backlog atrasado ou falha de despacho em 3+ voltas) | 10 min / a cada 5 min | `gs-aviso` |
| `gs-causa-webhooks-falhando` | `causa-webhooks-falhando.sql` (span `webhook.delivery`, 5+ falhas definitivas exceto SSRF) | 15 min / a cada 5 min | `gs-aviso` |
| `gs-causa-webhooks-ssrf-bloqueado` | `causa-webhooks-ssrf-bloqueado.sql` (span `webhook.delivery`, 3+ bloqueios SSRF) | 15 min / a cada 5 min | `gs-aviso` |
| `gs-heartbeat` | `heartbeat.sql`, sempre verdadeiro (stream de métricas) | 60 min / a cada 60 min | `gs-heartbeat` |

### Dashboards provisionados (`dashboards.py`)

O `provision` também converge os dashboards com prefixo `gs-` via API `/api/{org}/dashboards` (cria, atualiza no lugar quando o conteúdo muda, mantém intacto na 2ª execução idempotente, remove órfãos `gs-*` e nunca toca dashboards sem o prefixo). Todos os painéis leem apenas colunas declaradas no schema (`TRACE_COLUMNS`, `LOG_COLUMNS` e `service_name='goblinshift-ci'`).

| Dashboard | Conteúdo |
|---|---|
| `gs-slos-e-queima` | SLIs dos três SLOs (`aceitacao`, `execucao`, `download`), séries de bons/ruins e falhas por `error_code` |
| `gs-borda-e-pos-abertura` | Recusas 429 na borda (`edge_refusals`), saturação da API (`503`), tetos de login/auth, capacidade global e ciclos falhando |
| `gs-webhooks-e-ci` | Desfechos/latência/SSRF de `webhook.delivery`, backlog de webhooks na manutenção e eventos OTLP da CI (`goblinshift-ci`) |

`<slo>` é `aceitacao` (meta 99,5%), `execucao` (99%) ou `download` (99,5%). Os critérios de elegível e bom estão comentados em cada `<slo>.eventos.sql`.

**Queima em duas janelas.** O alerta dispara quando a última hora **e** os últimos 15 minutos queimam o orçamento a 2x (aviso) ou 4x (urgente) o ritmo permitido. Com meta `1 - 1/N`, isso é `ruins * N >= taxa * elegíveis` em cada janela, em inteiros. Cada janela só conta com um mínimo de elegíveis (aceitação e download: 101 na hora e 26 nos 15 min; execução: 51 e 13), escolhido para que **uma falha isolada nunca dispare** (`tests/openobserve/test_catalog.py` confere isso para cada SLO e nível). Com pouco tráfego, a queima simplesmente não dispara: é o comportamento pedido em 3.7.

**Ausência.** `gs-causa-manutencao-sem-ciclo` e `gs-causa-sem-traces` disparam com a contagem em zero, ao contrário das outras causas. O heartbeat prova que o OpenObserve avalia alertas e alcança a internet; estes dois provam que os traces que os outros alertas leem continuam chegando. O período de 30 min passa da suspensão da manutenção pelas sondas da aceitação ([ADR 017](../../docs/adr/017-aceitacao-suspende-a-manutencao.md)).

**Silêncio.** Depois de notificar, o urgente fica quieto por 60 min e o aviso por 180 min; a fila cheia por 60 min e o disco por 240 min. Das outras causas: execução presa, exclusão atrasada, ciclos falhando, executor que não inicia, borda sem IP real e as duas de ausência, 60 min; limitador de exclusões, auditoria atrasada, as cinco da varredura de ausentes, temporários no storage, arquivos não removidos, capacidade divergente, sem reserva e borda limitando, 180 min; capacidade global, 240 min.

### O evento de término da Run

O SLO de execução lê o span `run.finished`, que o worker, a manutenção, a API e o `gs-admin` emitem quando uma Run chega a estado terminal (`goblinshift.runs.finished`): publicação, falha da receita, parada confirmada, `INFRA_POISON` no claim, `QUEUE_EXPIRED` e prazo vencido pela manutenção, e cancelamento de Run ainda na fila (pela pessoa usuária, por `DELETE /me` ou por `gs-admin block`/`request-deletion`). O span é raiz do próprio trace. A emissão acontece depois do commit e da liberação dos usos, ao menos uma vez por Run: quem emite grava `run.finished_reported_at` logo depois, e a manutenção (passo `report_unreported_finishes`, contagem `finishes_reported` no ciclo) reemite as Runs terminais sem a marca entre 5 min e 24 h depois do término. Assim, o worker que cai entre o commit e a emissão não tira a Run do SLO. A garantia vale até a fila de exportação (o span pode se perder se o processo cair antes do flush do lote), e a duplicata é possível: o processo que cai entre emitir e marcar, a marca que não se grava depois de emitir, ou a Run terminada pelo código anterior na janela do deploy (até a troca da API, do worker e da manutenção), sai duas vezes. Se a emissão falhar, a Run não é afetada, o log registra `evento de término da execução perdido` com o `run_id` e a varredura tenta de novo no ciclo seguinte, dentro das 24 h. Se só a marca falhar, o evento já saiu: o log registra `término da execução emitido sem a marca; a varredura vai repeti-lo` com o `run_id`, e a varredura o emite de novo (duplicata, não perda). A Run cancelada sai com `run.state = canceled` e `slo.execution.eligible = false`: a consulta a deixa fora do SLO. A Run que termina `INPUT_TAMPERED` (entrada adulterada no storage, ADR 054) sai elegível, mas a consulta a exclui pelo `error.code`: não conta no numerador nem no denominador, e o sinal dela é o alerta `gs-causa-entrada-adulterada`. Contrato, conferido por `tests/runs/test_run_finished_event.py` contra a consulta:

| Atributo | Valor |
|---|---|
| nome do span | `run.finished` (instantâneo, no momento da emissão) |
| `main` | `true` |
| `slo.execution.eligible` | `true` se a Run tem até 10 arquivos e 50 MiB de entrada e não foi cancelada pela pessoa usuária |
| `error.code` | código do catálogo de 1.6 no estado final, ausente em `succeeded` |
| `run.duration_ms` | do início da primeira tentativa até o estado terminal; ausente se nunca começou |
| `run.state` | estado final (`succeeded`, `failed`, `canceled`, …) |
| `run.attempts`, `run.queue_wait_ms`, `run.input_count` | claims, espera na fila até o primeiro claim (ausente se nunca começou) e número de entradas |
| `run_id`, `recipe_id`, `recipe_version`, `user.hash` | identificação, sem PII: a conta só pelo HMAC do `owner_id` |

### O evento por volta da manutenção

As causas da manutenção leem o span `maintenance.cycle` (`goblinshift.entrypoints.maintenance.run_cycles`), emitido a cada volta (30 s) com as contagens dos ciclos: o de execuções e arquivos, o de contas e, com o `executor_ctl`, a sonda da imagem. Contrato, conferido por `tests/runs/test_maintenance_cycle_event.py` e `tests/runs/test_maintenance_history.py`:

| Atributo | Valor |
|---|---|
| nome do span | `maintenance.cycle`, do começo ao fim da volta |
| `main` | `true` |
| `maintenance.failed_cycles` | ciclos que falharam na volta: os que levantaram exceção e os que tiveram algum passo falho (o span fica com status de erro; a mensagem só no log; causa `gs-causa-ciclos-falhando`) |
| `maintenance.steps_failed` | passos do ciclo de execuções e arquivos que levantaram exceção na volta (log `passo da manutenção falhou`, com o passo, o tipo e o SQLSTATE; cada sub-etapa da retenção é um passo com o próprio nome, como `purge_deleted_objects`, `anonymize_finished_runs` ou `delete_old_runs`); os outros passos seguem e as contagens do passo falho ficam fora do span, exceto as da varredura de ausentes, que ficam mesmo na perda de conexão (`maintenance.missing_sweep_failed`) |
| `maintenance.account_steps_failed` | passos do ciclo de contas que levantaram exceção na volta (mesmo log `passo da manutenção falhou`, com `step` igual ao nome da contagem do passo, como `accounts_purged` ou `login_states_removed`), mais `1` se a purga falhou em alguma conta ou num cancelamento que não foi disputa de trava (a disputa com o worker fica só em `maintenance.accounts_cancel_failed`); os outros passos seguem, inclusive o alerta da exclusão atrasada, e as contagens do passo falho ficam fora do span. Contagem separada de `maintenance.steps_failed`, que é do ciclo de execuções |
| `maintenance.accounts_purge_failed` | contas cuja purga levantou exceção na volta (log `purga da conta falhou`, com `user_id`, o tipo e o SQLSTATE); as contas seguintes continuam a purga, e a que falhou volta num ciclo seguinte, porque a fila anda pela tentativa mais antiga |
| `maintenance.accounts_cancel_failed` | contas com Run não terminal cujo cancelamento pela purga levantou exceção na volta (log `purga: cancelamento falhou`, com `user_id`, o tipo e o SQLSTATE); a conta volta num ciclo seguinte, porque a fila anda pela tentativa mais antiga. Só a disputa de trava fica fora de `maintenance.account_steps_failed` e de `maintenance.failed_cycles`: com o worker segurando a Run, cada conta espera até o `lock_timeout` da conexão (`db_lock_timeout_ms`, padrão de 2 000 ms) e desiste com SQLSTATE `55P03`, ou estoura o `statement_timeout` (`57014`), o que se resolve num ciclo seguinte; só preocupa se a mesma conta persistir por vários ciclos. Qualquer outra falha (permissão `42501`, bug, erro do storage) também conta em `maintenance.account_steps_failed` e cai em `gs-causa-ciclos-falhando`. A perda de conexão no cancelamento derruba o ciclo, como nos outros passos |
| `maintenance.steps_skipped` | passos do ciclo de execuções e arquivos não tentados na volta: os de banco depois de uma falha de conexão (log `banco inalcançável; passos de banco pulados nesta volta`) e os que ficaram para trás com a parada pedida (log `parada pedida; passos restantes pulados`); as contagens deles ficam fora do span |
| `maintenance.executor_image_missing` | `1` se o daemon respondeu que não tem a imagem de `GS_EXECUTOR_IMAGE`, `0` se tem ou se a sonda falhou (causa `gs-causa-imagem-executor-ausente`) |
| `maintenance.executor_image_probe_failed` | `1` se a sonda não obteve resposta, `0` se obteve; não conta em `maintenance.failed_cycles` (causa `gs-causa-sonda-imagem-falhou`) |
| `maintenance.runs_stuck_stopping` | Runs em `stopping` há mais de 10 min desde o pedido de parada (`run.stop_requested_at`, gravado na transição; sem ele, o primeiro entre o cancelamento e o prazo) |
| `maintenance.queue_stalled_runs` | Runs elegíveis há mais de 10 min (`queued`, ou `running` em `retry_wait`) quando nenhuma tentativa aberta tem o lease em dia; com o worker ocupado numa Run longa, `0`. Lida por `gs-causa-fila-parada` |
| `maintenance.retention_backlog_growing` | voltas seguidas em que algum acúmulo da retenção (`runs_to_delete`, `uploads_to_delete`, `idempotency_records_expired`) cresceu; volta sem a contagem ou sem crescimento zera a sequência daquele acúmulo, e reiniciar a manutenção zera todas. `request_windows` fica de fora: conta também as janelas vivas e cresce com o tráfego. A partir de 3, o log `retenção acumulando` traz `alert = retention_backlog_growing`, `backlogs` (os que crescem) e `cycles`. Lida por `gs-causa-retencao-atrasada` |
| `maintenance.purge_limit_reached` | `1` se o limitador cortou o expurgo da volta, `0` se não |
| `maintenance.accounts_deletion_overdue` | contas com `DELETE /me` pedido há 20 h ou mais |
| `maintenance.audit_events_removed` | eventos de auditoria com mais de 90 dias apagados na volta: lotes repetidos até um vir incompleto ou passar o prazo de 20 s, cada um na sua transação; o que sobra fica para a volta seguinte |
| `maintenance.audit_events_overdue` | eventos de auditoria com mais de 91 dias depois da retenção da volta (log `retenção da auditoria atrasada`, `alert = audit_retention_behind`; causa `gs-causa-auditoria-atrasada`) |
| `maintenance.login_states` | linhas de `login_state` depois da limpeza da volta, vivas ou não: o crescimento de logins anônimos antes do teto de 20 000 estados vivos (`gs-causa-login-anonimo-no-teto`) |
| `maintenance.audit_events_estimated` | tamanho estimado do `audit_event` pelas estatísticas do `pg_class` (`reltuples`), sem varrer a tabela; `0` antes do primeiro ANALYZE |
| `maintenance.storage_global_reserved_bytes`, `maintenance.storage_global_max_bytes` | o pool global do livro-razão (ADR 024) |
| `maintenance.runs_to_anonymize`, `maintenance.outputs_to_anonymize`, `maintenance.runs_to_delete`, `maintenance.idempotency_records_expired`, `maintenance.uploads_to_anonymize`, `maintenance.uploads_to_delete`, `maintenance.incomplete_uploads_to_expire`, `maintenance.artifacts_to_expire`, `maintenance.objects_to_purge`, `maintenance.reservations_to_remove` | o que a retenção de 1.7 ainda deve: tamanho do acúmulo depois da volta. Os vencidos (`*_to_expire`) e as reservas liberadas há 90 dias contam o que o lote da volta não alcançou; `objects_to_purge` conta todo objeto em `delete_requested`, inclusive o que um download aberto ainda segura |
| `maintenance.objects_missing_checked`, `maintenance.objects_missing_absent`, `maintenance.objects_missing_unreadable`, `maintenance.objects_marked_missing` | a varredura de objetos ausentes da volta: conferidos no disco, ausentes, ilegíveis (`stat` com erro que não é ausência; o objeto fica como está; causa `gs-causa-objetos-ilegiveis`) e marcados `missing` (causa `gs-causa-objetos-ausentes`) |
| `maintenance.missing_sweep_skipped` | `1` se faltou a sentinela de montagem e nada foi conferido (causa `gs-causa-storage-sem-sentinela`) |
| `maintenance.missing_governor_tripped` | `1` se o limitador travou o lote e nada foi marcado: mais da metade ausente, um lote pequeno (abaixo de 10) inteiro ausente a partir de dois, ou ilegível junto com ausente (causa `gs-causa-limitador-de-ausentes`) |
| `maintenance.missing_sweep_failed` | `1` se a varredura falhou na volta (log `varredura de ausentes falhou` com o traceback); o resto do ciclo segue, exceto na perda de conexão, que também conta em `maintenance.steps_failed` e `maintenance.failed_cycles` e pula os passos de banco restantes (ADR 053; causa `gs-causa-varredura-falhou`) |
| `maintenance.tmp_parts_sweep_failed` | `1` se a limpeza dos temporários `.part` falhou na volta (diretório ilegível ou arquivo que não saiu; log `limpeza de temporários falhou` no diretório ou `temporário não removido` num arquivo); o resto do ciclo segue (causa `gs-causa-temporarios-no-storage`) |
| `maintenance.tmp_parts_removed`, `maintenance.tmp_parts`, `maintenance.tmp_parts_bytes` | temporários apagados na volta, restantes e bytes restantes no diretório. Sem alerta: o restante inclui upload em curso, e só a falha da limpeza importa |
| `maintenance.purge_files_not_removed` | arquivos do expurgo e dos uploads incompletos que ficaram no disco na volta, depois da transação que os tirou de uso; soma dos dois passos, e a contagem de um fica mesmo se o outro falhar. A chave fica na outbox, e a volta seguinte a repete (`maintenance.file_removals_pending`). Sai `0` também quando os dois passos não rodaram ou falharam: confira `maintenance.steps_failed` antes de ler o zero como disco limpo |
| `maintenance.candidates_left_on_disk` | candidatos descartados que o disco recusou apagar na volta; cada um no log `arquivo não removido do disco`, com a chave, e na outbox, como os do expurgo |
| `maintenance.file_removals_retried`, `maintenance.file_removals_retry_failed` | chaves da outbox de remoção (`file_removal`, com mais de 1 min) que a volta tirou do disco, e as que o disco recusou de novo |
| `maintenance.file_removals_pending` | chaves na outbox de remoção depois da volta: arquivos que saíram do banco e ainda não do disco. Três voltas ou mais com pendência no período disparam `gs-causa-arquivos-nao-removidos` |
| `maintenance.webhooks_pending`, `maintenance.webhooks_overdue`, `maintenance.webhooks_dispatch_failed` | backlog de entregas de webhooks (`PENDING`), entregas vencidas há mais de 5 min e falhas do sub-tick de despacho na volta; três voltas ou mais com atraso ou falha disparam `gs-causa-webhooks-atrasados` |
| `maintenance.<etapa>` | o que cada etapa fez na volta (`runs_deleted`, `runs_anonymized`, `file_rows_deleted`, `objects_purged`, `leases_reconciled`, …) |
| `duration_ms` | duração da volta |

Sem PII: só contagens e bytes. As chaves de storage ficam só no log da manutenção.

### Contadores de eventos do log

Os logs dos containers não são exportados. Cada evento com o campo `alert` no log soma 1 no atributo `alert.<evento>` do span em curso (`goblinshift.platform.telemetry.AlertEventCounter`, ligado em `configure_logging`): o `maintenance.cycle` na manutenção, o evento amplo da requisição na API e o `attempt` no worker. Só o nome e a contagem saem; os IDs e as chaves ficam no log. Sem span gravando (uma CLI, por exemplo), o evento fica só no log.

| Atributo | Quem emite | Causa |
|---|---|---|
| `alert.capacity_divergence`, `alert.capacity_over_max` | manutenção | `gs-causa-capacidade-divergente` |
| `alert.upload_without_reservation` | API | `gs-causa-sem-reserva` |
| `alert.run_without_reservation` | worker | `gs-causa-sem-reserva` |
| `alert.login_state_cap` | API (início de login recusado no teto de estados vivos) | `gs-causa-login-anonimo-no-teto` |
| `alert.login_failure_audit_cap` | API (`LOGIN_FAILED` sem conta acima do teto por minuto, só no log) | `gs-causa-login-anonimo-no-teto` |
| `alert.purge_file_not_removed` | worker (chave reservada na cópia de saída que não chegou ao banco nem à outbox; nada repete a remoção). As remoções da manutenção, do cancelamento e do fim da tentativa passam pela outbox e não emitem o evento | `gs-causa-arquivos-nao-removidos` |
| `alert.executor_start_failed` | worker (start recusado ou área de trabalho não criada) | `gs-causa-executor-nao-iniciou` |
| `alert.google_auth_time_missing` | API (callback do Google sem o claim `auth_time`) | `gs-causa-google-sem-auth-time` |
| `alert.input_tampered` | worker (entrada que o storage devolve adulterada) e manutenção (symlink ou diretório no lugar de um objeto, achado pela varredura de ausentes; no span `maintenance.cycle`) | `gs-causa-entrada-adulterada` |

Os outros eventos `alert=` também somam, mas só são emitidos dentro da manutenção, e as causas deles leem as contagens do `maintenance.cycle`. `tests/openobserve/test_catalog.py` reprova evento sem alerta no catálogo e alerta que não lê o próprio evento.

Fora de span: a Run encerrada por `INFRA_POISON` no claim (`runs/worker/claim.py`) remove candidatos antes do span `attempt`, e uma falha nessa remoção fica só no log `arquivo não removido do disco` do worker.

### Roteiro das causas da manutenção

- **Execução presa em `stopping`.** O executor não confirmou a parada. Na VPS: `sudo systemctl status goblinshift-executor-ctl` e o log da manutenção (`executor sem inspeção` ou `executor não confirmou a parada`, com o `run_id` e o `attempt_id`). Com o `executor-ctl` de pé, `docker ps --filter name=gs-` mostra o container; a manutenção para e remove sozinha quando o Runner responde. Não apague linhas à mão: a Run termina pela reconciliação.
- **Fila parada** (`gs-causa-fila-parada`). Há Run esperando claim há mais de 10 min e nenhuma tentativa viva: o worker não está pegando a fila. Com pouco tráfego, o SLO de execução não avalia e `gs-causa-sem-traces` não dispara, porque a API e a manutenção seguem emitindo. Na VPS: `sudo docker ps --all --filter name=goblinshift-worker` e `sudo docker logs --tail 100 goblinshift-worker-1` (o `worker pronto` da subida e o que veio depois). Container parado volta com `sudo docker start goblinshift-worker-1`. De pé e sem claim, confira o `executor-ctl` (`sudo systemctl status goblinshift-executor-ctl`) e o log do worker sobre o `LISTEN goblinshift_runs`: sem ele o worker segue no polling, mais lento, mas segue. A Run vence em `QUEUE_EXPIRED` 2 h depois da aceitação, e o que estiver na fila nesse prazo se perde: aja antes, e não mexa nas linhas à mão.
- **Retenção acumulando** (`gs-causa-retencao-atrasada`). Um acúmulo da retenção cresceu por três voltas seguidas sem exceção na retenção (um passo que falha só zera a sequência do próprio acúmulo, e a volta cai em `gs-causa-ciclos-falhando`): o lote da volta não acompanha a entrada, ou uma linha presa por trava segura o lote. O log `retenção acumulando` diz qual em `backlogs`. Compare a contagem com a de remoção da mesma volta no span (`runs_deleted`, `file_rows_deleted`, `idempotency_records_removed`): remoção no teto do lote com o acúmulo subindo é entrada maior que o lote, e passa sozinha quando o pico acaba; remoção em zero com o acúmulo subindo é trava ou erro silencioso, e aí vale `pg_stat_activity` no banco atrás de transação longa (`state = 'idle in transaction'`). Não apague linhas à mão: a volta seguinte retoma do banco. Silêncio de 3 h: repetição depois disso é atraso que não se resolveu.
- **Limitador de exclusões.** Mais de 500 objetos ou 2 GiB pedidos para exclusão de uma vez. Legítimo depois de um `DELETE /me` grande ou de um dia de muito tráfego vencendo junto: as voltas seguintes terminam o serviço. Suspeito se não houver causa: pare a manutenção (`sudo docker stop goblinshift-maintenance-1`), investigue antes de deixar apagar e religue com `sudo docker start goblinshift-maintenance-1`.
- **Exclusão de conta atrasada.** A purga não termina em 20 h, quase sempre porque a conta tem Run não terminal (a purga espera) ou um ciclo de contas falhando (log `ciclo de manutenção falhou` com `cycle = contas`, ou `purga da conta falhou` com o `user_id` da conta que não sai). Resolva antes das 24 h prometidas no aviso de privacidade.
- **Auditoria atrasada.** Há eventos de auditoria com mais de 91 dias: a entrada passou do que o laço da retenção apaga em 20 s por volta, ou o passo `audit_events_removed` está falhando (log `passo da manutenção falhou` com `step = audit_events_removed`). Compare `maintenance.audit_events_removed` com `maintenance.audit_events_estimated` ao longo das voltas: se a remoção não alcança, a causa é volume (procure a origem dos eventos antes de mexer no prazo ou no lote). O aviso de privacidade promete 90 dias.
- **Storage sem a sentinela** (`gs-causa-storage-sem-sentinela`). Falta `.goblinshift-storage` na raiz dos objetos, quase sempre o filesystem `/srv/goblinshift/storage` desmontado (`mountpoint /srv/goblinshift/storage`; o fstab usa `nofail`). Nada é marcado `missing`, mas a aplicação grava no disco do sistema. Monte o filesystem e reimplante. Só depois de conferir a montagem, a sentinela também pode ser gravada à mão com `deploy/storage-mark.sh` (leia o aviso de perigo no cabeçalho do script: não rode da cópia em `/srv/goblinshift/app`), que recusa sem montagem. Logo depois do primeiro deploy que trouxe a sentinela, o aviso para sozinho.
- **Limitador de ausentes** (`gs-causa-limitador-de-ausentes`). A varredura achou ausentes demais num lote e não marcou nada: o log `limitador de ausentes acionado` traz conferidos, ausentes e ilegíveis. Com ilegíveis, o disco devolve erro: veja `dmesg` e o filesystem antes de qualquer coisa. Sem ilegíveis, confira se o storage montado é o certo. Se é, e o banco foi restaurado de propósito de um backup mais antigo que os arquivos (3.8), desligue o limitador até a varredura dar a volta: defina `GS_MISSING_SWEEP_MAX_ABSENT_RATIO=1` como variável no recurso da aplicação no Coolify (o `deploy/coolify/app.json` a repassa à manutenção) e publique; erro de disco junto com ausente continua travando. Depois remova a variável e publique de novo para voltar ao normal.
- **Objetos marcados missing** (`gs-causa-objetos-ausentes`). Arquivos sumiram do storage montado, abaixo do limitador. Esperado depois de restaurar o banco; fora disso, investigue o que apagou arquivos fora do expurgo. `missing` é final, e a reserva do objeto já foi liberada.
- **Objetos ilegíveis** (`gs-causa-objetos-ilegiveis`). O `stat` falhou com erro que não é ausência; o objeto fica como está e a varredura volta nele na próxima passada. O log `objetos ilegíveis no storage` traz `errnos` (contagem por errno) e `sample` (até 5 chaves com o errno de cada). `EIO` indica o disco: veja `dmesg` e o filesystem antes de qualquer coisa, porque o storage não tem backup. `EACCES` indica dono ou permissão do caminho, quase sempre depois de mexer no filesystem à mão. Esta causa só vê erro no `stat` de objeto: sentinela ilegível derruba a varredura antes disso e aparece em `gs-causa-varredura-falhou`.
- **Arquivos não removidos** (`gs-causa-arquivos-nao-removidos`). A remoção depois do commit falha em três voltas ou mais: a chave está na outbox `file_removal`, e a manutenção a repete a cada volta, mas o disco continua recusando. O arquivo fica no disco e passa da retenção prometida. Cada falha está no log `arquivo não removido do disco`, com `storage_key`, o `errno` (`EIO` é o disco, `EACCES` é permissão) e o traceback sem a mensagem; `SELECT storage_key, requested_at FROM file_removal ORDER BY requested_at` lista o que espera. Corrija a causa (disco ou permissão): a volta seguinte remove o arquivo e tira a linha, sem nada à mão. O evento `alert.purge_file_not_removed` sozinho vem do worker, de chave reservada que não chegou ao banco nem à outbox: nada a repete, então apague a chave à mão, conferindo antes que nenhuma linha de `stored_object` aponta para ela.
- **Capacidade global perto do teto.** As reservas passam de 85% dos 20 GiB do ambiente. Veja as contas que mais ocupam (`gs-admin usage --user <id>`; `gs-admin set-limits` ajusta o teto de uma conta) e o disco do storage; se o uso é legítimo, suba o teto do pool global. Nunca passe do espaço real do filesystem do storage (`df -B1 /srv/goblinshift/storage`), nem desça abaixo do já reservado (o banco recusa). Confira que o comando devolveu exatamente uma linha, com o valor novo:

  ```bash
  psql_gs() { sudo docker exec -i goblinshift-postgres-1 psql -U goblinshift -d goblinshift -v ON_ERROR_STOP=1 "$@"; }
  bytes=$((30 * 1024 * 1024 * 1024))   # teto novo, em bytes
  psql_gs -v bytes="$bytes" <<'SQL'
  UPDATE capacity_pool SET max_amount = :'bytes' WHERE scope = 'global' AND resource = 'storage_bytes' RETURNING max_amount;
  SQL
  ```
- **Varredura falhando** (`gs-causa-varredura-falhou`). O log `varredura de ausentes falhou` traz o traceback. Erro de banco tende a passar sozinho; erro de leitura da sentinela indica o filesystem do storage, e aí vale o mesmo roteiro de objetos ilegíveis. O resto do ciclo continua rodando, exceto na perda de conexão com o banco (ADR 053): aí a volta também conta em `gs-causa-ciclos-falhando` e pula os passos de banco restantes.
- **Temporários no storage** (`gs-causa-temporarios-no-storage`). A limpeza dos `.part` que uma queda deixou no storage falhou em três voltas ou mais. Eles ficam fora do livro-razão e do backlog de arquivos, então, sem a limpeza, o disco enche sem que nenhuma cota perceba. O log `limpeza de temporários falhou` traz o `errno` e o traceback do diretório, sem a mensagem; a falha de um arquivo sai como `temporário não removido`, com o nome em `tmp_part` e o `errno`. Veja `mountpoint /srv/goblinshift/storage`, o dono e a permissão do diretório de temporários e `dmesg` (`errno` `EIO` é o disco, `EACCES` é permissão, quase sempre depois de mexer à mão). Corrigida a causa, a volta seguinte apaga o que passou do prazo. A limpeza só usa o storage e roda mesmo com o banco inalcançável, quando os passos de banco da volta são pulados. Se for urgente liberar espaço, apague à mão só `.part` antigos: um `.part` recente pode ser upload em curso. Não há limiar sobre `maintenance.tmp_parts_bytes`, porque ele inclui esses uploads.
- **Ciclos falhando** (`gs-causa-ciclos-falhando`). Dois logs levam a este alerta. `ciclo de manutenção falhou` traz `cycle` (`execuções` ou `contas`) e o traceback: o ciclo inteiro caiu, e as contagens dele faltam no span. `passo da manutenção falhou` traz `step` (o passo do ciclo de execuções, como `reconcile_expired_leases` ou `measure`, ou o do ciclo de contas, como `accounts_purged`), `error_type` e `sqlstate`, sem a mensagem do banco: os outros passos rodaram, e só as contagens do passo falho faltam no span (a varredura de ausentes mantém as dela mesmo na perda de conexão). `purga da conta falhou` traz `user_id`, `error_type` e `sqlstate`: as outras contas seguiram. Com o banco inalcançável, o primeiro passo que falha por conexão faz a volta pular os passos de banco restantes (log `banco inalcançável; passos de banco pulados nesta volta`, com `failed_step` e `skipped`; contagem `maintenance.steps_skipped`). Enquanto a falha durar, as causas que dependem das contagens que faltam não valem como sinal de que está tudo bem. Corrija a causa no banco ou no storage; a volta seguinte retoma sozinha. Publicar a infraestrutura com o banco fora por 90 s ou mais dispara este alerta (três voltas de 30 s): é esperado se ele parar sozinho com o banco de volta.
- **Capacidade divergente** (`gs-causa-capacidade-divergente`). Os logs `livro-razão de capacidade divergente` (`pools_corrected`, `objects_adopted`, `adoptions_refused`) e `livro-razão acima do teto do pool` trazem o tamanho. A reconciliação regrava o pool sozinha; o que pede investigação é a origem, porque uma reserva deixou de ser gravada ou liberada. Adoção recusada ou pool acima do teto voltam a cada volta até a capacidade ser ajustada.
- **Login anônimo no teto** (`gs-causa-login-anonimo-no-teto`). O log `login: teto de estados vivos, início recusado` (`alert = login_state_cap`, no máximo um por minuto por processo) diz que a tabela `login_state` chegou a `MAX_LIVE_LOGIN_STATES` (20 000) estados vivos: todo início de login novo recebe a recusa genérica até os estados vencerem (10 min). Quem já estava no provedor termina o login. Uma enxurrada de muitas origens é a causa provável, porque o `limit_req` do Nginx segura cada cliente: confira `maintenance.login_states` ao longo das voltas e o log de acesso do Nginx em `/auth/login/`. Não apague estados à mão para abrir vaga: os vivos são logins em curso. O log `login: teto da auditoria de falha sem conta, evento só no log` (`alert = login_failure_audit_cap`) diz que passaram de 30 recusas sem conta no minuto (callback forjado ou falha no provedor): as seguintes ficam só no log, com o `request_id`, e o código de referência delas não acha evento na auditoria. A recusa de conta conhecida continua sempre auditada. Se a falha é do provedor (log `login <provedor> recusado: <tipo>` em massa), confira o provedor antes de suspeitar de ataque.
- **Sem reserva** (`gs-causa-sem-reserva`). O log `upload sem reserva de capacidade` traz `upload_id` (API) e `publicação sem reserva de capacidade` traz `run_id` (worker). A operação seguiu e a reconciliação adota o objeto. Isso só cabe a upload ou Run anteriores à migração 0006; se o registro for mais novo, é defeito.
- **Executor não inicia** (`gs-causa-executor-nao-iniciou`). Em três tentativas ou mais, o executor não chegou a rodar, e as Runs terminam em `INFRA_POISON`. São duas causas, e o log do worker diz qual: o `executor-ctl` recusou o start (log `executor não iniciou`) ou o worker não conseguiu criar a área de trabalho da tentativa antes do start (log `área de trabalho falhou`, com `alert = executor_start_failed`). Os dois trazem `run_id`. Na recusa do start, o log `executor não iniciou` traz no campo `error_reason` o código do motivo (entre outros, `docker_unavailable`, `image_not_allowed`, `work_area_dirty`, `work_dir_missing`, `foreign_container`, `unavailable`, `invalid_response` e `internal_error`; a lista não é fechada): leia o motivo antes de agir. Com `busy`, o `executor-ctl` desistiu sem tocar no Docker nem na área por um de dois motivos: esperou 5 s pelo lock da área (que `start` e `remove` disputam, e que o `stop` toma para remover um container `created`) e outra operação está travada lá dentro, ou já tinha 16 conexões abertas (teto de qualquer operação), quase sempre pelo mesmo travamento. Veja `sudo journalctl -u goblinshift-executor-ctl --since "-30 min"`: a requisição que segura o lock é a que não fecha (sem a linha `request` dela) ou fecha com `duration_ms` alto. Quase sempre é um comando do Docker travado (confira `sudo docker ps` e `sudo systemctl status docker`, cada chamada ao CLI tem prazo de 30 s) ou a remoção demorada de uma área com saídas grandes no `remove`; o `busy` some sozinho quando ela termina. Se não terminar, reiniciar o serviço (`sudo systemctl restart goblinshift-executor-ctl`) solta o lock; os containers das tentativas não dependem dele. O `executor-ctl` usa `--pull=never`: com `docker_unavailable`, confira primeiro se a imagem de `GS_EXECUTOR_IMAGE` continua no daemon, porque uma limpeza de imagens feita no host pode removê-la; uma nova release a recarrega antes de publicar. Com `work_area_dirty`, a imagem não é a causa: sobrou na área de trabalho algo de outra tentativa. O alerta conta esse motivo de propósito, porque a recusa gasta um claim como as outras e a Run é perdida de verdade em `INFRA_POISON`. Para verificar, `sudo ls -la /srv/goblinshift/exec-work` mostra as entradas: `lost+found` é normal e qualquer outra é a sobra. O log não ajuda aqui: traz só o código, e o `attempt_id` dele é o da tentativa recusada. Quem separa tentativa viva de encerrada é `attempt.ended_at` no banco: `sudo docker exec goblinshift-postgres-1 psql -U goblinshift -d goblinshift -c "SELECT id, ended_at FROM attempt WHERE id = '<uuid-da-entrada>'"`. Com `ended_at` nulo a tentativa está viva e fica com o worker ou com a reconciliação de lease. A manutenção só limpa diretórios com nome UUID, de tentativa encerrada ou sem registro; qualquer outra entrada fica ali e precisa de remoção manual, depois de analisar o que é. Com `foreign_container`, existe no host um container com o nome da tentativa que o ctl não criou: o roteiro está em "Container alheio com o nome da tentativa" no `deploy/executor-ctl/README.md`. Na área de trabalho não criada (montagem perdida ou sem escrita, por exemplo), o log `área de trabalho falhou` traz o nome do errno em `errno` (`EACCES`, `ENOENT`, `EROFS`; a mensagem do `OSError` traz o caminho e não vai para o log), e o caminho a conferir é a montagem de `/srv/goblinshift/exec-work`, não o Docker nem a imagem. O alerta depende de uma Run tentar iniciar: sem tráfego, a falta da imagem da release atual aparece em `gs-causa-imagem-executor-ausente`. O alerta também vê a escrita na área depois de criada: disco cheio (`errno = ENOSPC`) ou `EIO` ao criar, gravar ou fechar `job.json`, `context.json` ou as entradas em `inputs/` saem com o mesmo `alert = executor_start_failed`, e o caminho a conferir é `df -h /srv/goblinshift/exec-work`. A falha de leitura do storage por entrada ausente ou `OSError` genérica ainda não alerta, porque não é a área do host; só a adulteração (symlink no lugar do objeto) alerta, e em outra causa (`gs-causa-entrada-adulterada`), porque a Run termina `INPUT_TAMPERED` e não `INFRA_POISON`. Run em `INFRA_POISON` sem este alerta pede o log do worker.
- **Entrada adulterada** (`gs-causa-entrada-adulterada`). O storage devolveu, no lugar do objeto de uma entrada, algo que ele não criaria (um symlink): incidente de integridade, não de infraestrutura. A Run termina `INPUT_TAMPERED` na primeira tentativa, sem retry, e fica fora do SLO de execução (é entrada maliciosa, como um 4xx: contá-la como ruim deixaria quem a planta gastar o orçamento de erro, e como boa maquiaria o SLO). O log do worker `entrada adulterada no storage` traz `run_id`, `attempt_id` e `position`; nunca o caminho no disco. A varredura de ausentes da manutenção dispara o mesmo alerta quando acha um symlink ou diretório no lugar de um objeto, mesmo sem Run usando-o: o log `objetos adulterados no storage` traz a contagem e uma amostra de chaves lógicas (`maintenance.objects_missing_tampered` no span do ciclo), o objeto não é marcado `missing` e nada no disco é tocado. Quem escreveu na raiz do storage é a pergunta: confira o acesso ao host e `find /srv/goblinshift/storage -type l`, e trate o host como comprometido até explicar. Não repita a Run.
- **Google sem `auth_time`** (`gs-causa-google-sem-auth-time`). O ID token de um login no Google veio sem o claim `auth_time`, e a sessão contou a recência pela hora do callback (falha aberta, ADR 065). O log da API `login google sem auth_time` não traz identidade. Quase sempre o ajuste "Session age claims" está desligado em Google Auth Platform → Settings → Advanced Settings, ou o app deixou de estar publicado e verificado: confira os dois no console. Enquanto durar, um navegador já logado no Google entra sem senha e pode excluir a conta ou emitir chave nos 10 min seguintes, o mesmo risco que o GitHub tem de forma permanente.
- **Imagem do executor ausente** (`gs-causa-imagem-executor-ausente`). O daemon respondeu que não tem a imagem de `GS_EXECUTOR_IMAGE`, e a próxima Run vai falhar. O log `imagem do executor ausente do daemon` traz `image`. O serviço one-shot `executor-pin` em `deploy/coolify/app.json` mantém um container parado (`Exited (0)`) referenciando o digest atual para impedir a remoção pelo Docker Cleanup do Coolify e pelo cron `/etc/cron.d/docker-image-prune`; se o alerta disparar mesmo assim, confira se `goblinshift-executor-pin-1` existe (`sudo docker ps -a --filter name=goblinshift-executor-pin`). O conserto é uma nova release ou `sudo docker pull <ref>` do digest na VPS (seguido de `docker tag` para `release-<commit>` se quiser manter o `pos_release.sh` coerente); a sonda só avisa e não baixa nada. A sonda olha só a imagem atual: Run já na fila com digest anterior continua coberta apenas por `gs-causa-executor-nao-iniciou`.
- **Sonda da imagem falhando** (`gs-causa-sonda-imagem-falhou`). Dez voltas ou mais sem resposta, uns 5 min. O log `sonda da imagem do executor falhou` traz em `error_reason` o motivo: `docker_unavailable` (Docker parado), `unavailable` (`executor-ctl` parado ou socket ausente), `image_not_allowed` (imagem fora da allowlist) ou `not_found` (`executor-ctl` instalado é anterior à rota: rode `deploy/executor-ctl/install.sh` numa janela drenada). Enquanto durar, `gs-causa-imagem-executor-ausente` não tem como disparar.
- **Manutenção sem ciclo** (`gs-causa-manutencao-sem-ciclo`). Nenhuma volta terminou em 30 min. Se `gs-causa-sem-traces` não disparou junto, os traces chegam e o problema é a manutenção: `sudo docker ps --all --filter name=goblinshift-maintenance` e `sudo docker logs --tail 100 goblinshift-maintenance-1`. Container parado por uma aceitação interrompida à força volta com `sudo docker start goblinshift-maintenance-1` (ADR 017). Log parado no meio da volta com o container de pé é volta travada: registre o que ela fazia e reinicie o container.
- **Sem traces** (`gs-causa-sem-traces`). Nenhum evento chegou ao stream, e a manutenção sem ciclo costuma disparar junto. Comece pela exportação: `sudo docker logs --tail 100 goblinshift-otel-collector-1` e `OTEL_EXPORTER_OTLP_ENDPOINT` nos processos da aplicação. 503 repetido no log do Collector depois de um pico é o limite de ingestão descrito em "Atualizar o OpenObserve". Enquanto isso, os SLOs ficam sem dados, então confira o serviço pelos monitores externos.
- **Webhooks atrasados / falhando / SSRF bloqueado** (`gs-causa-webhooks-atrasados`, `gs-causa-webhooks-falhando`, `gs-causa-webhooks-ssrf-bloqueado`). Os spans `webhook.delivery` (`main = true`, `event.kind = webhook_delivery`, `service.role = maintenance`) registram `webhook.event_type`, `webhook.outcome`, `webhook.error_code` e `webhook.duration_ms`, sem URL, segredo ou payload, e não entram nos três SLOs. Em `gs-causa-webhooks-atrasados`, confira o log de `goblinshift-maintenance-1` para ver se a tabela `webhook_delivery` acumula pendências ou se `_safe_dispatch_tick` está falhando. Em `gs-causa-webhooks-falhando`, veja os `webhook.error_code` no painel de webhooks para distinguir endpoints externos fora do ar de erros permanentes (410/invalid_webhook_url). Em `gs-causa-webhooks-ssrf-bloqueado`, investigue endpoints com DNS apontando para faixa privada/reservada ou possível tentativa de abuso.

### Span `attempt`

O worker emite um span `attempt` por tentativa (`goblinshift.runs.worker.attempt_event`), do início do coordenador até o desfecho, inclusive quando perde o fencing. É raiz do próprio trace e tem um *link* (não é filho) para o span da requisição de aceitação, a partir do `traceparent` gravado na Run; sem `traceparent` válido, fica sem link. É o evento para investigar uma tentativa, e `gs-causa-executor-nao-iniciou` lê dele o contador de start recusado. Contrato, conferido por `tests/runs/test_attempt_span.py`:

| Atributo | Valor |
|---|---|
| `main` | `true` |
| `run_id`, `attempt_id`, `attempt.number`, `attempt.generation`, `recipe_id`, `recipe_version`, `user.hash` | identificação, sem PII |
| `attempt.outcome` | estado da Run depois do desfecho (`succeeded`, `running` na retentativa, `failed`, …) ou `lost_fencing` |
| `error.code` | código do catálogo de 1.6 da Run, ausente sem falha |
| `executor.exit_code`, `executor.oom_killed`, `executor.timed_out`, `executor.enospc` | como o executor terminou; `enospc` é a saída 6 (disco da área de trabalho cheio, `RESOURCE_LIMIT_EXCEEDED`) |
| `inspect_ms`, `process_ms`, `package_ms` | fases medidas pelo executor (`telemetry.json`); ausentes se a fase não terminou ou se o arquivo fugiu do schema |
| `collect_ms`, `publish_ms` | coleta e gravação dos candidatos, e a transação de publicação, medidas pelo worker |
| `attempt.inputs`, `attempt.outputs`, `attempt.output_bytes`, `attempt.rejected` | entradas, saídas de conteúdo (quantidade e bytes) e rejeições do relatório; nunca nomes |
| `attempt.rejected.<CODE>` | rejeições por código, um atributo por código do catálogo fechado `ItemRejectionCode` presente no relatório |
| `queue_wait_ms` | da elegibilidade da Run (`eligible_at`, que na retentativa inclui o jitter) ao início da tentativa, pelo relógio do banco |
| `attempt.candidates_left_on_disk` | só se algum ficou: candidatos descartados que o disco recusou apagar no fim da tentativa; cada um no log `arquivo não removido do disco`, com a chave, sem `alert`: a chave fica na outbox `file_removal`, e a manutenção repete a remoção (`maintenance.file_removals_pending`) |
| `alert.executor_start_failed` | só se o `executor-ctl` recusou o start (log `executor não iniciou`) ou se a área de trabalho da tentativa não pôde ser criada antes dele (log `área de trabalho falhou`): `1` na tentativa, com `alert = executor_start_failed` no log, ausente nos outros desfechos; lido por `gs-causa-executor-nao-iniciou` |
| `attempt.stop_reason` | razão de parada persistida quando a tentativa termina por parada (`CANCELED`, `DEADLINE_EXCEEDED`) |
| `attempt.cancel_latency_ms` | só no cancelamento: do `cancel_requested_at` até o coordenador confirmar a parada, pelo relógio do banco |
| `duration_ms` | duração da tentativa no worker |

### Fora do OpenObserve, por enquanto

| Causa de 3.7 | Onde fica |
|---|---|
| Backup diário que falhou | healthchecks.io (ping do `pg-backup.sh`) |
| Certificado TLS a menos de 14 dias | workflow tls-check + healthchecks.io (certificado TLS, 1 dia / 6 h) |
| Teste de aceitação do ambiente falhando | healthchecks.io (ping do `deploy/acceptance/scheduled.sh`, pelo timer semanal) |

### Saturação da API e limite por cliente

Os logs gerais dos containers não chegam ao OpenObserve: a aplicação exporta só traces, e o log completo fica no driver `local` do Docker, sem exportação. A exceção controlada (ADR 051, opção C1) são as recusas `429` da própria borda (`$edge_refused`, quando `$upstream_status` está vazio), enviadas pelo Nginx em syslog UDP para o Collector (`172.30.0.250:5514`, pipeline `logs/edge`), agregadas por 10 s e gravadas no stream de logs `edge_refusals`. O 503 do teto sai do uvicorn antes do ASGI: não abre span, não tem `request_id` e não conta em nenhum SLO, então os pedidos recusados não queimam orçamento nenhum. Já a causa típica da saturação (banco lento, pool esgotado) também atrasa ou derruba os pedidos aceitos e costuma queimar o `gs-slo-aceitacao-*` junto, mas sem dizer que houve recusa. Por isso a própria API conta as recusas e as exporta como trace, e a saturação tem alerta. Os 429 do Nginx têm os alertas `gs-causa-borda-sem-ip-real` e `gs-causa-borda-limitando`, além do roteiro manual abaixo para investigar os detalhes.

- **Teto de concorrência da API** (`gs-causa-api-saturada`). São dois tetos. Com 28 requisições em curso (`MAX_CONCURRENT_REQUESTS`, perto do dobro do pool do banco; `/livez` e `/readyz` não contam), o `ConcurrencyLimitMiddleware` responde 503 problem+json com `Retry-After: 1` e escreve `teto de requisições simultâneas atingido` no logger `goblinshift.entrypoints.api.concurrency`. O 503 do middleware passa pelo evento amplo, com caminho e status. Com 72 conexões abertas (`--limit-concurrency` do `docker/app.Dockerfile`: o teto do middleware, a rajada de 40 do `/api/` no Nginx e as sondas), o uvicorn responde 503 `text/plain` antes da aplicação e escreve `WARNING:  Exceeded concurrency limit.` no logger `uvicorn.error`. Os dois registram uma linha por pedido recusado, sem caminho nem cliente. Um handler nos dois loggers (`goblinshift.entrypoints.api.saturation`) soma as linhas, e 1 s depois de cada virada do minuto de relógio em que houve recusa a API exporta um span `api.saturation`, raiz do próprio trace, com `main = true` e a contagem do minuto em `api.saturation.rejected`; minuto sem recusa não exporta nada, e a parada da API exporta o minuto incompleto. O alerta agrupa os spans pelo minuto absoluto do `_timestamp` e dispara com três minutos ou mais nos últimos 10 min, para um pico absorvido não acordar ninguém, e devolve o total de recusas. Na troca sem queda, as duas réplicas relatam na mesma virada, e o relato da parada cai no minuto do último relato regular: um pico de 2 min durante o deploy conta dois minutos, não três. Se a API rodar com `--log-level error` ou acima, o aviso não chega ao handler e o alerta fica cego (o teste do roteiro confere o CMD). Para ver quando aconteceu e de onde vieram os pedidos:

  ```bash
  sudo docker logs --since 1h goblinshift-api-1 2>&1 | grep -c -e 'Exceeded concurrency limit.' -e 'teto de requisições simultâneas atingido'
  # o mesmo 503 no log de acesso do Nginx, com caminho e cliente truncado (/24 ou /48)
  sudo docker logs --since 1h goblinshift-nginx-1 2>/dev/null | grep '"upstream_status":"503"' | grep -o '"time":"[^"]*","client":"[^"]*","method":"[^"]*","path":"[^"]*"' | tail -20
  ```

  A contagem no log da API confere o total do alerta. O 503 do Nginx também inclui os outros 503 da aplicação, como o `/readyz` com o banco fora. O da saturação sai em problem+json do middleware; o `text/plain` do uvicorn só aparece acima das 72 conexões, com carga fora do previsto (vários clientes em rajada ao mesmo tempo, por exemplo). Linhas isoladas são um pico absorvido. Linhas em vários minutos seguidos indicam pedidos que demoram a liberar a conexão. Siga nesta ordem: o banco (o `gs-slo-aceitacao-*` e a duração das consultas no stream de traces; com o pool esgotado, cada pedido espera o `pool_timeout`), downloads e envios longos, que ocupam a vaga enquanto transferem (veja o `gs-slo-download-*`), e um cliente só concentrando os pedidos (a contagem por `client` acima). Antes de escalar a API ou subir o teto, confira as conexões abertas do proxy: o uvicorn compara o teto com as conexões abertas (`len(self.connections) >= limit_concurrency`), não com os pedidos em curso, então uma conexão keep-alive ociosa ocupa vaga. Hoje o upstream do Nginx não declara `keepalive` nem `proxy_http_version 1.1`, e cada pedido abre e fecha a sua conexão; se isso mudar, o pool de conexões ociosas do Nginx consome o teto. Para contar as conexões estabelecidas na porta da API, pela rede do container: `sudo nsenter -t "$(sudo docker inspect -f '{{.State.Pid}}' goblinshift-api-1)" -n ss -Htn state established '( sport = :8000 )' | wc -l`. Muitas conexões com poucos pedidos em curso apontam para keep-alive, não para carga. Subir o teto sem subir o pool só troca o 503 rápido por espera no pool. O teto do middleware, o pool, a rajada do Nginx e o `--limit-concurrency` mudam juntos, por PR, porque `tests/test_api_server_limits.py` amarra uns aos outros.
- **Limite por cliente do Nginx** (zonas `api` e `readyz`). Acima de 20 pedidos por segundo em `/api/` (rajada de 40), ou 5 por segundo no `/readyz` (rajada de 10), por cliente, o Nginx responde 429 `RATE_LIMITED` sem chegar à API:

  ```bash
  sudo docker logs --since 1h goblinshift-nginx-1 2>/dev/null | grep '"status":429' | grep -c '"upstream_status":""'
  # quem e onde: cliente truncado e caminho, do mais frequente para o menos
  sudo docker logs --since 1h goblinshift-nginx-1 2>/dev/null | grep '"status":429' | grep '"upstream_status":""' | grep -o '"client":"[^"]*","method":"[^"]*","path":"[^"]*"' | sort | uniq -c | sort -rn | head
  ```

  O `2>/dev/null` deixa de fora o log de erro do Nginx, que vai para o stderr. O filtro `"upstream_status":""` deixa só o 429 que o Nginx respondeu sem chamar a API: o 429 da própria API (`QUOTA_EXCEEDED` da cota, `RATE_LIMITED` das transferências) chega com `"upstream_status":"429"` e não é do `limit_req`. O 429 do `/auth/` tem limite próprio (10 por minuto) e aparece na mesma contagem. Um cliente só, num caminho só, é cliente com laço ou abuso, e o limite está cumprindo o papel (não dispara alerta).
  - **`gs-causa-borda-sem-ip-real`** (urgente): alguma recusa `429` em `edge_refusals` nos últimos 10 min chegou com `client` privado (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `fc00::/7`) ou em uma faixa da Cloudflare (`docker/gateway/sites/cloudflare-ips.conf`). Indica colapso da chave do limite: confira o IP do Caddy na rede `edge` e `set_real_ip_from` em `docker/nginx/templates/default.conf.template` (se privado) ou atualize `cloudflare-ips.conf` e o matcher `@cloudflare` no gateway (se faixa da Cloudflare, ADR 041).
  - **`gs-causa-borda-limitando`** (aviso): 5 clientes distintos ou mais recusados com `429` em pelo menos 3 dos últimos 10 min. Confira primeiro se os `client` em `edge_refusals` pertencem a alguma faixa nova da Cloudflare (lista desatualizada no gateway) antes de ajustar as zonas em `docker/nginx/templates/default.conf.template` por PR (`tests/test_nginx_limit_consumers.py` confere que o k6 e a prova de troca sem queda ainda cabem nelas).

### Monitores externos

O OpenObserve roda na própria VPS: se ela cair, ninguém avisa. Por isso estes monitores ficam fora dela (plano da fatia 8, 2.2 e 2.3). O healthchecks.io é passivo (recebe pings e avisa quando eles não chegam); o monitor de uptime é ativo (sonda a VPS de fora). As URLs de ping são segredo, porque quem as tem cala o alarme com pings falsos de sucesso: nenhuma fica no repositório.

| Monitor | Serviço | Período / tolerância | Quem pinga ou o que sonda | Onde fica a URL |
|---|---|---|---|---|
| `backup diário` | healthchecks.io | 1 dia / 2 h | `deploy/backup/pg-backup.sh` (`/start`, sucesso, `/fail`) | `BACKUP_HEALTHCHECK_URL` em `/srv/goblinshift/secrets/backup.env` |
| `restauração mensal` | healthchecks.io | 31 dias / 1 dia | workflow "Restauração testada do backup" | secret `RESTORE_HEALTHCHECK_URL` (environment `backup-restore`) |
| `alertas do OpenObserve` | healthchecks.io | 1 h / 30 min | alerta `gs-heartbeat` (prova que o OpenObserve avalia e alcança a internet) | `GS_ALERT_HEARTBEAT_URL` em `~/.config/goblinshift/alertas.env` |
| `aceitação semanal` | healthchecks.io | 7 dias / 3 h | `deploy/acceptance/scheduled.sh` pelo `goblinshift-acceptance.timer` (`/start`, sucesso, `/fail`) | `ACCEPTANCE_HEALTHCHECK_URL` em `/etc/goblinshift/acceptance.env` (root, `chmod 600`) |
| `certificado TLS` | healthchecks.io | 1 dia / 6 h | workflow `tls-check` (`deploy/tls_check`: cadeia, hostname e 14 dias ou mais; sucesso ou `/fail`) | secret de repositório `TLS_HEALTHCHECK_URL` |
| `jornada com escrita` | healthchecks.io | 7 dias / 1 dia | workflow `e2e-producao` (upload, execução e download em produção depois de cada release e toda quarta; sucesso ou `/fail`, e nada quando a rodada é pulada por falta de cota) | secret de repositório `E2E_WRITE_HEALTHCHECK_URL` |
| `/readyz` | Worker `goblinshift-uptime` da Cloudflare | 2 min; alerta depois de 2 falhas | `GET /readyz` esperando 200, com aviso direto no Discord ([deploy/uptime](../uptime/README.md)) | secret `DISCORD_WEBHOOK_URL` do Worker |
| `uptime Worker` | healthchecks.io | 2 min / 10 min | Worker `goblinshift-uptime` no fim de toda volta em que o Discord não recusou (sucesso) e `/fail` quando recusou; prova que o Worker roda e que o Discord aceita os avisos, o mesmo canal dos `URGENT` ([deploy/uptime](../uptime/README.md#quem-vigia-o-vigia)) | secret `HEALTHCHECK_PING_URL` do Worker |

A tolerância de 3 h do check da aceitação cobre o sorteio de até 30 min do timer (`RandomizedDelaySec`) e o prazo de 90 min do serviço (`TimeoutStartSec`: espera pela trava da publicação, espera pelo worker depois do boot e sondas), com folga; o timer do backup não tem sorteio. Um check já criado com 2 h precisa ter a tolerância trocada para 3 h no painel do healthchecks.io. A aceitação semanal para o worker por cerca de 10 a 30 minutos, no domingo de madrugada (07:30 UTC mais o sorteio, depois da janela do backup): as execuções aceitas nesse intervalo esperam na fila. Detalhes e instalação no README da raiz, "Teste de aceitação do ambiente".

## Segredos

Nada de credencial ou URL de destino na linha de comando: tudo vem de arquivos no formato `.env` com `chmod 600` (o script recusa arquivo legível por outros). `--secrets-file` é repetível; numa chave repetida, vale o último arquivo. A credencial do OpenObserve vive nas variáveis privadas do recurso de infraestrutura no Coolify: copie as duas para um arquivo `chmod 600` só para o provisionamento e apague-o depois.

| Chave | Obrigatória | Conteúdo |
|---|---|---|
| `OPENOBSERVE_ROOT_EMAIL` | sim | usuário do OpenObserve; na produção é variável privada do recurso de infraestrutura no Coolify (`deploy/coolify/infra.json`) |
| `OPENOBSERVE_ROOT_PASSWORD` | sim | senha dele, variável privada do mesmo recurso |
| `GS_ALERT_URGENT_URL` | sim | webhook HTTPS do canal urgente |
| `GS_ALERT_WARNING_URL` | não | webhook HTTPS dos avisos; sem ela, os avisos vão para o urgente |
| `GS_ALERT_HEARTBEAT_URL` | sim | URL de ping de um check do healthchecks.io |

Esse `app.env` só serve a este script, no host. Os contêineres não leem segredo de variável de ambiente (#442), que aparece no `docker inspect`. Eles usam arquivos em `/srv/goblinshift/secrets`, montados como segredos do Compose:

- `openobserve_env`: dotenv com `ZO_ROOT_USER_PASSWORD='<senha>'`, lido pelo `/openobserve -c`. As aspas simples são obrigatórias: sem elas o `-c` expande `$VAR` e cria o root com outra senha; dentro delas não há escape, então a senha não pode ter `'`. A imagem não lê `*_FILE`. O OpenObserve só usa a senha enquanto o root não existe no volume: para recriar o root num `/data` novo (restauração), basta o arquivo estar lá na primeira subida.
- `openobserve_basic_auth`: `base64("<e-mail>:<senha>")` sem quebra de linha final, que o Collector põe no cabeçalho `Authorization` do export. Grave com `printf '%s'`.
- `otlp_token`: token que o Collector exige no OTLP da aplicação (`openssl rand -hex 32`), montado no Collector e na API, no worker, na manutenção e na migração.

As URLs precisam ser HTTPS e públicas: o OpenObserve recusa destino em IP privado (ADR 013), e a URL de um webhook é segredo, porque quem a tem publica no canal. Nenhuma mensagem do script mostra essas URLs.

### Opções de canal

Todo destino é um webhook `POST` com corpo JSON `{"text": "...", "content": "...", "alert": "..."}`, em que `text` e `content` trazem `[GoblinShift] <alerta>: <descrição>`.

| Canal | URL | Observação |
|---|---|---|
| **ntfy.sh** (push no celular, sem conta) | `https://ntfy.sh/<tópico-longo-e-aleatório>` | A notificação mostra o JSON inteiro. O tópico é a senha: use um nome impossível de adivinhar |
| **Discord** | `https://discord.com/api/webhooks/<id>/<token>` | Lê `content` |
| **Telegram** | `https://api.telegram.org/bot<token>/sendMessage?chat_id=<id>` | Lê `text` |
| **Slack** | `https://hooks.slack.com/services/...` | Lê `text` |
| **healthchecks.io como canal** | `https://hc-ping.com/<uuid>/fail` | Cada alerta marca o check como falho, e o healthchecks.io avisa pelas integrações dele (e-mail, Telegram, app). O check volta a "up" só com um ping de sucesso manual |
| **E-mail** | — | O OpenObserve envia e-mail só com SMTP configurado (`ZO_SMTP_*` no Compose, com um provedor como Resend, Brevo ou Amazon SES). Não está implementado aqui |

Recomendação de 3.7 e do plano das fatias 7–8: ntfy ou Telegram/Discord para o urgente; o mesmo canal ou um segundo, menos barulhento, para os avisos.

**Heartbeat.** Crie no healthchecks.io um check "alertas do OpenObserve" com período de 1 hora e tolerância de 30 minutos, e use a URL de ping dele (sem `/fail`) em `GS_ALERT_HEARTBEAT_URL`. Se o OpenObserve parar de avaliar alertas, o ping some e o healthchecks.io avisa por fora da VPS. O heartbeat lê as métricas de disco, que chegam a cada minuto mesmo numa hora sem nenhuma requisição.

## Provisionar pelo túnel SSH

O OpenObserve só escuta em `127.0.0.1:5080` da VPS. No notebook:

```bash
# 1. Segredos locais (uma vez), fora do repositório, legíveis só por você
install -d -m 700 ~/.config/goblinshift
"${EDITOR:-nano}" ~/.config/goblinshift/alertas.env   # as chaves da tabela acima
chmod 600 ~/.config/goblinshift/alertas.env

# 2. Túnel, num terminal à parte (fica aberto)
ssh -N -L 5080:127.0.0.1:5080 <usuário>@<vps>

# 3. Provisionamento (idempotente: pode rodar de novo a cada mudança no catálogo)
cd deploy && uv run python -m openobserve provision --secrets-file ~/.config/goblinshift/alertas.env
```

A saída lista cada template, destino e alerta criado, atualizado ou removido. Antes de mexer em qualquer alerta, o script valida todas as consultas no OpenObserve; se alguma for recusada, sai com 1 e não altera alertas nem destinos.

Na primeira vez num stream de traces sem as colunas dos SLOs (antes da primeira Run terminada depois do deploy, por exemplo), o script grava um span-semente, `goblinshift.schema-seed` com `main = false`, que declara as colunas. Ele não conta em nenhum SLO, porque todas as consultas filtram `main = 'true'`; sem ele, o OpenObserve recusaria a consulta em toda avaliação. Da mesma forma, para streams `logs` referenciados (como `edge_refusals`), o script grava um registro neutro (`status = 200`, `count = 0`) via `/api/{org}/{stream}/_json` se alguma coluna ainda faltar, para a validação SQL passar num OpenObserve virgem sem disparar nenhum alerta.

Também dá para rodar na própria VPS, sem túnel, a partir do [checkout temporário](../../README.md#checkout-temporário-na-vps) (nunca da cópia parada em `/srv/goblinshift/app`), como o usuário `goblinshift` (dono de `/srv/goblinshift/secrets`, modo 700). A credencial vem das variáveis privadas do recurso de infraestrutura no Coolify (`OPENOBSERVE_ROOT_EMAIL` e `OPENOBSERVE_ROOT_PASSWORD`), copiadas para um arquivo `chmod 600` só para o provisionamento, somado a um arquivo só com as URLs, também com `chmod 600`:

```bash
sudo -u goblinshift install -m 600 /dev/null /srv/goblinshift/secrets/openobserve.env
sudoedit -u goblinshift /srv/goblinshift/secrets/openobserve.env   # as duas chaves, copiadas do Coolify
cd "$gs_tmp/repo/deploy"
sudo -u goblinshift python3 -B -m openobserve provision \
  --secrets-file /srv/goblinshift/secrets/openobserve.env --secrets-file /srv/goblinshift/secrets/alertas.env
sudo -u goblinshift rm /srv/goblinshift/secrets/openobserve.env
```

**Disco e heartbeat.** O alerta de disco e o heartbeat leem `system_filesystem_utilization`, que o Collector produz com as montagens de `deploy/coolify/infra.json` (`/srv/goblinshift/pg`, `/srv/goblinshift/storage` e `/srv/goblinshift/telemetry`, só leitura, em `/hostfs`). O provisionamento falha enquanto esse stream não existir: confira que a publicação com o Collector novo já rodou. Depois de mudar só o `docker/otel-collector/config.yaml`, publique o recurso de infraestrutura no Coolify e rode `sudo docker restart goblinshift-otel-collector-1` na VPS.

## Relatório do SLI e do orçamento

```bash
cd deploy && uv run python -m openobserve sli --secrets-file ~/.config/goblinshift/alertas.env
```

Mostra, para os últimos 30 dias, elegíveis, bons, SLI, meta e orçamento restante de cada SLO. Com algum orçamento esgotado, a última linha diz `Orçamento ESGOTADO`: pela política de 3.7, a próxima fatia não começa.

## Provocar os alertas (critério de pronto da fatia 8)

O critério é "um alerta de queima e um de causa dispararam num teste provocado". Os dois roteiros abaixo rodam na VPS **antes da abertura**: o primeiro gasta de verdade o orçamento de aceitação, que só se recupera depois de 30 dias de janela.

Antes, confira que o check do heartbeat no healthchecks.io recebeu o primeiro ping (até 1 hora depois do provisionamento): é a prova de que o OpenObserve avalia os alertas e alcança a internet.

### Queima: aceitação com o banco parado

Com o PostgreSQL parado, a API responde 500 a todo `POST /runs` (a credencial é conferida no banco), e cada resposta é um evento elegível e ruim. São precisos pelo menos 101 na hora e 26 nos 15 min.

```bash
# Direto no container, nunca pela cópia parada em /srv/goblinshift/app (README, "Comandos manuais na VPS").
sudo docker stop goblinshift-postgres-1
# Chave no formato válido, mas inexistente: nada é criado.
key="gsk_0000000000000000_$(head -c 32 /dev/urandom | base64 | tr '+/' '-_' | tr -d '=')"
for i in $(seq 130); do
  curl -s -o /dev/null -w '%{http_code}\n' -X POST <endereço público>/api/v1/runs \
    -H "Authorization: Bearer $key" -H "Idempotency-Key: drill-$(printf '%016d' "$i")" \
    -H 'Content-Type: application/json' -d '{}'
done | sort | uniq -c        # esperado: 130 respostas 500
sudo docker start goblinshift-postgres-1
```

Em até 10 minutos (exportação do Collector mais a avaliação a cada 5 min) chegam `gs-slo-aceitacao-urgente` (canal urgente) e `gs-slo-aceitacao-aviso` (canal de aviso). Se as respostas não forem 500 (por exemplo, 429 do limitador do Nginx), elas não contam: ajuste e repita.

### Causa: disco da telemetria acima de 85%

O filesystem da telemetria tem 10 GiB; um arquivo de preenchimento leva a ocupação para 90%. Encher a telemetria para a ingestão só em 100%, então 90% é seguro.

```bash
fs=/srv/goblinshift/telemetry
size=$(df --output=size -B1 "$fs" | tail -1); used=$(df --output=used -B1 "$fs" | tail -1)
sudo fallocate -l $(( size * 90 / 100 - used )) "$fs/drill-fill"
df -h "$fs"                  # acima de 85%
# esperar a notificação de gs-causa-disco no canal urgente: até ~15 min (coleta de 60 s,
# 10 min acima de 85% sem interrupção, avaliação a cada 5 min)
sudo rm "$fs/drill-fill"
```

Registre as duas notificações (horário e canal) no plano ao fechar a fatia.

## Atualizar o OpenObserve

O recurso "GoblinShift - Banco e observabilidade" do Coolify (`deploy/coolify/infra.json`) tem o Postgres, o Collector e o OpenObserve. A release da CI não o publica: o workflow e o receptor só trocam imagens do recurso da aplicação ([release/README.md](../coolify/release/README.md)). A imagem é fixada por digest e tem `pull_policy: never`, então ela precisa chegar à VPS antes da publicação.

A publicação termina em `docker compose up -d`, que por si só recria apenas o serviço cujo hash de configuração mudou; o Coolify, porém, remove todos antes (abaixo). Por isso esta troca tem duas etapas. O recurso foi publicado pela última vez no commit `ff88bebb`, e depois dele o `infra.json` ganhou os tetos de memória, CPU e processos dos três serviços e os buffers do OpenObserve ([ADR 013](../../docs/adr/013-openobserve-telemetria.md#teto-de-memória-2026-10-28)). Esses acréscimos mudam o hash dos três, então publicar a v1.1.2 direto daquele commit recriaria também o Postgres.

1. **[Primeira etapa](#primeira-etapa-publicar-os-limites), à parte:** publicar a `main` ainda com a v1.0.4, só para aplicar os limites. Ela recria os três serviços, com a queda do banco que isso traz, e não migra nada.
2. **Segunda etapa, o resto desta seção:** trocar a imagem. Daí em diante a única diferença é a linha `image` do OpenObserve, mas a publicação pelo Coolify ainda recria os três serviços (abaixo).

Ensaiado com o Compose derivado do `infra.json`: do `ff88bebb` para o PR, o plano recria os três; da `main` com limites para o PR, no Compose puro o Postgres e o Collector ficam `Running`, com o mesmo `StartedAt` e o mesmo hash. Os rótulos que o próprio Coolify acrescenta não entraram no ensaio, por isso o passo 4 anota o estado dos dois e a conferência o compara.

**A publicação pelo Coolify derruba o recurso inteiro.** Em 2026-11-05, a primeira etapa mostrou duas coisas que o ensaio com Compose não cobriu:

- O Coolify remove os containers do recurso ("Removing old containers") antes de subir os novos, mesmo os que não mudaram. O Postgres, o Collector e o OpenObserve caem em toda publicação, e a API fica sem banco até eles voltarem.
- Os três serviços usam `pull_policy: never`. A imagem de um container em execução pode não estar disponível depois que ele é removido: `postgres:18.6-trixie` sumiu, a publicação falhou com os containers já removidos, e a produção ficou cerca de 4 minutos fora, sem perda de dados, até `docker pull` da imagem fixada e nova publicação.

Por isso, antes de **toda** publicação deste recurso, confira na VPS que cada imagem fixada no commit a publicar existe no disco, e baixe a que faltar:

```bash
git show <commit>:deploy/coolify/infra.json | jq -r '.services[].image' | while read -r imagem; do
  sudo docker image inspect "$imagem" --format '{{.Id}}' >/dev/null 2>&1 || sudo docker pull -q "$imagem"
  sudo docker image inspect "$imagem" --format "ok $imagem" || echo "FALTA $imagem"
done
```

Qualquer `FALTA` impede a publicação. Durante a queda, o worker reinicia sozinho até o Postgres voltar.

**Nunca use Stop nem Restart do recurso no painel:** eles agem sobre o recurso inteiro, inclusive o Postgres. Pare só o container do OpenObserve, como abaixo.

### Primeira etapa: publicar os limites

Tudo na VPS, em janela própria: o Postgres é recriado, e a aplicação fica sem banco por instantes. Sem Run em andamento e sem release da CI rodando, porque os receptores não coordenam uma publicação manual concorrente ([ISOLATION.md](../coolify/release/ISOLATION.md)). O UUID do recurso aparece na URL dele no painel. Estas definições servem para a seção inteira; numa sessão nova, repita o bloco.

```bash
UUID=<uuid do recurso "GoblinShift - Banco e observabilidade">
TOKEN=$(sudo cat /etc/coolify-release/api-token)
API=http://127.0.0.1:8000/api/v1/applications/$UUID

publicar() {
  local deployment status
  deployment=$(curl -fsS -X POST -H "Authorization: Bearer $TOKEN" "$API/start" | jq -r .deployment_uuid)
  while :; do
    status=$(curl -fsS -H "Authorization: Bearer $TOKEN" \
      "http://127.0.0.1:8000/api/v1/deployments/$deployment" | jq -r .status)
    echo "$status"
    case "$status" in
      queued|in_progress) sleep 5 ;;
      finished) return 0 ;;
      *) return 1 ;;
    esac
  done
}

estado_dos_servicos() {
  sudo docker inspect -f '{{.Name}} {{.State.StartedAt}} {{index .Config.Labels "com.docker.compose.config-hash"}}' \
    goblinshift-postgres-1 goblinshift-otel-collector-1 goblinshift-openobserve-1
}
```

1. **Escolha o commit e confira.** `ALVO` é um commit da `main` que ainda fixa a v1.0.4, ou seja, anterior ao merge do PR da v1.1.2. Num clone, o `git show` precisa mostrar a v1.0.4, e o `git diff` só os tetos dos três serviços e as três variáveis `ZO_MEM*`.

   ```bash
   git show <ALVO>:deploy/coolify/infra.json | grep 'openobserve/openobserve:'
   git diff ff88bebb <ALVO> -- deploy/coolify/infra.json docker/otel-collector/config.yaml
   ```

2. **Renove o backup do banco e grave o estado.** Os três arquivos ficam em `/var/backups` para sobreviver a uma sessão nova. O horário de início é a referência do `StartedAt` no pré-requisito da segunda etapa.

   ```bash
   sudo systemctl start goblinshift-pg-backup.service
   sudo journalctl -u goblinshift-pg-backup -n 5 --no-pager
   estado_dos_servicos | sudo tee /var/backups/goblinshift-o2-hash-antes.txt
   curl -fsS -H "Authorization: Bearer $TOKEN" "$API" | jq -r .git_commit_sha \
     | sudo tee /var/backups/goblinshift-o2-etapa1-commit-anterior.txt
   date -u +%Y-%m-%dT%H:%M:%SZ | sudo tee /var/backups/goblinshift-o2-etapa1-inicio.txt
   ```

3. **Publique.** Com o `PATCH`, o recurso fica num commit fixo, e o auto-deploy deixa de importar para o que ele vai publicar.

   ```bash
   ALVO=<commit completo>
   curl -fsS -X PATCH -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
     -d "{\"git_commit_sha\":\"$ALVO\"}" "$API"
   publicar    # precisa terminar em finished
   ```

4. **Confira a saúde.** Os três serviços `running`, com o Postgres `healthy`; a API, o worker e a manutenção `healthy`; `/readyz` em 200; e, dois minutos depois, o Collector sem falha de exportação. Depois rode o `conferir_etapa1` do [pré-requisito](#antes-do-merge).

   ```bash
   sudo docker inspect -f '{{.Name}} {{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{end}} reinícios={{.RestartCount}}' \
     goblinshift-postgres-1 goblinshift-otel-collector-1 goblinshift-openobserve-1 \
     goblinshift-api-1 goblinshift-worker-1 goblinshift-maintenance-1
   sudo docker exec goblinshift-postgres-1 pg_isready -U goblinshift -d goblinshift
   curl -fsS -o /dev/null -w '%{http_code}\n' https://goblinshift.dev/readyz
   sudo docker logs --since 2m goblinshift-otel-collector-1 2>&1 | grep -c 'Exporting failed'    # 0
   ```

**Rollback da primeira etapa.** Rode antes a conferência de imagens do início da seção. Esta etapa não migra nada: os dados continuam nos mesmos binds, e a v1.0.4 lê o mesmo volume. Voltar é publicar o commit gravado no passo 2, o que recria os três serviços de novo, sem os tetos. Quem aplicou os limites ao vivo precisa reaplicá-los depois. Se o valor gravado for `HEAD`, a função recusa, porque esse valor apontaria para a `main`: grave à mão o commit fixo `ff88bebb` completo no arquivo e rode de novo. O backup do passo 2 só entra se o banco voltar com defeito.

```bash
rollback_etapa1() {
  local anterior
  anterior=$(sudo cat /var/backups/goblinshift-o2-etapa1-commit-anterior.txt) || return 1
  [[ "$anterior" =~ ^[0-9a-f]{7,40}$ ]] || { echo "commit fixo exigido, achei: $anterior"; return 1; }
  curl -fsS -X PATCH -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
    -d "{\"git_commit_sha\":\"$anterior\"}" "$API" || return 1
  publicar
}
rollback_etapa1
```

### De v1.0.4 para v1.1.2

Motivo: o crítico [GHSA-7w4v-2c9r-q94v](https://github.com/openobserve/openobserve/security/advisories/GHSA-7w4v-2c9r-q94v) (CVSS 9,8, senha externa vazia aceita no login) e os demais [advisories](https://github.com/openobserve/openobserve/security/advisories) corrigidos até a v1.1.1. A v1.1.2 é a última estável em 2026-11-05; a v1.2.0-rc1 ainda é candidata. Fontes: notas da [v1.1.0](https://github.com/openobserve/openobserve/releases/tag/v1.1.0), da [v1.1.1](https://github.com/openobserve/openobserve/releases/tag/v1.1.1) e da [v1.1.2](https://github.com/openobserve/openobserve/releases/tag/v1.1.2), PRs [#15054](https://github.com/openobserve/openobserve/pull/15054), [#15191](https://github.com/openobserve/openobserve/pull/15191) e [#15087](https://github.com/openobserve/openobserve/pull/15087), e o diff de `src/config/src/config.rs` e `src/config/src/meta/alerts/alert.rs` entre as tags.

| Tema | O que muda | Efeito aqui |
|---|---|---|
| Metadados | 36 migrações novas no SQLite (`DB_SCHEMA_VERSION` de 77 para 97), quase todas tabelas e colunas de recursos novos | Aplicadas em menos de 1 s no ensaio. **Sem volta**, veja [Rollback](#rollback) |
| API de alertas | `/api/v2/{org}/alerts` igual; a resposta ganha `keep_firing_for` (0), `notify_on_recovery` (`false`) e `recovery_destinations` (`[]`) | O cliente e o `provision` não mudaram. Os defaults mantêm o comportamento atual: sem aviso de recuperação |
| Destinos e templates | Sem mudança de contrato. Destinos passam pelo cliente com proteção contra SSRF, com novas allowlists `ZO_SSRF_ALLOWED_CIDRS` e `ZO_SSRF_ALLOWED_HOSTS` | Nenhum, porque os destinos são URLs públicas HTTPS. Entrega recusada agora conta como falha no histórico do alerta (#15154) |
| Autenticação | Senha vazia ou conta sem `password_ext` não entram mais com Basic, presigned ou `auth_ext` | Só contas externas. O root continua: o Collector seguiu gravando métricas depois da troca |
| Variáveis | `ZO_METRICS_INDEX_ENABLED` e `ZO_FEATURE_WAL_PACK_ENABLED` saíram. Default de `ZO_EXT_AUTH_SALT` ficou vazio | Nenhuma das duas está no `infra.json`. Instalação existente mantém o salt legado e registra um aviso |
| Consultas | Motor DataFusion 55.1; PromQL igual ao Prometheus | Os alertas usam SQL, e a suíte `-m openobserve` passou inteira sem mudança de código |
| Imagem | 549 MB para 594 MB em arm64 | O `docker pull` da VPS leva mais alguns MB. A imagem da v1.0.4 não tem shell, então o backup roda no host |

A partida da v1.1.2 registra dois avisos esperados: `ZO_EXT_AUTH_SALT is not set` e `ZO_INTERNAL_GRPC_TOKEN is not set`. Ficam como estão nesta troca: definir o salt numa instalação existente muda a derivação das credenciais externas e é uma decisão à parte.

### Antes do merge

Tudo na VPS, com as definições da [primeira etapa](#primeira-etapa-publicar-os-limites) na sessão.

```bash
NEW='openobserve/openobserve:v1.1.2@sha256:4a154849432f75c4fb024de32fe34163c02406c905dab22bf8d213d2e3386392'
OLD='openobserve/openobserve:v1.0.4@sha256:d4a878fac1f6c56003764f7f2a1625668917388f167e222c8c810de3f54c56ba'
```

**Pré-requisito: a primeira etapa já publicada.** Sem ela, a publicação abaixo muda o hash do Postgres e do Collector junto com a versão do OpenObserve, misturando as duas causas se algo falhar. Limites no `docker inspect` não provam isso: em produção eles já foram aplicados ao vivo, e o hash de configuração continua o de `ff88bebb`. O critério são o hash e o `StartedAt` dos três serviços: o hash precisa ser diferente do gravado em `/var/backups/goblinshift-o2-hash-antes.txt`, e o `StartedAt` precisa ser posterior ao início da primeira etapa, gravado em `/var/backups/goblinshift-o2-etapa1-inicio.txt`. Sem esses arquivos, a conferência falha: o hash não pode ser comparado com um calculado do repositório, porque inclui os rótulos do Coolify.

```bash
conferir_etapa1() {
  local inicio nome iniciado hash antes falhas=0
  inicio=$(sudo cat /var/backups/goblinshift-o2-etapa1-inicio.txt) || return 1
  while read -r nome iniciado hash; do
    antes=$(sudo awk -v nome="$nome" '$1 == nome {print $3}' /var/backups/goblinshift-o2-hash-antes.txt)
    if [ -n "$antes" ] && [ -n "$hash" ] && [ "$hash" != "$antes" ] && [[ "$iniciado" > "$inicio" ]]; then
      echo "ok $nome"
    else
      echo "FALHOU $nome"
      falhas=1
    fi
  done < <(estado_dos_servicos)
  return "$falhas"
}
conferir_etapa1
```

Se aparecer `FALHOU`, pare: publique a primeira etapa antes do merge deste PR. Como complemento, confira os limites e as variáveis:

```bash
sudo docker inspect -f '{{.Name}} {{.HostConfig.Memory}} {{.HostConfig.NanoCpus}} {{.HostConfig.PidsLimit}}' \
  goblinshift-postgres-1 goblinshift-otel-collector-1 goblinshift-openobserve-1
# Só as variáveis de memória: o ambiente completo do container tem a senha do root.
sudo docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' goblinshift-openobserve-1 \
  | grep -E '^ZO_(MEMORY_CACHE_MAX_SIZE|MEMORY_CACHE_DATAFUSION_MAX_SIZE|MEM_TABLE_MAX_SIZE)='
```

| Container | Memória | `NanoCpus` | Processos |
|---|---|---|---|
| `goblinshift-postgres-1` | 536870912 | 1000000000 | 256 |
| `goblinshift-otel-collector-1` | 268435456 | 250000000 | 64 |
| `goblinshift-openobserve-1` | 536870912 | 500000000 | 128 |

As variáveis precisam sair como `ZO_MEMORY_CACHE_MAX_SIZE=64`, `ZO_MEMORY_CACHE_DATAFUSION_MAX_SIZE=128` e `ZO_MEM_TABLE_MAX_SIZE=64`.

1. **Auto-deploy desligado.** Com ele ligado, o merge publica sem backup. Rode a leitura abaixo e confira `is_auto_deploy_enabled` em `settings`. Se estiver `true`, desligue antes do merge, com o mesmo `PATCH` do [ADR 041](../../docs/adr/041-ip-do-cliente-atras-da-cloudflare.md#antes-do-merge). Se não der para saber, não faça o merge. A ordem importa: sem a imagem na VPS, uma publicação falha sem tocar no container atual (ensaiado com o Compose local), mas o passo 2 tira essa proteção.

   Guarde em arquivo o `git_commit_sha`: é o destino do rollback, e precisa sobreviver a uma sessão nova. Ele precisa ser um commit fixo, o `ALVO` da primeira etapa. Se for `HEAD`, pare: o rollback recusa esse valor.

   ```bash
   curl -fsS -H "Authorization: Bearer $TOKEN" "$API" \
     | jq '{git_branch, git_commit_sha, docker_compose_location, watch_paths, settings}'
   curl -fsS -H "Authorization: Bearer $TOKEN" "$API" | jq -r .git_commit_sha \
     | sudo tee /var/backups/goblinshift-o2-commit-anterior.txt
   ```

   Num clone do repositório, a diferença entre esse commit e o que será publicado precisa ser só a linha `image` do OpenObserve. Qualquer outra linha muda o hash de outro serviço:

   ```bash
   git diff <commit anotado> <commit a publicar> -- deploy/coolify/infra.json docker/otel-collector/config.yaml
   ```

2. **Imagem na VPS, e a antiga preservada.** Não rode `docker image prune` até encerrar a janela de rollback.

   ```bash
   sudo docker pull "$NEW"
   sudo docker image inspect "$NEW" --format '{{.Os}}/{{.Architecture}}'   # linux/amd64
   sudo docker image inspect "$OLD" --format '{{.Id}}'                     # precisa existir
   ```

3. **Espaço para o backup, em outro filesystem.** A telemetria tem 10 GiB fixos e é o que está sendo salvo, então o backup não pode ficar nela. As duas linhas do `df --output=target` precisam ser diferentes; iguais significam que `/srv/goblinshift/telemetry` não está montado ou que `/var/backups` foi parar nele.

   ```bash
   df --output=target /var/backups /srv/goblinshift/telemetry
   sudo du -sh /srv/goblinshift/telemetry/data
   df -h /var/backups
   ```

### Publicação

Depois do merge e com a release da CI terminada, porque os receptores não coordenam uma publicação manual concorrente ([ISOLATION.md](../coolify/release/ISOLATION.md)). Fora de horário de uso e sem Run em andamento: durante a troca os alertas ficam sem avaliação, e o Collector só segura o que chegar enquanto durarem as novas tentativas dele.

4. **Anote o estado e renove o backup do banco.** Com o pré-requisito, o hash do Postgres e do Collector não muda, mas o Coolify os recria mesmo assim, e a aplicação cai por instantes. Confira antes as imagens, como no início desta seção.

   ```bash
   sudo docker inspect -f '{{.Name}} {{.State.StartedAt}} {{index .Config.Labels "com.docker.compose.config-hash"}}' \
     goblinshift-postgres-1 goblinshift-otel-collector-1 | tee ~/o2-antes.txt
   sudo systemctl start goblinshift-pg-backup.service
   sudo journalctl -u goblinshift-pg-backup -n 5 --no-pager
   ```

5. **Pare só o OpenObserve e salve o volume.** Com ele de pé, o SQLite e o WAL dão uma cópia inconsistente. O `-S` é obrigatório: cada WAL é um arquivo esparso de 512 MiB, e sem ele a restauração ocupa 2,6 GiB onde o volume tinha 65 MiB (medido), num filesystem de 10 GiB. O arquivo tem as URLs dos destinos, que são segredo: fica só leitura do root, e sai da VPS só cifrado. O arquivo `.sha256` guarda o caminho e a soma juntos, para o rollback funcionar numa sessão nova.

   ```bash
   sudo docker stop -t 60 goblinshift-openobserve-1
   backup=/var/backups/goblinshift-telemetry-v1.0.4-$(date -u +%Y%m%dT%H%M%SZ).tar.gz
   sudo sh -c "umask 077 && tar -C /srv/goblinshift/telemetry --numeric-owner -czSf '$backup' data"
   sudo tar -tzf "$backup" | grep '^data/db/metadata.sqlite'      # o banco precisa aparecer
   sudo sha256sum "$backup" | sudo tee /var/backups/goblinshift-o2-backup.sha256
   sudo sha256sum -c /var/backups/goblinshift-o2-backup.sha256
   ```

6. **Publique.** O recurso está no commit fixo do passo 1, então aponte antes para o commit de merge: `curl -fsS -X PATCH -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d '{"git_commit_sha":"<commit de merge>"}' "$API"`.

   ```bash
   publicar    # precisa terminar em finished
   ```

### Conferência

```bash
sudo docker inspect -f '{{.Config.Image}} {{.State.Status}} reinícios={{.RestartCount}}' goblinshift-openobserve-1
sudo docker inspect -f '{{.Name}} {{.State.StartedAt}} {{index .Config.Labels "com.docker.compose.config-hash"}}' \
  goblinshift-postgres-1 goblinshift-otel-collector-1 | awk '{print $1, $3}' | diff - <(awk '{print $1, $3}' ~/o2-antes.txt) && echo 'mesmo hash'
sudo docker exec goblinshift-postgres-1 pg_isready -U goblinshift -d goblinshift
sudo docker logs goblinshift-openobserve-1 2>&1 | grep -E 'DB_SCHEMA|DB upgrade completed'
sudo docker logs goblinshift-openobserve-1 2>&1 | grep -c 'has been applied'    # 36
sudo docker logs --since 2m goblinshift-otel-collector-1 2>&1 | grep -c 'Exporting failed'   # 0, dois minutos depois da partida
sudo docker stats --no-stream goblinshift-openobserve-1
curl -fsS -o /dev/null -w '%{http_code}\n' https://goblinshift.dev/readyz    # 200
```

- **Imagem:** a nova, `running`, zero reinícios. Log com `DB upgrade completed to version 97`.
- **16 alertas:** rode o `provision` (seção [Provisionar pelo túnel SSH](#provisionar-pelo-túnel-ssh)) e conte. O script é idempotente, então só confirma o que já existe: 16 linhas `alerta atualizado`, nenhuma `alerta criado`, nenhuma `alerta removido`, e sai com 0.

  ```bash
  cd deploy && uv run python -m openobserve provision --secrets-file ~/.config/goblinshift/alertas.env | tee /tmp/o2-provision.txt
  grep -c '^alerta atualizado' /tmp/o2-provision.txt    # 16
  grep -E '^alerta (criado|removido)' /tmp/o2-provision.txt    # nada
  rm /tmp/o2-provision.txt
  uv run python -m openobserve sli --secrets-file ~/.config/goblinshift/alertas.env
  ```

- **Heartbeat:** o check "alertas do OpenObserve" do healthchecks.io precisa receber um ping depois da publicação. O `gs-heartbeat` avalia na virada de cada hora; se a virada cair com o OpenObserve parado, ele pinga logo depois da partida. Sem ping até um minuto depois da próxima virada, a publicação não acabou: veja `sudo docker logs goblinshift-openobserve-1 2>&1 | grep -E 'SCHEDULER|ERROR' | tail`.
- **Dados:** no OpenObserve, pelo túnel, um `SELECT count(*)` em `default` dos dias anteriores devolve linhas.

Só com tudo isso certo a publicação acabou. Guarde o backup até a próxima semana sem incidente e apague: `sudo shred -u "$(sudo awk '{print $2}' /var/backups/goblinshift-o2-backup.sha256)"` e `sudo rm /var/backups/goblinshift-o2-*`. Depois, religue o auto-deploy só se ele estava ligado antes do passo 1.

### Rollback

**Rollback exige restaurar o backup.** Trocar só a imagem não funciona: as 36 migrações não têm volta, e a v1.0.4 num volume migrado entra em laço de reinício, com `DB_SCHEMA_VERSION mismatch : expected 77, found 97` seguido de `Migration file of version '...' is missing`. Esse laço não estraga nada: subir a v1.1.2 de novo no mesmo volume funciona, com os dados intactos. Prefira isso a restaurar, se o problema não for da versão nova.

Restaurar perde a telemetria e as mudanças de alerta posteriores ao backup, e devolve as vulnerabilidades da v1.0.4. É solução de horas, não destino.

Numa sessão nova, repita as definições da [primeira etapa](#primeira-etapa-publicar-os-limites). O resto vem dos arquivos gravados nos passos 1 e 5. A função para antes de `docker stop`, `mv` e `tar` se o commit gravado não for fixo, se o valor for `HEAD` ou se o `sha256sum -c` falhar. Neste último caso o backup não serve, e a saída é consertar para a frente com a v1.1.2.

```bash
rollback_o2() {
  local soma backup anterior telemetria
  soma=/var/backups/goblinshift-o2-backup.sha256
  telemetria=/srv/goblinshift/telemetry
  anterior=$(sudo cat /var/backups/goblinshift-o2-commit-anterior.txt) || return 1
  [[ "$anterior" =~ ^[0-9a-f]{7,40}$ ]] || { echo "commit fixo exigido, achei: $anterior"; return 1; }
  backup=$(sudo awk '{print $2}' "$soma") || return 1
  [ -n "$backup" ] || return 1
  sudo sha256sum -c "$soma" || return 1

  sudo docker stop -t 60 goblinshift-openobserve-1 || return 1
  # Fica para diagnóstico; apague depois se faltar espaço.
  sudo mv "$telemetria/data" "$telemetria/data.v1.1.2-$(date -u +%Y%m%dT%H%M%SZ)" || return 1
  sudo tar -C "$telemetria" --numeric-owner -xzpSf "$backup" || return 1
  sudo ls -ld "$telemetria/data" "$telemetria/data/db" || return 1

  curl -fsS -X PATCH -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
    -d "{\"git_commit_sha\":\"$anterior\"}" "$API" || return 1
  publicar
}
rollback_o2
```

Confira como acima, com a imagem antiga: `publicar` termina em `finished`, o log diz `DB_SCHEMA_VERSION match, skipping db upgrade`, e o `provision` mostra as mesmas 16 linhas. O Coolify recria os três serviços de novo, com queda do banco: rode antes a conferência de imagens do início da seção, porque o rollback publica como qualquer outra publicação. Depois reverta o PR na `main` para o repositório voltar a descrever a produção. A restauração precisa do `$OLD` na VPS (passo 2).

### Ensaio local (2026-11-05)

Compose derivado do `deploy/coolify/infra.json`, com os mesmos tetos de memória, CPU e processos, Postgres e Collector reais, em volumes nomeados no lugar dos binds, em arm64. A imagem amd64, a da VPS, repetiu a migração sob emulação. O que o ensaio não cobre: o Coolify, os rótulos que ele acrescenta, e o tamanho real do banco de produção.

| Passo | Resultado |
|---|---|
| v1.0.4: `provision`, 23 mil spans (20 mil depois de uma reinicialização e 3 mil ainda no WAL) e notificações chegando | 16 alertas, 3 destinos, 1 template |
| Publicar direto do `ff88bebb`, sem os limites | Plano recria Postgres, Collector e OpenObserve |
| Publicar a `main` com a v1.0.4 (primeira etapa) | Recria os três e aplica os limites; hash novo nos três |
| Trocar para a v1.1.2 no mesmo volume, já com os limites | Saudável em 3,3 s; 36 migrações em 0,13 s; WAL reaplicado; hash do Postgres e do Collector sem mudança no Compose; o Coolify os recria mesmo assim |
| Comparar antes e depois | 16 alertas iguais, só com os 3 campos novos; template e destinos iguais; os 23 mil spans, sem perda nem duplicata |
| Agendador depois da troca | Alerta de teste a cada minuto seguiu notificando; `gs-heartbeat` notificou às 11:00:30 no horário local do ensaio; o Collector seguiu gravando métricas |
| `provision` de novo na v1.1.2 | Tudo `atualizado`, nada criado ou removido; nada mudou |
| Voltar para a v1.0.4 no mesmo volume | Falha: laço de reinício com 36 migrações desconhecidas |
| v1.1.2 de novo depois dessa falha | Estado idêntico ao de antes da tentativa |
| Restaurar o backup e subir a v1.0.4 | Estado idêntico ao anterior à troca; os 2 mil spans gravados depois do backup se perderam, como esperado |
| Mesma migração na imagem amd64, sob emulação, a partir do mesmo backup | 36 migrações; 16 alertas e os 23 mil spans preservados, com os mesmos 3 campos novos |
| Carga: cerca de 340 mil spans e consultas agregadas, sob o teto de 512 MiB | Pico de 420 MiB na v1.0.4 e 438 MiB na v1.1.2; até 31 e 27 processos (teto 128); sem OOM e sem consulta com erro |

**Limite de ingestão, nas duas versões.** A memtable tem teto de 64 MiB e só gira pelo prazo de 600 s, conferido por um laço que também dorme 600 s. Uma rajada que enche o teto, cerca de 160 mil spans do ensaio em menos de um minuto, faz o OpenObserve responder 503 a tudo, métricas do Collector inclusive, por até 20 minutos: medido de 13:31 a 13:51 UTC na v1.1.2, e a v1.0.4 tem o mesmo código. Não é regressão, e o tráfego real fica longe disso, mas 503 repetido no log do Collector depois de um pico é isso, e passa sozinho.

## Entrega pelo Collector e diagnóstico da pipeline

O ingresso OTLP autenticado responder 200 confirma aceitação naquele ponto, não persistência no
OpenObserve. Para diagnosticar uma lacuna, compare IDs efetivamente consultáveis, spans aceitos e
recusados no receiver, fila **de traces**, requisições em voo e atividade do cliente HTTP. A fila
agregada inclui logs e métricas; não a interprete como se fosse somente de traces. Um retry pode
estar em voo com a fila vazia, e uma confirmação perdida pode retransmitir o mesmo ID.

Na versão fixada do Collector, 0.162.0, `otelcol_exporter_send_failed_spans` não é um contador de
cada resposta HTTP 503 transitória. O observador envolve o laço de retry e registra falha quando
a operação termina com erro. Durante retries, ou depois de recuperação bem-sucedida, a série
pode continuar ausente. Isso não equivale a zero erros ou a dados perdidos. Observe as tentativas
e respostas do destino, `http_client_request_duration_count` e
`otelcol_exporter_in_flight_requests` com `data_type="traces"`, além da entrega após recuperação.
A ordem está em [base_exporter.go](https://github.com/open-telemetry/opentelemetry-collector/blob/v0.162.0/exporter/exporterhelper/internal/base_exporter.go),
e o registro no fim da operação em
[obs_report_sender.go](https://github.com/open-telemetry/opentelemetry-collector/blob/v0.162.0/exporter/exporterhelper/internal/obs_report_sender.go).

Relatórios devem distinguir instrumento observado, série ainda não emitida e falha de coleta;
preserve ausências como `null` com o motivo, sem preencher zeros. Recusa no ingresso, falha ao
enfileirar, pendência, duplicata e descarte deliberado são estados distintos. Nos testes, o sink
registra status e término de cada tentativa e o OpenObserve é consultado pelo stream exclusivo;
tentativa iniciada e captura no sink sozinhas não comprovam toda a entrega.

As filas atuais são em memória e as tentativas têm janela finita. Reinício, fila cheia ou
indisponibilidade prolongada podem perder dados; preservar principais contra sampling não
fornece persistência nem exactly-once. O episódio de 503 de até 20 minutos descrito acima não
é uma duração que o Collector esteja comprovadamente dimensionado para suportar. A configuração
permanece sem sampler (`ALWAYS_ON`, probabilidade `1,0`, zero amostragem em
`docker/otel-collector/config.yaml`): o baseline local de 30 rodadas no commit `babcf3bd` decidiu
`keep_all` (`within_budget`, `sampling_percentage = null`), dispensando a redução auxiliar T4.

### Baseline local do Collector

Na raiz do projeto, `uv run --no-sync python -m tests.openobserve.collector_baseline
--output-root relatorios/observabilidade --rounds 3` executa dez cenários, cada um em três
rodadas sequenciais, com stream e runtime exclusivos. São entradas sintéticas: repouso de 30 s,
mistura dos cinco produtores, 20 HTTP/s por 60 s sem/com 16 SQL por principal, erro predominante,
lote de 2048 SQL com 2 KiB, principais tardios, pressão, 503 e ACK perdido. Isso não estima o
tráfego real nem a capacidade da VPS. Os limites permanecem 256 MiB, 0,25 CPU e 64 processos,
com limiter 180/40 MiB a cada segundo. O baseline conserva 100%, `ALWAYS_ON`, probabilidade 1,0.

Os três fluxos precisam demonstrar a oferta prescrita: exatamente 1200 principais, variantes de
1200/20400 spans e mistura de erro com 20420 IDs, em janela de 60 s (até 60,05 s de prolongamento,
com 1 µs de tolerância numérica, `1..4` envios em voo e zero `flow_admission_rejections`, sem
compensação pela drenagem). O slot alvo de 20/s é **50 ms** (~0,083% da janela), admitindo até
**1%** das ofertas (`<= 12/1200`) acima de 50 ms com teto individual de **500 ms** (± 1 µs); os
1200 lotes são pré-construídos e o GC é pausado apenas na janela de oferta (restaurado em `finally`).
Não é uma taxa substituta escolhida pelo resultado. Subcarga, campos ausentes/não finitos, mais de
12/1200 ofertas acima de 50 ms ou atraso acima de 500 ms dão `inconclusive`, mesmo com todos os IDs
chegando e drenagem rápida. Respostas lentas que oferecem 1200 eventos em 240 s não demonstram o
orçamento de 20/s. Oferta, duração sintética dos spans e drenagem após o último ingresso têm medições
separadas.

O catálogo auxiliar é estritamente o corpus SQL sintético capturado em T2: scope SQLAlchemy,
PostgreSQL e atributos/tipos declarados. Chave nova, `main` inválido, browser/CI ou outro produtor
fica desconhecido e é conservado. `main=true`, nomes principais, ERROR e atributos SLO/alerta
têm precedência de preservação. Esse classificador é análise local; não foi instalado no Collector.

O relatório agregado fica em diretório novo por manifesto SHA-256 completo das fontes e instante
UTC. O CLI valida os hashes dos gates em `collector-work/t3-gates.json`, mede a reserva de disco
e grava um relatório de erro/interrupção com saída não zero se não completar. Tokens, SQL, payloads
e IDs individuais de spans não entram nele; a reconciliação ocorre em memória. Cada rodada contém
as contagens por classe, bytes serializados de ingresso incluindo retries, tempos de drenagem e
consulta, corpos divergentes, recusas, pendência, duplicatas e snapshots de recursos/filas de traces.
Bytes por classe representam a serialização individual do corpus; o histograma HTTP nativo inclui
todos os sinais e é identificado assim. Deltas só existem quando as duas amostras foram observadas;
uma série inicial ausente não é substituída por zero. No repouso, consulta de traces não se aplica.

`enqueue_failed_spans` também pode estar ausente: a
[implementação fixada da fila](https://github.com/open-telemetry/opentelemetry-collector/blob/v0.162.0/exporter/exporterhelper/internal/queue/obs_queue.go)
só acrescenta esse contador quando `Offer` falha. Isso fica `not_emitted/null`, distinto de falha de
scrape. A configuração atual herda retry inicial de 5 s, intervalo máximo de 30 s e janela de 5 min
da [versão fixada](https://github.com/open-telemetry/opentelemetry-collector/blob/v0.162.0/config/configretry/metadata.yaml);
a [fila padrão](https://github.com/open-telemetry/opentelemetry-collector/blob/v0.162.0/exporter/exporterhelper/internal/queue_sender.go)
tem 1000 requisições e dez consumidores por sinal. Não são spans nem garantia de cinco minutos de
tráfego armazenado; a janela de retry não torna durável a fila em memória.

`keep_all` exige 30 rodadas completas, gates e instrumentos necessários presentes, principais e
desconhecidos intactos, filas drenadas e ausência de déficit saudável. Registra-se a concorrência:
um banco leve ativo permite concluir que a coleta integral funcionou nessa janela, sem extrapolar
capacidade isolada. Déficit auxiliar repetido nas três rodadas, ausente sem SQL, só resulta em
`investigate_auxiliary` quando sua atribuição está livre de contenção externa. Falta de métrica,
rodada, gate ou reconciliação resulta em `inconclusive`; o percentual preliminar é sempre `null`.

Para atribuição, snapshots antes/depois não bastam: um consumidor pode nascer e terminar durante
a carga. Cada rodada observa um stream Docker ao vivo, iniciado antes da oferta e mantido até
depois da drenagem/consulta. Duas execuções de `true` no probe próprio delimitam o feed; seus
eventos confirmados funcionam como barreiras, sem emitir spans ou métricas da aplicação. IDs
inteiros dos recursos da sessão e do reaper próprio definem a exclusão, sem regra por nome ou
imagem. Consumidores alheios ficam apenas em contagens, estados normalizados e digests de ID;
Args, env, nomes e headers não são registrados. O feed/armazenamento é limitado a 4096 eventos
e identidades por rodada. Desconexão, barreira ausente, cobertura incompleta ou truncamento
impedem atribuição/T4; coleta integral saudável continua podendo resultar em `keep_all` com
consumidores observados. O [SDK fixado](https://github.com/docker/docker-py/blob/7.2.0/docs/client.rst)
expõe o stream cancelável; a observação ao vivo evita inferir a janela a partir do
[histórico Docker limitado a 256 eventos](https://docs.docker.com/reference/cli/docker/system/events/).

Os negativos unitários injetam somente o preflight necessário ao erro que exercitam. O CLI
real continua exigindo livre −10 GB de pico −12 GB de margem **>140 GB**; o teste dedicado de
disco controlado preserva essa fronteira estrita e verifica que Docker não é chamado antes dela.

**Resultado da matriz 30x (`babcf3bd`, 2026-12-05).** Após limpeza prévia de `9,44 GB` em disco
(`9.439.993.856` bytes em `disk-cleanup-2026-12-05-receipt.json`, preflight com
`reserve_bytes=151335597056`) e aprovação prévia da suíte OpenObserve completa em `f1d369a2`
(`138 passed, 0 failed, 0 skipped` em `975,92 s`, incluindo os 3 pares da composição integrada I1),
a matriz de 30 rodadas (`manifest_sha256=9886cf327ca20d6f9f3b79a5eb70866b34bed6729a07b9afbf81b44f5c55da1b`,
`report.json` em `.superpowers/sdd/2026-12-04-observabilidade/collector-work/matrix-babcf3bd/reports/9886cf327ca20d6f9f3b79a5eb70866b34bed6729a07b9afbf81b44f5c55da1b/20261205T103757.319931Z/report.json`)
encerrou com `state="complete"`, 7/7 gates em `passed`, `errors=[]`, `30/30` rodadas completas e
decisão **`keep_all`** (`reason_codes=["within_budget"]`, `sampling_percentage=null`). Em todas as
30 rodadas: `essential_missing=0`, `unknown_missing=0`, `body_mismatches=0`, `unaccounted=0`,
`pending_after=0`, `deliberately_sampled=0`, `oom=false`, `restarts=0` (as 6 duplicatas totais são
exatamente 2 por rodada no cenário esperado `ack_lost`); `capacity_isolated=false` (`113` registros
de consumidor externo por banco leve ativo no host, cenário explicitamente válido para `keep_all`
sem extrapolar capacidade isolada). Nas 9 rodadas de fluxo (`flow_no_aux`, `flow_aux`,
`error_majority` × 3), todas mantiveram `1200` ofertas em `60,000882 s..60,005046 s`, `0` rejeições
de admissão, `0/1200` ofertas acima de `50 ms`, pico de atraso de agendamento de `0,027303 s`
(`flow_aux` r3) e drenagem de `1,993 s..31,406 s`. Nenhuma taxa de redução foi adotada e T4 foi
dispensada.

## Testes

```bash
uv run pytest tests/openobserve -m "not openobserve"   # catálogo, segredos e relatório, sem Docker
uv run pytest -m openobserve                           # OpenObserve e Collector reais (Testcontainers)
```

Os testes com Docker (também na CI, no job paralelo "SLOs e alertas (OpenObserve)", fora do orçamento do commit stage; o cenário do agendador leva cerca de 2 min) sobem a mesma imagem do OpenObserve e do Collector do `compose.yaml`, com a configuração real do Collector, e provam: o SLI de cada consulta com valores calculados à mão; os limites da queima (exatamente 4x dispara, logo abaixo não; mínimo de eventos em cada janela; queima que já parou); a fila cheia sustentada; o disco acima de 85% só no ponto de montagem cheio; as causas lidas do span da manutenção (execução presa, limitador de exclusões, exclusão atrasada, capacidade global acima de 85% o período todo, storage sem sentinela, limitador de ausentes, objetos marcados `missing`, objetos ilegíveis, arquivos não removidos, varredura, limpeza de temporários e ciclos falhando em três voltas); os contadores de eventos em qualquer span `main`; o executor que não inicia em três tentativas; a ausência de voltas e de traces, inclusive num período sem nenhum dado; e, com o agendador de verdade, que a queima, a causa e a ausência notificam e que o tráfego normal só produz o heartbeat. Só nos testes o OpenObserve roda com `ZO_SKIP_SSRF_CHECKS`, porque o receptor de webhooks está num IP privado.
