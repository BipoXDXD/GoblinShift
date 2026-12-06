# Lançamento Público + Salto de Produto e UI/UX (PR 1 + PR 2) — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use `superpowers:subagent-driven-development` + `superpowers:dispatching-parallel-agents` + `/swarm` (`Neon High` orquestra, `Hydrogen High` implementa e revisa). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fechar ADR 050 (A+G) e ADR 051 (C1 + alertas) no **PR 1**, entregar `source_preview` + comparador visual, reuso zero-copy de saída como entrada, CLI pública `gs`, i18n PT-BR/EN e elevação visual guiada pelo Mobbin no **PR 2**, e abrir cadastros públicos em produção (`GS_SIGNUP_MODE=open`) após validação completa.

**Architecture:** Dois PRs coordenados a partir da `main` (`37292eff`). PR 1 paralela 3 subtasks de infra/observabilidade em `workspace: "share"` e sincroniza VPS + receptor + OpenObserve após merge. PR 2 parte da `main` pós-PR 1 (`M_1`), executa migrations `0047`/`0048` em 2 passos (ADR 057), paraleliza 3 frentes backend/CLI, sincroniza OpenAPI/Zod, paraleliza 3 frentes frontend respeitando `classScale.test.ts`/`contrast.test.ts`/`check-budget.ts`, passa revisão independente + CI zero-skip e abre cadastros públicos em produção.

**Tech Stack:** Python 3.14, FastAPI, SQLAlchemy Core 2.1, PostgreSQL 18, Alembic, `httpx2`, OpenTelemetry Collector Contrib `0.162.0`, OpenObserve `v1.1.2`, Nginx, React 19, TypeScript 6, Tailwind v4, Vitest, Playwright + `@axe-core/playwright`.

**Spec:** [2026-12-06-lancamento-publico-e-salto-ux-design.md](file:///Users/01bipo/Documents/Projetos/Python/GoblinShift/docs/superpowers/specs/2026-12-06-lancamento-publico-e-salto-ux-design.md)

## Global Constraints

- **Workspace:** `/Users/01bipo/Documents/Projetos/Python/GoblinShift`; preservar todos os 8 worktrees existentes e arquivos locais não rastreados; autores paralelos usam `workspace: "share"`, revisores/ops usam `workspace: "inherit"`.
- **Git & Handoffs:** nunca usar `git add -A`/`.`, `--no-verify` ou `git push --force`; nunca commitar `CONTINUACAO.md`, `docs/HANDOFF/` ou `.superpowers/`.
- **Segredos:** zero exposição de tokens, senhas ou chaves (`GS_API_KEY`, `/etc/coolify-release/api-token`, segredos OpenObserve) em código, logs, stdout/stderr ou recibos.
- **Portões Python:** `.venv/bin/python -m pytest -q -p no:cacheprovider <alvo>` (zero skips!), `uv run ruff check`, `uv run ruff format --check`, `uv run --no-sync mypy --no-incremental` (sem caminhos posicionais), `uv run lint-imports`, `./scripts/openapi-owasp.sh web/openapi/openapi.json`.
- **Portões Web:** `npm --prefix web run typecheck`, `npm --prefix web run lint`, `npm --prefix web run format:check`, `npm --prefix web run knip`, `npm --prefix web run type-coverage`, `cd web && npx vitest run ... --maxWorkers=2`, `npm --prefix web run build && npm --prefix web run budget`, Playwright + `e2e:check-skips`.
- **Regras Frontend Inegociáveis:** `web/src/styles/classScale.test.ts` proíbe `style={{...}}`, cores cruas, valores Tailwind arbitrários e espaçamentos/sombras/z-index fora da escala; `contrast.test.ts` exige WCAG 2.2 AA; `text.test.ts` exige `"as goblins"` e `"Termos de Uso"`; D18/ADR 037 proíbe `fetch`→Blob de imagem e renderização de upload bruto.
- **Recursos (Mac 16 GB RAM):** no máximo 4 workers ativos simultaneamente; serializar comandos pesados de Docker/Testcontainers/Playwright E2E para no máximo 1 por vez.

## Review Focus

1. Nginx sem Collector ativo e gate zero-skip: `test_nginx_logs.py` prova inicialização limpa sem UDP listener e `test_docs_operacao.py` substitui o antigo `pytest.skip`.
2. Validação SQL de stream de logs virgem no OpenObserve: `provision.py` semeia 1 evento neutro em `edge_refusals` antes de `_validate_queries()`.
3. Reuso zero-copy de `StoredObject` (ADR 007): reuso de saída do Detox ou reuso múltiplo do mesmo artefato não falha em `UNIQUE`, não cobra cota dupla e resiste à exclusão independente de artefato vs upload.
4. D18 + Teto de 220 arquivos + CSP `style-src 'self'`: `image-forge` grava `preview` antes de `source_preview` e `BeforeAfterCompare` posiciona split via atributo `data-split="0..100"` no CSS (zero inline style).
5. Orçamento de bundle e reatividade do i18n: `web/src/i18n/en.ts` sob demanda via `import("./en")` com zero acréscimo ao bundle inicial PT-BR (<= 180 KB gzip).

---

## FASE 0 — Spec e Plano na Base da Onda

- [x] Atualizar título do `/swarm`, abrir `feat/pr1-borda-observabilidade-adr050-051` a partir de `main` (`37292eff`), gravar spec e plano e commitar.

## PR 1 — Infraestrutura, Borda e Observabilidade (`feat/pr1-borda-observabilidade-adr050-051`)

### Task 1A (`task1a-adr050`): ADR 050 (A + G)

**Files:** `deploy/coolify/release/receiver.py`, `deploy/coolify/release/test_receiver.py`, `tests/test_api_probe_under_limit.py`, `tests/test_probe_consumers.py`, `docs/adr/050-sondas-de-saude-sob-o-teto-de-concorrencia.md`, `deploy/coolify/README.md`

- [ ] Escrever testes falhando em `test_receiver.py` (retry `[503, 503, 200]`, timeout com `503` contínuo, `503 text/plain` rejeitado, `ConnectionRefusedError` recuperado), `test_api_probe_under_limit.py` (uvicorn real com `--limit-concurrency 72` e sonda `/livez` de `app.json`) e `test_probe_consumers.py` (premissas de `app.json`, Caddy e `receiver.py`).
- [ ] Implementar constantes e laço de retry de readiness (120 s / 2 s / somente `200`) em `deploy/coolify/release/receiver.py`.
- [ ] Atualizar `docs/adr/050-sondas-de-saude-sob-o-teto-de-concorrencia.md` (`aceito`) e `deploy/coolify/README.md`.
- [ ] Validar com `.venv/bin/python -m pytest -q -p no:cacheprovider deploy/coolify/release/test_receiver.py tests/test_api_probe_under_limit.py tests/test_probe_consumers.py tests/test_api_server_limits.py tests/test_coolify_healthchecks.py`.

### Task 1B (`task1b-adr051-nginx-collector`): ADR 051 C1 (Nginx + Collector `logs/edge`)

**Files:** `docker/nginx/templates/access-log.conf.template`, `docker/nginx/templates/default.conf.template`, `docker/otel-collector/config.yaml`, `tests/test_nginx_logs.py`, `tests/test_docs_operacao.py`, `tests/openobserve/test_collector_config.py`, `tests/openobserve/test_saturation_runbook.py`

- [ ] Confirmar operadores `udplog` + `logdedup` na imagem `otel/opentelemetry-collector-contrib:0.162.0`.
- [ ] Adicionar `map "$status:$upstream_status" $edge_refused` em `access-log.conf.template` e `access_log syslog:server=172.30.0.250:5514,tag=gs_edge privacy if=$edge_refused;` em `default.conf.template`.
- [ ] Configurar `udplog/edge`, `logdedup/edge`, `otlphttp/openobserve_edge` (`stream-name: edge_refusals`) e pipeline `logs/edge` (`memory_limiter` primeiro) em `docker/otel-collector/config.yaml`.
- [ ] Atualizar `tests/test_nginx_logs.py`, substituir skip em `tests/test_docs_operacao.py`, e atualizar `tests/openobserve/test_collector_config.py` + `tests/openobserve/test_saturation_runbook.py`.

### Task 1C (`task1c-adr051-openobserve-alerts`): ADR 051 C1 (Alertas OpenObserve `logs` + Seeding)

**Files:** `deploy/openobserve/client.py`, `deploy/openobserve/provision.py`, `deploy/openobserve/catalog.py`, `deploy/openobserve/README.md`, `deploy/openobserve/sql/causa-borda-sem-ip-real.sql`, `deploy/openobserve/sql/causa-borda-limitando.sql`, `tests/openobserve/test_catalog.py`, `tests/openobserve/test_alert_firing.py`, `docs/adr/051-recusas-da-borda-no-openobserve.md`

- [ ] Implementar `ingest_logs()` em `client.py` e semeadura de schema `logs` em `provision.py` antes de `_validate_queries()`.
- [ ] Adicionar `gs-causa-borda-sem-ip-real` e `gs-causa-borda-limitando` gerando prefixos dinamicamente de `docker/gateway/sites/cloudflare-ips.conf` (evitando prefixos de coluna reservados pelo teste de contadores).
- [ ] Cobrir os 4 cenários reais do ADR 051 Compliance #4 em `test_alert_firing.py` e atualizar `test_catalog.py`, `docs/adr/051-...` (`aceito`) e `deploy/openobserve/README.md`.

### Gate, Merge e Deploy PR 1

- [ ] Integrar `1A`, `1B`, `1C`, rodar suítes completas locais sem skip, revisar com `revisor-pr1` (`Hydrogen High`), abrir PR 1, aguardar CI 100%, mesclar em `main` (`M_1`), sincronizar Coolify `app` + `infra` para `M_1`, atualizar `receiver.py` no host conforme `ISOLATION.md`, provisionar catálogo completo de alertas no OpenObserve de produção e confirmar `8/8` saudáveis + jornadas ao vivo.

---

## PR 2 — Produto, Plataforma, i18n, Comparador e Elevação Visual (`feat/pr2-produto-cli-i18n-ux`)

### Task 2.0 (`task2-foundation-db`, sequencial): Migrations `0047` + `0048` & Schema

**Files:** `migrations/versions/0047_expande_source_preview_e_reuso_upload.py`, `migrations/versions/0048_valida_source_preview_e_reuso_upload.py`, `src/goblinshift/files/states.py`, `src/goblinshift/files/tables.py`

- [ ] Expandir `artifact` (`source_preview` + constraint `NOT VALID` em `0047`) e trocar `upload.object_id` único por índice não-único `upload_object_id_idx`; validar e consolidar em `0048` (ADR 057). Atualizar `states.py` e `tables.py`.

### Onda 2A — Backend & CLI (paralela)

- [ ] **Task 2A (`task2a-source-preview`):** `Preview.role`, `image-forge` `source_preview` gravado após `preview` (teto 220), `open_source_preview` e `GET /api/v1/artifacts/{artifact_id}/source-preview`.
- [ ] **Task 2B (`task2b-artifact-reuse`):** `reuse_artifact_as_upload` zero-copy em `files/uploads.py`, `POST /api/v1/artifacts/{artifact_id}/reuse` em `entrypoints/api/artifact_reuse.py` e testes completos (Detox, reuso duplo, exclusão cruzada ADR 007, BOLA 404, cotas, idempotência).
- [ ] **Task 2C (`task2c-public-cli`):** `src/goblinshift/entrypoints/cli.py` + `pyproject.toml` (`gs`) + `tests/test_public_cli.py` + `README.md`.

### Task 2.1 (Sequencial): Sincronia OpenAPI + Zod + `schema.d.ts`

- [ ] Exportar `openapi.json`, rodar `./scripts/openapi-owasp.sh`, `test_openapi_export.py`, `npm run generate:api` e atualizar enums/helpers em `web/src/runs/api.ts` e `web/src/runs/preview/api.ts`.

### Onda 2B — Frontend (paralela)

- [ ] **Task 2D (`task2d-i18n`):** `web/src/i18n/{locale,en,context,LocaleSwitcher,i18n.test}.ts(x)`, reatividade em `text.ts`/`format.ts`/`titles.ts`/`Layout.tsx`/`routes.tsx`, aviso EN em `LegalPage.tsx` e docs CLI `gs` em `ApiGuidePage.tsx`.
- [ ] **Task 2E (`task2e-comparator-and-reuse-ui`):** `BeforeAfterCompare.{tsx,css,test.tsx}` (divisória + lado a lado, teclado, zero inline style), `ReuseArtifactMenu.{tsx,test.tsx}`, `?upload=<id>` em `useUploadBatch.ts`/`WorkbenchPage.tsx` e `e2e/specs/before-after-and-reuse.spec.ts`.
- [ ] **Task 2F (`task2f-visual-elevation`):** Elevação visual Mobbin + Impeccable + WCAG 2.2 AA em `HomePage.tsx`, `Workbench.tsx`, `ItemComparison.tsx`, `HistoryPage.tsx`, `RunList.tsx`, mantendo 100% de `classScale.test.ts`, `contrast.test.ts`, `check-budget.ts`, `knip`, `type-coverage`.

### Gate, Merge, Deploy PR 2 e Abertura Pública (`GS_SIGNUP_MODE=open`)

- [ ] Integrar `2D`/`2E`/`2F`, rodar suítes completas locais (Python + Web + Playwright/axe zero skips), revisar com `revisor-pr2` (`Hydrogen High`), abrir PR 2, aguardar CI verde, mesclar em `main` (`M_2`), aguardar release.
- [ ] Worker `vps-launch-open`: sincronizar Coolify `app` + `infra` para `M_2`, conferir `migrate-1` (`0047`+`0048`), conferir alertas no OpenObserve, ativar `GS_SIGNUP_MODE=open` e limpar vars legadas não usadas na UI do Coolify via API, reimplantar `app`, validar `8/8`, `/readyz`, `/livez` e disparar `e2e-vps.yml` + `e2e-producao.yml` em `success`.
- [ ] Voltar checkout raiz para `main`, atualizar handoffs (`CONTINUACAO.md`, `retomada-goblinshift.md`, `.superpowers/sdd/2026-12-06-lancamento-publico-e-salto-ux/`), postar `[done]` no swarm e entregar resumo completo.
