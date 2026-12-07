# Webhooks HMAC + Atualização da Vitrine Pós-Lançamento Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans via `/swarm` (`Hydrogen High` workers) to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Entregar webhooks assinados com HMAC-SHA256 e anti-SSRF (API, outbox PostgreSQL, dispatcher no `gs-maintenance`, UI em Acesso, guia HMAC e i18n PT-BR/EN) e atualizar a vitrine pós-lançamento em `docs/img/vitrine/` em 1 PR coeso até merge e deploy.

**Architecture:** As rotas de webhooks em `/api/v1/webhooks` persistem endpoints (`AES-256-GCM` com AAD por conta+endpoint sobre chave em `/run/secrets/webhook_secret_key`) sem permissão `DELETE` para `gs_app` (apenas soft-delete). A transição terminal em `apply_transition()` aciona um hook injetado por entrypoint para gravar `webhook_delivery` na mesma transação; o processo `gs-maintenance` despacha lotes em sub-ciclos de 2 s usando conexão TCP pinada por IP com TLS SNI preservado e política anti-SSRF dupla. No front, `WebhooksSection` segue referências reais do Mobbin e padrões existentes (`NewKeyReveal`, `ConfirmDialog`, `FailureNotice`, zero estilos inline).

**Tech Stack:** Python 3.14, FastAPI, SQLAlchemy 2, Alembic, `cryptography>=50.0.0`, `httpx2`, PostgreSQL 18, TypeScript estrito, React 19, TanStack Query, Zod, Playwright, Vite.

**Spec:** `docs/superpowers/specs/2026-12-06-webhooks-hmac-e-vitrine-design.md` · `docs/adr/076-webhooks-assinados-e-egress-anti-ssrf.md`

## Global Constraints
- Orçamento contínuo Coolify: `2560/2560 MiB` (`tests/test_coolify_resource_limits.py`) — zero container novo contínuo.
- Zero env vars `*SECRET=` (`tests/test_compose_secrets.py`) — segredo sempre via `GS_WEBHOOK_SECRET_KEY_FILE`.
- `deploy/db-roles.sql` + `tests/test_db_roles.py`: `gs_app` não recebe `DELETE` em `webhook_endpoint` nem `webhook_delivery`.
- `tests/test_migration_503_incremental.py`: atualizar listas hardcoded com `"0049"` e `"0050"`.
- `tools/spectral/.spectral.yaml`: strings em request sempre com `maxLength`, arrays com `maxItems`, inteiros com `minimum`/`maximum`, modelos com `ConfigDict(extra="forbid")`.
- `tests/security/test_span_fitness.py` e `test_log_fitness.py`: zero exceções cruas/segredos/PII; todas as chaves registradas em `WIDE_EVENT_FIELDS`/`LOGGED_FIELDS`.
- `web/src/styles/classScale.test.ts`: zero novos `.css`, zero `style={...}`, zero classes `[...]`.

## Review Focus
1. **DNS Rebinding / IPv4-mapped IPv6 / Redirect SSRF:** Validar na criação e imediatamente antes de conectar ao socket TCP pinado; normalizar `::ffff:127.0.0.1` e `::ffff:169.254.169.254`; bloquear redirecionamentos `3xx` sem seguir `Location`.
2. **AES-GCM Cross-Tenant AAD:** Decriptação deve falhar se ciphertext+nonce forem movidos para outro `(owner_id, endpoint_id)`.
3. **Cancelamento em `DELETE /me` e Soft-Delete:** Entregas `pending` de conta em exclusão ou endpoint pausado/deletado não disparam HTTP e viram `canceled`.
4. **Higiene de Segredo One-Time & `REAUTH_REQUIRED`:** `signing_secret` retornado só em `POST /webhooks` e `POST /webhooks/{id}/rotate-secret` com `Cache-Control: no-store`, `gcTime: 0` no cliente e preservação de URL/eventos sem segredo ao voltar da reautenticação.
5. **Regras Spectral, Migration Lock & FK Indices:** `0049` cria tabelas com índices cobrindo todas as FKs (inclusive `run_id` nullable) e `audit_event` CHECK entra `NOT VALID` em `0049` e `VALIDATE` em `0050`.

---

### Task 1 (`wh-foundation`): Dependência, Settings, Cripto, Anti-SSRF, Tabelas, Migrations `0049`/`0050` e Secrets Infra
**Files:** `pyproject.toml`, `src/goblinshift/platform/settings.py`, `src/goblinshift/platform/telemetry.py`, `src/goblinshift/identity/audit.py`, `src/goblinshift/identity/tables.py`, `src/goblinshift/webhooks/{__init__,tables,crypto,ssrf}.py`, `migrations/versions/{0049_cria_webhooks_e_expande_audit_event,0050_valida_audit_event_webhooks}.py`, `migrations/env.py`, `tests/test_schema_drift.py`, `tests/test_migration_503_incremental.py`, `deploy/db-roles.sql`, `compose.yaml`, `compose.prod.yaml`, `deploy/coolify/app.json`, `scripts/dev-secrets.sh`, `tests/test_compose_secrets.py`, `tests/webhooks/test_{crypto,ssrf}.py`.
- [ ] Escrever e validar testes de cripto AES-GCM (AAD, rotação previous key, assinatura HMAC v1) e anti-SSRF (schemes/portas, literais, RFC1918/CGNAT/link-local/mapped-v6, IP pinning + SNI, redirects, truncamento > 4 KiB).
- [ ] Criar migrations `0049` e `0050`, atualizar `db-roles.sql`, `migrations/env.py`, `test_schema_drift.py`, `test_migration_503_incremental.py`, `compose*.yaml`, `app.json`, `test_compose_secrets.py`.
- [ ] Gate: `ruff`, `lint-imports`, `mypy`, `pytest tests/webhooks/ tests/test_migrations_* tests/test_compose_secrets.py tests/security/test_span_fitness.py tests/security/test_log_fitness.py`.

### Task 2A (`wh-store-dispatcher`, paralelo): Store, Hook Terminal em Runs, Dispatcher e `gs-maintenance`
**Files:** `src/goblinshift/webhooks/{store,dispatcher}.py`, `src/goblinshift/runs/{store,cancellation,maintenance}.py`, `src/goblinshift/runs/worker/coordinator.py`, `src/goblinshift/entrypoints/{maintenance,worker}.py`, `src/goblinshift/entrypoints/api/{runs_cancel,me_delete}.py`, `tests/webhooks/test_{store,dispatcher,run_enqueue}.py`.
- [ ] Implementar CRUD store, `enqueue_for_terminal_run`, `enqueue_test_delivery`, `purge_expired`, `purge_owner_batch` e `WebhookDispatcher` com backoff `[30, 120, 600, 3600]`, cancelamento em `DELETE /me`, e integração com sub-ticks de `2s` no `gs-maintenance`.
- [ ] Propagar hook opcional `on_terminal` em `apply_transition()` pelos entrypoints mantendo `import-linter` verde.

### Task 2B (`wh-api-openapi`, paralelo): Rotas REST `/api/v1/webhooks`, Authz, Contract Rules e Threat Model
**Files:** `src/goblinshift/entrypoints/api/webhooks.py`, `src/goblinshift/entrypoints/api/app.py`, `src/goblinshift/entrypoints/api/dependencies.py`, `tests/security/authz_matrix.py`, `scripts/contract_rules.py`, `tests/test_contract_rules.py`, `docs/seguranca/modelo-de-ameacas.md`, `tests/api/test_webhooks.py`.
- [ ] Implementar 7 endpoints conforme spec (`RecentSessionPrincipal` + `no-store` onde exigido), registrar em `authz_matrix.py`, `_TERMS_EXEMPT_ROUTES`, `contract_rules.py`, e documentar citações em `modelo-de-ameacas.md`.

### Task 2C (`wh-frontend-ui`, paralelo): `WebhooksSection`, Guia HMAC, i18n PT-BR/EN e Playwright E2E
**Files:** `web/src/account/{webhooksApi.ts,webhooksApi.test.ts,WebhooksSection.tsx,NewWebhookForm.tsx,WebhookSecretReveal.tsx,WebhookDeliveriesList.tsx,WebhooksSection.test.tsx,AccessPage.tsx,ApiGuidePage.tsx}`, `web/src/text.ts`, `web/src/i18n/en.ts`, `web/e2e/specs/webhooks.spec.ts`, `web/e2e/support/fakeApi.ts`.
- [ ] Implementar UI seguindo Mobbin (`PlanetScale`, `ElevenLabs`, `Resend`, `Vercel`), guia HMAC em PT-BR/EN, paridade de catálogo e jornada E2E com verificação `axe` desktop + mobile.

### Task 3 (`wh-vitrine-docs` + Coordenador): OpenAPI Export, `generate:api`, `README.md`, Vitrine e Gates Completos
- [ ] Integrar `2A → 2B → 2C`, exportar `web/openapi/openapi.json` e gerar `web/src/api/schema.d.ts`.
- [ ] Atualizar `README.md`, regenerar `docs/img/vitrine/` via `cd web && npm run vitrine`, validar `tests/test_vitrine_imagens.py` e toda a suíte backend/Postgres/frontend/Playwright/Spectral.

### Task 4 (`revisor-code`, `revisor-security`, `revisor-design`): 3 Revisões Independentes Paralelas
- [ ] Executar `/code-review`, `/security-review` e `/design-critique` com `Hydrogen High`; corrigir achados P0–P2 e revalidar delta.

### Task 5: Pré-Deploy VPS, PR, CI 100% Verde, Merge, Deploy, `db-roles.sql` e Handoffs
- [ ] Provisionar `/srv/goblinshift/secrets/webhook_secret_key` na VPS + backup `0600` local, abrir PR, aguardar todos os checks sem skip, fazer merge e deploy fora de `00:00–01:00 BRT`, aplicar `deploy/db-roles.sql` em produção, validar containers/health/journeys e atualizar `CONTINUACAO.md` e `docs/HANDOFF/retomada-goblinshift.md`.
