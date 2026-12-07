# Trilha B — Observabilidade de Webhooks, Dashboards IaC, Docs `30 MiB` & Sync `edge` Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Cobrir Webhooks HMAC com telemetria wide-event, métricas de backlog na manutenção e alertas OpenObserve, adicionar provisionamento idempotente de 3 dashboards IaC no OpenObserve `v1.1.2`, alinhar os documentos legais ao teto de `30 MiB` e sincronizar o recurso Coolify `edge` em produção.

**Architecture:** `WebhookDispatcher._emit_telemetry` promove `webhook.delivery` a wide event (`main=True`, `WideEventKind.WEBHOOK_DELIVERY`, `ServiceRole.MAINTENANCE`), enquanto um novo ciclo `"webhooks"` na manutenção lê o backlog vencido em `webhook_delivery` usando o índice parcial existente (zero migration) e drena falhas do sub-tick de despacho. No módulo `deploy/openobserve`, adicionam-se 3 SQLs/alertas de webhooks e um novo módulo `dashboards.py` provisionado idempotentemente via API v2 do OpenObserve junto aos alertas.

**Tech Stack:** Python 3.14, SQLAlchemy 2, OpenTelemetry SDK, OpenObserve `v1.1.2` HTTP API, pytest, ruff, mypy.

**Spec:** `docs/superpowers/specs/2026-12-07-observabilidade-webhooks-e-media-mill-v3-design.md`

## Global Constraints

- `Hydrogen High` via `/swarm` (`workspace: "share"` para implementação, `workspace: "inherit"` para revisão independente).
- `git add <caminho>` explícito por arquivo; nunca `git add -A`/`.`, nunca `--no-verify`, nunca rastrear `.superpowers/`, `.agents/`, `AGENTS.md`, `GEMINI.md` ou segredos.
- Zero alteração em `/opt/coolify-release/receiver.py`.
- Nunca alterar `CURRENT_TERMS_VERSION = "v6"`.
- Nunca expor URLs de destino de webhook, segredos, payloads ou credenciais em spans, logs ou dashboards.
- Spans `webhook.delivery` (`main = true`) jamais entram nos denominadores dos 3 SLOs (`aceitacao`, `execucao`, `download`).
- Testes reais contra OpenObserve (`pytest -m openobserve`) rodam 1 comando pesado por vez (Mac 16 GB RAM) e limpam containers ao concluir.

## Review Focus

- `webhook.delivery` com `main = 'true'` vazar para as consultas SQL de `aceitacao`, `execucao` ou `download` se alguma consulta não filtrar `operation_name` ou `http_route`.
- `WebhookDispatchMonitor` perder ou duplicar falhas em concorrência ou vazar chaves fora de `LOGGED_FIELDS` / `WIDE_EVENT_FIELDS` (`test_span_fitness.py` e `test_log_fitness.py`).
- Provisionamento de dashboards no OpenObserve `v1.1.2` duplicar painéis na 2ª execução ou apagar/modificar dashboards que não começam com `prefix`.
- Divergência entre nomes de colunas nos SQLs dos dashboards (`_timestamp`, `service_name`, `maintenance_*`, `webhook_*`) e o schema declarado em `TRACE_COLUMNS` / `LOG_COLUMNS`.
- Nota legal do proxy de borda no `aviso-de-privacidade.md` manter coerência com `deploy/coolify/gateway.json` (`10m × 3 = 30 MiB`) e sem alterar a versão `v6`.

---

### Task 1: Telemetria Wide-Event de Webhooks e Backlog na Manutenção (`worker-webhooks-obs`)

**Files:**
- Modify: `src/goblinshift/platform/telemetry.py:188-197`
- Modify: `src/goblinshift/webhooks/dispatcher.py:391-429`
- Modify: `src/goblinshift/webhooks/store.py`
- Modify: `src/goblinshift/entrypoints/maintenance.py`
- Modify: `tests/security/test_span_fitness.py`
- Modify: `tests/webhooks/test_dispatcher.py`
- Modify: `tests/webhooks/test_store.py`
- Modify: `tests/runs/test_maintenance_cycle_event.py`

**Interfaces:**
- Produces:
  - `WideEventKind.WEBHOOK_DELIVERY = "webhook_delivery"` em `goblinshift.platform.telemetry`
  - `WEBHOOK_OVERDUE_AFTER = timedelta(minutes=5)` e `count_delivery_backlog(session: Session, now: datetime) -> tuple[int, int]` em `goblinshift.webhooks.store`
  - `WebhookDispatchMonitor` e ciclo `"webhooks"` emitindo `maintenance.webhooks_pending`, `maintenance.webhooks_overdue`, `maintenance.webhooks_dispatch_failed` e warning `alert="webhooks_overdue"` em `goblinshift.entrypoints.maintenance`

- [ ] **Step 1: Write failing tests for wide-event webhook telemetry, backlog query, and maintenance cycle metrics**
  - Em `tests/webhooks/test_dispatcher.py`: asserções garantindo `main is True`, `event.kind == WideEventKind.WEBHOOK_DELIVERY.value`, `service.role == ServiceRole.MAINTENANCE.value` nos spans `webhook.delivery`, sem URL/segredo.
  - Em `tests/webhooks/test_store.py`: `test_count_delivery_backlog_conta_pendentes_e_atrasadas_acima_de_5_min`.
  - Em `tests/runs/test_maintenance_cycle_event.py`: testar `WebhookDispatchMonitor` + ciclo de webhooks gravando `maintenance.webhooks_pending`, `maintenance.webhooks_overdue`, `maintenance.webhooks_dispatch_failed` e log `alert="webhooks_overdue"`.
  - Em `tests/security/test_span_fitness.py`: incluir produtor `webhook.delivery` na verificação de produtores `main = true`.
- [ ] **Step 2: Run tests to verify they fail**
  - Run: `uv run pytest tests/security/test_span_fitness.py tests/runs/test_maintenance_cycle_event.py`
- [ ] **Step 3: Implement `WideEventKind.WEBHOOK_DELIVERY`, span attributes in `WebhookDispatcher`, `count_delivery_backlog`, and `"webhooks"` cycle in `maintenance.py`**
  - Garantir zero uso de URL/segredo/payload em atributos ou logs e manter `_safe_dispatch_tick` resiliente.
- [ ] **Step 4: Run targeted tests**
  - Run: `uv run pytest tests/security/test_span_fitness.py tests/security/test_log_fitness.py tests/runs/test_maintenance_cycle_event.py tests/webhooks/test_dispatcher.py tests/webhooks/test_store.py`
- [ ] **Step 5: Commit task changes**

---

### Task 2: Alertas Webhooks & Dashboards IaC no OpenObserve `v1.1.2` (`worker-openobserve-iac`)

**Files:**
- Create: `deploy/openobserve/sql/causa-webhooks-atrasados.sql`
- Create: `deploy/openobserve/sql/causa-webhooks-falhando.sql`
- Create: `deploy/openobserve/sql/causa-webhooks-ssrf-bloqueado.sql`
- Create: `deploy/openobserve/dashboards.py`
- Create: `tests/openobserve/test_dashboards.py`
- Modify: `deploy/openobserve/catalog.py`
- Modify: `deploy/openobserve/client.py`
- Modify: `deploy/openobserve/provision.py`
- Modify: `deploy/openobserve/__main__.py`
- Modify: `deploy/openobserve/README.md`
- Modify: `tests/openobserve/test_catalog.py`
- Modify: `tests/openobserve/test_sql.py`
- Modify: `tests/openobserve/test_provision.py`
- Modify: `tests/openobserve/test_cli.py`

**Interfaces:**
- Consumes: `WideEventKind.WEBHOOK_DELIVERY`, `maintenance.webhooks_{pending,overdue,dispatch_failed}`, `webhook.{outcome,error_code,event_type,duration_ms}`
- Produces:
  - 3 novos alertas em `catalog.py` (total `40` alertas) e colunas em `CAUSE_COLUMNS`
  - `OpenObserve.{dashboards_named,dashboard,create_dashboard,update_dashboard,delete_dashboard}` em `deploy/openobserve/client.py`
  - `Dashboard` e `dashboards(stream: str, prefix: str, edge_stream: str = EDGE_STREAM, ci_stream: str = "default") -> list[Dashboard]` em `deploy/openobserve/dashboards.py`
  - `provision(..., dashboards: Sequence[Dashboard] = ())` em `deploy/openobserve/provision.py`

- [ ] **Step 1: Write failing unit and real-OpenObserve tests**
  - `tests/openobserve/test_catalog.py`: atualizar expectativa dos 40 alertas, `LOG_EVENT_ALERTS` (`"webhooks_overdue": "gs-causa-webhooks-atrasados"`) e `CYCLE_COUNTERS` (`"webhooks_overdue": "maintenance_webhooks_overdue"`).
  - `tests/openobserve/test_dashboards.py`: testar os 3 dashboards (`gs-slos-e-queima`, `gs-borda-e-pos-abertura`, `gs-webhooks-e-ci`), prefixos, IDs únicos e zero segredos.
  - `tests/openobserve/test_sql.py`: testar os 3 novos SQLs de webhooks e provar que spans `webhook.delivery` com `main=true` não afetam `sli(aceitacao)`, `sli(execucao)` nem `sli(download)`.
  - `tests/openobserve/test_provision.py`: testar criação, idempotência na 2ª execução, atualização no lugar, remoção de órfão com prefixo e preservação de dashboard alheio.
  - `tests/openobserve/test_cli.py`: garantir que `provision` encaminha `dashboards`.
- [ ] **Step 2: Run unit tests to verify failure**
  - Run: `uv run pytest tests/openobserve/test_catalog.py tests/openobserve/test_dashboards.py tests/openobserve/test_cli.py`
- [ ] **Step 3: Implement SQL files, `catalog.py`, `client.py`, `dashboards.py`, `provision.py`, `__main__.py`, and `README.md`**
- [ ] **Step 4: Run unit + real OpenObserve tests**
  - Run: `uv run pytest tests/openobserve/test_catalog.py tests/openobserve/test_dashboards.py tests/openobserve/test_cli.py tests/openobserve/test_provision_errors.py tests/openobserve/test_settings.py`
  - Run: `uv run pytest -m openobserve tests/openobserve/test_sql.py tests/openobserve/test_provision.py`
- [ ] **Step 5: Commit task changes**

---

### Task 3: Alinhamento Editorial Jurídico `30 MiB` (`worker-legal-docs`)

**Files:**
- Modify: `docs/legal/aviso-de-privacidade.md:179,361`
- Modify: `docs/legal/notas-internas.md:196,220-222`

- [ ] **Step 1: Atualizar item 5 e nota editorial `2026-12-07` em `docs/legal/aviso-de-privacidade.md` mantendo `v6` intacta**
- [ ] **Step 2: Atualizar notas de rotação do gateway em `docs/legal/notas-internas.md`**
- [ ] **Step 3: Validar `tests/identity/test_terms.py` e `tests/test_gateway_config.py`**
  - Run: `uv run pytest tests/identity/test_terms.py tests/test_gateway_config.py`
- [ ] **Step 4: Commit task changes**

---

### Task 4: Integração, Gate Local, Revisão Independente e Deploy VPS
- [ ] Integrar os 3 ramos na branch `feat/obs-webhooks-dashboards-e-legal`.
- [ ] Rodar `ruff check`, `ruff format --check`, `mypy --no-incremental src deploy`, `pytest` unitários/integração e `pytest -m openobserve` (0 skips).
- [ ] Revisões independentes `Hydrogen High` (`revisor-code` e `revisor-security`) até `APPROVED`.
- [ ] Push, PR contra `main`, aguardar 100% CI GREEN (`0` skips), merge na `main`.
- [ ] VPS (`ssh stillon`): aguardar `Coolify release`, rodar `python3 -m openobserve provision` (40 alertas + 3 dashboards, 2ª execução idempotente, `false_triggers=0`), sincronizar recurso Coolify `edge` (`tvpvf42dg6j3mpddcysf6fe5`), validar endpoints e saúde, gravar recibos em `.superpowers/sdd/2026-12-07-observabilidade-webhooks-e-edge/` e atualizar handoffs.
