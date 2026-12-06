# Fechamento de #442, #564 e #366 pré-abertura — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:dispatching-parallel-agents + `/swarm` (`Neon High` coordena, `Hydrogen High` implementa). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fechar todas as pendências restantes das issues `#442`, `#564` e `#366` na `main` (`9acb3171`), deixando o GoblinShift pronto para a abertura pública com zero dívidas das três guarda-chuvas.

**Architecture:** Entrega dividida em 2 PRs. O **PR A** (`feat/fechamento-issues-pre-abertura`) executa em paralelo 5 subtasks disjuntas de código/banco/docs/front/CI (Tasks 1–5) e consolida na Onda 2 com a atualização jurídica `v6` (Task 6), fechando `#564` e toda a parte de código/docs de `#442`. Após merge e publicação do PR A + confirmação explícita do dono para provisionar senhas na VPS, o **PR B** (`feat/db-roles-runtime-366`, Task 7) conclui o cutover de menor privilégio do `#366` (ADR 055) em produção e encerra as 3 issues.

**Tech Stack:** Python 3.14, FastAPI, SQLAlchemy Core 2.1, PostgreSQL 18 (Testcontainers), pytest; React 19, TypeScript 6, TanStack Query 5, Zod 4, Vitest, Playwright + axe; Node 24/26, `@stoplight/spectral-cli` + `@stoplight/spectral-owasp-ruleset`; Docker Compose / Coolify.

**Spec:** [2026-12-05-fechamento-issues-pre-abertura-design.md](file:///Users/01bipo/Documents/Projetos/Python/GoblinShift/docs/superpowers/specs/2026-12-05-fechamento-issues-pre-abertura-design.md)

## Global Constraints

- **Pasta única:** trabalhar exclusivamente em `/Users/01bipo/Documents/Projetos/Python/GoblinShift`; nunca criar clones, worktrees ou editar arquivos em `/tmp`. Preservar todos os arquivos untracked e os 8 worktrees existentes.
- **Orquestração:** `Neon High` (`gemini-4-neon-high`) coordena e faz `git add <caminho>` / `git commit`; workers `Hydrogen High` (`gemini-4-hydrogen-high`) com `workspace: "inherit"` implementam **apenas** os arquivos da própria Task e **nunca** executam `git commit`, `git checkout`, `git add .` nem `git push`.
- **Recursos (Mac 16 GB RAM):** no máximo 4 workers simultâneos; no máximo **1 comando pesado por vez** (Docker/Testcontainers/Playwright E2E), coordenado pelo orquestrador; remover quaisquer containers de teste criados.
- **Portões Python:** `.venv/bin/python -m pytest -q -p no:cacheprovider <alvo>` (zero `skip`), `uv run ruff check <arquivos>`, `uv run ruff format --check <arquivos>`, `uv run --no-sync mypy --no-incremental` (sem passar caminhos posicionais), `uv run lint-imports`.
- **Portões Front (`web/`):** `npm --prefix web run typecheck`, `npm --prefix web run lint`, `npm --prefix web run format:check`, `npm --prefix web run knip`, `npm --prefix web run type-coverage`, `cd web && npx vitest run <arquivos> --maxWorkers=2`, `cd web && npx playwright test -c e2e <spec>` + `npm --prefix web run e2e:check-phases`.
- **Portões CI / Workflows:** todo step npm em `.github/workflows/*.yml` usa `--ignore-scripts`; actions pinadas por SHA de 40 hex; jobs respeitam `timeout-minutes` (`tests/test_ci_job_timeouts.py`, `tests/test_ci_npm_scripts.py`, `tests/test_ci_zizmor.py`, `tests/test_ci_contrato_compativel.py`).
- **Segurança & Privacidade:** nunca expor valores de segredos em logs, código ou commits; nenhuma alteração de produção (`ssh stillon` / Coolify) sem confirmação explícita e fora de `00:00–01:00 BRT`.

## Review Focus

1. **Upload excluído enquanto uma Run o usa (Task 1):** `request_deletion` não pode anular `original_name` enquanto houver `object_use` aberto (`ended_at IS NULL`), porque o worker precisa do nome; deve anular na hora se não houver uso aberto, e após o fim do uso em `anonymize_deleted_uploads`. Coberto por `test_excluir_upload_em_uso_mantem_o_nome_ate_o_fim_do_uso` e `test_excluir_upload_sem_uso_anula_o_nome_na_mesma_transacao`.
2. **Upload vencido pela manutenção sem pedido do titular (Task 1):** `release_many` impõe teto `created_at + UPLOAD_MAX_LIFETIME`, mas um upload expirado normalmente (`deleted_at >= expires_at`) mantém `original_name` por 30 dias para histórico, saindo só em `created_at <= now - NAME_AFTER`. Coberto por `test_upload_vencido_pela_manutencao_guarda_o_nome_ate_30_dias`.
3. **`entrypoint` do Postgres em `deploy/coolify/infra.json` ignorar `command` (Task 2):** `infra.json` usa `entrypoint: ["/bin/sh", "-ec", "test -f ... && exec docker-entrypoint.sh postgres"]` sem `"$@"`; colocar `command: ["-c", "max_connections=100"]` sem passar `"$@"` e `"--"` no entrypoint silenciaria a flag. Coberto por `test_infra_entrypoint_repassa_argumentos_do_comando` e `test_max_connections_explicito_em_compose_e_infra`.
4. **Rascunho da Bancada de outra receita/versão, > 30 min, com preset na URL ou com ids/nomes de upload (Task 4):** nunca pode restaurar se expirado, de outra versão/receita ou com `?preset=`/`?run=` na URL, nem persistir nomes/ids de arquivos enviados. Coberto por `draft.test.ts` e `WorkbenchPage.test.tsx`.
5. **`gs_app` perder `DELETE` nas 17 tabelas operacionais sem quebrar API/Worker (Task 2):** se algum caminho de API/Worker ainda fizer `DELETE` fora das 5 tabelas permitidas (`login_state`, `transfer_slot`, `preset`, `stored_object`, `file_removal`), o ciclo completo E2E sob `gs_app` falha imediatamente. Coberto por `test_ciclo_real_sob_gs_app_e_gs_maintenance` e `test_matriz_de_delete_por_papel`.

---

## Matriz de Propriedade de Arquivos e Execução Paralela

| Task | Onda | Arquivos exclusivos | Dependências | Gate pesado? |
|---|---|---|---|---|
| **Task 1** | Onda 1 (Lote A) | `files/artifacts.py`, `files/uploads.py`, `files/limits.py`, `files/objects.py`, `files/retention.py`, `runs/output_deletion.py`, `identity/purge.py`, `identity/__init__.py`, `entrypoints/maintenance.py`, `docs/runbooks/abuso.md`, `tests/{runs,files,identity}/*` | Nenhuma | Sim (Testcontainers) |
| **Task 2** | Onda 1 (Lote A) | `deploy/db-roles.sql`, `compose.yaml`, `deploy/coolify/infra.json`, `tests/test_db_roles.py`, `tests/test_db_pool_budget.py` | Nenhuma | Sim (Testcontainers) |
| **Task 3** | Onda 1 (Lote A) | `docs/runbooks/restauracao.md`, `docs/runbooks/rollback.md`, `docs/adr/022-backup-externo.md`, `README.md`, `tests/test_runbooks_comandos.py` | Nenhuma | Não (puro Python) |
| **Task 4** | Onda 1 (Lote A) | `web/src/workbench/draft.ts`, `web/src/workbench/draft.test.ts`, `parameterSource.ts`, `WorkbenchPage.tsx`, `Workbench.tsx`, `web/src/text.ts`, `web/src/workbench/*.test.tsx`, `web/e2e/specs/workbench-draft.spec.ts`, `web/e2e/support/phases.ts` | Nenhuma | Sim (Playwright E2E) |
| **Task 5** | Onda 1 (após 1ª vaga) | `tools/spectral/*`, `scripts/openapi-owasp.sh`, `.github/workflows/ci.yml`, `tests/test_ci_openapi_owasp.py` | Nenhuma | Não |
| **Task 6** | Onda 2 | `src/goblinshift/identity/terms.py`, `docs/legal/aviso-de-privacidade.md`, `docs/legal/termos-de-uso.md`, `docs/legal/notas-internas.md`, `tests/test_legal_texts.py` | Tasks 1 e 4 | Não |
| **Task 7** | PR B (pós-A) | `deploy/coolify/app.json`, `docs/adr/055-papeis-do-banco-com-menor-privilegio.md`, `tests/test_db_roles.py`, `tests/test_deploy_compose.py` | PR A + confirmação VPS | Sim |

> **Protocolo paralelo:** lançar Tasks 1, 2, 3 e 4 juntas no Lote 1A; assim que a Task 3 (mais leve) terminar, lançar Task 5. Tasks 1, 2 e 4 coordenam com o orquestrador antes de rodar Testcontainers/Playwright para garantir apenas 1 execução pesada por vez.

---

### Task 1: Privacidade em código (`output_deletion`, `UPLOAD_MAX_LIFETIME`, purga de pendentes — `#442`)

**Files:**
- Modify: `src/goblinshift/files/artifacts.py` (abaixo de `request_artifacts_deletion`, linhas 298–324)
- Modify: `src/goblinshift/runs/output_deletion.py:1-41` (`delete_run_outputs`)
- Modify: `src/goblinshift/files/uploads.py:287-304` (`request_deletion`)
- Modify: `src/goblinshift/files/limits.py:44-56` (`UPLOAD_MAX_LIFETIME`)
- Modify: `src/goblinshift/files/objects.py:68-94` (`release_many`)
- Modify: `src/goblinshift/files/retention.py:62-63,311-333` (`NAME_AFTER`, `anonymize_deleted_uploads`)
- Modify: `src/goblinshift/identity/purge.py:23-160` (`PENDING_RETENTION`, `request_deletion_of_stale_pending`)
- Modify: `src/goblinshift/identity/__init__.py` (reexportar `PENDING_RETENTION` e `request_deletion_of_stale_pending`)
- Modify: `src/goblinshift/entrypoints/maintenance.py:400-446` (`AccountJobs._cycle_steps`)
- Modify: `docs/runbooks/abuso.md:265-267` ("Revisão anual dos bloqueios")
- Test: `tests/runs/test_output_deletion.py` (criar se ausente) ou `tests/api/test_runs_artifacts.py`, `tests/files/test_uploads.py`, `tests/files/test_retention.py`, `tests/identity/test_purge.py`, `tests/runs/test_maintenance_identity.py`

**Interfaces:**
- Consumes: `artifact`, `stored_object`, `object_use`, `upload` (`src/goblinshift/files/tables.py`), `run`, `run_input`, `run_output` (`src/goblinshift/runs/tables.py`), `app_user` (`src/goblinshift/identity/tables.py`), `AuditEventType.ACCOUNT_DELETION_REQUESTED`, `AuditOutcome.SUCCESS`, `AuditActor.SYSTEM`, `record_audit_event` (`src/goblinshift/identity/__init__.py`), `request_account_deletion` (`src/goblinshift/identity/accounts.py`).
- Produces:
  - `forget_artifact_names(session: Session, owner_id: uuid.UUID, artifact_ids: Collection[uuid.UUID]) -> None` em `src/goblinshift/files/artifacts.py`: `UPDATE artifact SET file_name = NULL` para o dono (respeitando `CHECK (file_name IS NOT NULL OR deleted_at IS NOT NULL)`, portanto chamada após `request_artifacts_deletion`).
  - `delete_run_outputs(session: Session, owner_id: UUID, run_id: UUID) -> None` em `src/goblinshift/runs/output_deletion.py`: após `request_artifacts_deletion`, anula `run.parameters` (`null()`), `run_input.details` (`null()`) e `run_input.error_code = None`, `run_output.logical_name = None`, e chama `forget_artifact_names(session, owner_id, artifact_ids)`. Preserva `run_input.status`.
  - `request_deletion(session: Session, owner_id: uuid.UUID, upload_id: uuid.UUID) -> None` em `src/goblinshift/files/uploads.py`: no `UPDATE upload`, grava `deleted_at = func.now()` e define `original_name = case((~exists(open_use), None), else_=upload.c.original_name)` onde `open_use` verifica `object_use.object_id == upload.c.object_id` e `ended_at IS NULL`.
  - `UPLOAD_MAX_LIFETIME: Final = timedelta(days=30)` em `src/goblinshift/files/limits.py`; `retention.NAME_AFTER = UPLOAD_MAX_LIFETIME`; `objects.release_many` grava `expires_at = func.least(func.greatest(upload.c.expires_at, func.now() + USED_INPUT_TTL), upload.c.created_at + UPLOAD_MAX_LIFETIME)`; `anonymize_deleted_uploads` filtra `deleted_at IS NOT NULL`, `original_name IS NOT NULL`, `~_open_use_of(upload.c.object_id)` e `or_(upload.c.created_at <= now - NAME_AFTER, upload.c.deleted_at < upload.c.expires_at)`.
  - `PENDING_RETENTION: Final = timedelta(days=90)` e `request_deletion_of_stale_pending(session: Session, now: datetime, limit: int) -> int` em `src/goblinshift/identity/purge.py`: seleciona `app_user.c.id` com `awaiting_approval.is_(True)`, `status == "blocked"`, `deletion_requested_at.is_(None)`, `created_at <= now - PENDING_RETENTION`, `ORDER BY created_at, id`, `LIMIT :limit`, `with_for_update(skip_locked=True)`; para cada id, chama `request_account_deletion(session, owner_id, now)` e `record_audit_event(session, event=AuditEventType.ACCOUNT_DELETION_REQUESTED, user_id=owner_id, ip=None, outcome=AuditOutcome.SUCCESS, now=now, actor=AuditActor.SYSTEM)`.
  - Contagem `pending_accounts_expired` registrada em `AccountJobs._cycle_steps` (`src/goblinshift/entrypoints/maintenance.py`).

- [ ] **Step 1: Escrever os testes que falham**
  - Em `tests/runs/test_output_deletion.py`:
    - `test_excluir_saidas_anula_nomes_parametros_e_detalhes`: Run terminal com `parameters`, `run_input` rejeitado (`error_code`, `details`) e `run_output`/`artifact` → após `delete_run_outputs`, `run.parameters is None`, `run_input.status == "rejected"`, `run_input.error_code is None`, `run_input.details is None`, `run_output.logical_name is None`, `artifact.file_name is None`.
  - Em `tests/files/test_uploads.py`:
    - `test_excluir_upload_sem_uso_anula_o_nome_na_mesma_transacao`: sem `object_use` aberto, `request_deletion` deixa `upload.original_name is None` na mesma `Session`.
    - `test_excluir_upload_em_uso_mantem_o_nome_ate_o_fim_do_uso`: com `hold(RUN)` aberto, `request_deletion` mantém `original_name`; após `release(RUN)`, `anonymize_deleted_uploads(session, now, 10) == 1` e `original_name is None`.
  - Em `tests/files/test_retention.py`:
    - `test_upload_vencido_pela_manutencao_guarda_o_nome_ate_30_dias`: upload expirado (`deleted_at >= expires_at`), `anonymize_deleted_uploads` aos 29 dias retorna `0` e preserva `original_name`; aos 30 dias retorna `1` e anula.
    - `test_upload_reutilizado_vence_aos_30_dias_da_criacao`: upload criado há 29 dias e liberado por `release(RUN)` tem `expires_at <= created_at + UPLOAD_MAX_LIFETIME` (30 dias), sem passar de 30 dias.
  - Em `tests/identity/test_purge.py` e `tests/runs/test_maintenance_identity.py`:
    - `test_pendente_recebe_pedido_de_exclusao_aos_90_dias` (`@pytest.mark.parametrize(("dias", "esperado"), [(89, 0), (90, 1)])`).
    - `test_conta_aprovada_ou_bloqueada_por_abuso_nunca_entra` (`awaiting_approval=False` + `blocked` ou `active` com 200 dias → `0`).
    - `test_pedido_automatico_grava_auditoria_sem_ip` (evento `ACCOUNT_DELETION_REQUESTED`, `actor == "system"`, `ip is None`).
    - `test_ciclo_de_contas_conta_pending_accounts_expired` em `tests/runs/test_maintenance_identity.py`.

- [ ] **Step 2: Rodar os testes novos e confirmar falha**
  - Run (coordenado com orquestrador): `.venv/bin/python -m pytest -q -p no:cacheprovider tests/runs/test_output_deletion.py tests/files/test_uploads.py tests/files/test_retention.py tests/identity/test_purge.py tests/runs/test_maintenance_identity.py -k "excluir_saidas or anula_o_nome or guarda_o_nome_ate_30_dias or reutilizado_vence or pendente_recebe or aprovada_ou_bloqueada or auditoria_sem_ip or pending_accounts_expired"`
  - Expected: FAIL nos testes novos.

- [ ] **Step 3: Implementar as mudanças em código e `docs/runbooks/abuso.md`**
  - Implementar `forget_artifact_names`, `delete_run_outputs`, `request_deletion`, `UPLOAD_MAX_LIFETIME`, `release_many`, `anonymize_deleted_uploads`, `PENDING_RETENTION`, `request_deletion_of_stale_pending`, passo em `AccountJobs._cycle_steps` e atualizar `docs/runbooks/abuso.md` ("Revisão anual dos bloqueios" registrando purga automática aos 90 dias para pendentes).

- [ ] **Step 4: Rodar suites completas afetadas e portões**
  - Run: `.venv/bin/python -m pytest -q -p no:cacheprovider tests/runs/test_output_deletion.py tests/api/test_runs_artifacts.py tests/files/test_uploads.py tests/files/test_retention.py tests/identity/test_purge.py tests/runs/test_maintenance_identity.py tests/runs/test_history_retention.py tests/files/test_history_retention.py tests/openobserve/test_catalog.py`
  - Run: `uv run ruff check src/goblinshift/files src/goblinshift/runs/output_deletion.py src/goblinshift/identity src/goblinshift/entrypoints/maintenance.py tests/runs/test_output_deletion.py tests/files/test_uploads.py tests/files/test_retention.py tests/identity/test_purge.py tests/runs/test_maintenance_identity.py` e `uv run ruff format --check ...`, `uv run lint-imports`, `uv run --no-sync mypy --no-incremental`.
  - Expected: PASS com 0 skips.

- [ ] **Step 5: Sabotagem rápida (não commitar)**
  - Confirmar em mente/teste que trocar `<=` por `<` em `request_deletion_of_stale_pending` quebra `dias=90` e tirar `or_` em `anonymize_deleted_uploads` quebra `test_excluir_upload_em_uso_mantem_o_nome_ate_o_fim_do_uso` (reverter imediatamente).

- [ ] **Step 6: Reportar arquivos exatos e saídas ao orquestrador para commit** (`fix(privacidade): exclusão imediata de nomes, teto de upload 30d e purga de pendentes`).

---

### Task 2: Banco — revogar `PUBLIC`, `DELETE` mínimo por papel e fixar `max_connections` (`#442` / preparo `#366`)

**Files:**
- Modify: `deploy/db-roles.sql:58-87`
- Modify: `compose.yaml:62-90` (`services.postgres`)
- Modify: `deploy/coolify/infra.json:65-83` (`services.postgres`)
- Modify: `tests/test_db_roles.py`
- Modify: `tests/test_db_pool_budget.py:70-96`

**Interfaces:**
- Consumes: todas as tabelas em `src/goblinshift/*/tables.py` (22 tabelas + `alembic_version`), `PEAK_CONNECTIONS` em `tests/test_db_pool_budget.py` (pico = `42`, `SUPERUSER_RESERVED = 3`).
- Produces:
  - Em `deploy/db-roles.sql`:
    1. `EXECUTE format('REVOKE CONNECT, TEMPORARY ON DATABASE %I FROM PUBLIC', current_database());`
    2. Após `GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO gs_runtime;`, restringir `DELETE` do runtime (`gs_runtime`, `gs_app`) apenas às 5 tabelas onde API/Worker realmente apagam (`login_state`, `transfer_slot`, `preset`, `stored_object`, `file_removal`), revogando `DELETE` das outras 17 (`app_user`, `api_key`, `web_session`, `audit_event`, `channel_request_window`, `request_window`, `capacity_pool`, `resource_reservation`, `upload`, `artifact`, `object_use`, `run`, `run_input`, `attempt`, `run_output`, `idempotency_record`, `account_quota`) e mantendo `alembic_version` somente `SELECT` e `audit_event` sem `UPDATE` para nenhum papel.
    3. Conceder `GRANT DELETE ON ALL TABLES IN SCHEMA public TO gs_maintenance;` seguido de `REVOKE DELETE ON alembic_version FROM gs_maintenance;` (manutenção limpa retenção/expurgos e `audit_event`).
    4. Manter `ALTER DEFAULT PRIVILEGES` com `SELECT, INSERT, UPDATE, DELETE` em tabelas para `gs_runtime` ou ajustar de modo que novas tabelas herdando `PUBLIC` continuem sem `PUBLIC` e testes validem a política.
  - Em `compose.yaml`: `command: ["postgres", "-c", "max_connections=100"]` em `services.postgres`.
  - Em `deploy/coolify/infra.json`:
    - `entrypoint`: `["/bin/sh", "-ec", "test -f /var/lib/postgresql/.coolify-pg-mount && exec docker-entrypoint.sh postgres \"$@\"", "--"]`
    - `command`: `["-c", "max_connections=100"]`
  - Em `tests/test_db_roles.py`: testes afirmando:
    - `PUBLIC` não possui privilégio `CONNECT` nem `CREATE TEMP` (`has_database_privilege('public', current_database(), 'CONNECT' / 'TEMP') == False`).
    - `APP_DELETE_TABLES == frozenset({"login_state", "transfer_slot", "preset", "stored_object", "file_removal"})` (e `DELETE` recusado para `gs_app` nas demais 17 tabelas).
    - `gs_maintenance` possui `DELETE` em todas as tabelas da aplicação exceto `alembic_version`, e não tem `UPDATE` em `audit_event`.
  - Em `tests/test_db_pool_budget.py`: `test_max_connections_explicito_em_compose_e_infra` (ambos `compose.yaml` e `infra.json` declaram explicitamente `-c max_connections=100`) e `test_infra_entrypoint_repassa_argumentos_do_comando` (`"$@"` presente no `entrypoint` do Postgres em `infra.json`).

- [ ] **Step 1: Escrever os testes que falham**
  - Adicionar os testes acima em `tests/test_db_roles.py` e `tests/test_db_pool_budget.py`.

- [ ] **Step 2: Rodar os testes para confirmar falha**
  - Run (coordenado com orquestrador): `.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_db_roles.py tests/test_db_pool_budget.py`
  - Expected: FAIL (`PUBLIC` ainda tem `CONNECT/TEMP`; `gs_app` ainda tem `DELETE` nas 17 tabelas; `max_connections` explícito ausente em `compose.yaml` e `infra.json`).

- [ ] **Step 3: Implementar as mudanças**
  - Atualizar `deploy/db-roles.sql`, `compose.yaml` e `deploy/coolify/infra.json`.

- [ ] **Step 4: Rodar suites afetadas e portões**
  - Run: `.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_db_roles.py tests/test_db_pool_budget.py tests/test_deploy_compose.py tests/test_compose_secrets.py`
  - Run: `uv run ruff check tests/test_db_roles.py tests/test_db_pool_budget.py` e `uv run ruff format --check ...`, `uv run --no-sync mypy --no-incremental`.
  - Expected: PASS com 0 skips.

- [ ] **Step 5: Sabotagem rápida (não commitar)**
  - Remover `"$@"` de `infra.json` e confirmar falha em `test_infra_entrypoint_repassa_argumentos_do_comando` (reverter imediatamente).

- [ ] **Step 6: Reportar arquivos exatos e saídas ao orquestrador para commit** (`fix(db): revoga PUBLIC, restringe DELETE de gs_app e fixa max_connections`).

---

### Task 3: Runbook de restauração em produção e teste de comandos `gs-admin` (`#442`)

**Files:**
- Create: `docs/runbooks/restauracao.md`
- Create: `tests/test_runbooks_comandos.py`
- Modify: `docs/runbooks/rollback.md:27-35` (substituir frase de "ainda não está escrito" por link para `restauracao.md`)
- Modify: `docs/adr/022-backup-externo.md:44-51` (referenciar `docs/runbooks/restauracao.md`)
- Modify: `README.md:505-515` (referenciar `docs/runbooks/restauracao.md`)

**Interfaces:**
- Consumes: `admin_cli._argument_parser()` (`src/goblinshift/entrypoints/admin_cli.py:260-369`), `find-user --user-hash -`, `request-deletion --user <id> --yes`, `orphan-files --delete-orphans --yes`; `GS_MISSING_SWEEP_MAX_ABSENT_RATIO=1` (`deploy/openobserve/README.md`).
- Produces:
  - `docs/runbooks/restauracao.md` estruturado em 10 etapas: (1) decidir restaurar e registrar instante exato do dump; (2) parar a aplicação no Coolify mantendo a stack de banco/observabilidade ativa; (3) baixar o dump do B2 e decifrar com identidade `age` em diretório `0700` temporário limpo ao final; (4) `pg_restore --clean --if-exists --no-owner` em `goblinshift-postgres-1`, conferir `alembic_version` e `COUNT(*) FROM app_user`; (5) definir `GS_MISSING_SWEEP_MAX_ABSENT_RATIO=1` no app e publicar; (6) refazer exclusões posteriores ao dump pela telemetria do OpenObserve (`http.route = '/api/v1/me'`, `DELETE`, `202` após o instante do dump → `printf '%s' "$hash" | gs-admin find-user --user-hash -` e `gs-admin request-deletion --user <id> --yes`); (7) rodar `gs-admin orphan-files` em dois ciclos consecutivos, conferir interseção de chaves `sem-linha` e rodar `gs-admin orphan-files --delete-orphans --yes`; (8) publicar aviso global com a data do dump (`web/src/notice/notice.json`, `kind: "incident"`); (9) remover `GS_MISSING_SWEEP_MAX_ABSENT_RATIO=1` e publicar novamente; (10) registrar o incidente no histórico.
  - `tests/test_runbooks_comandos.py`:
    - `test_todo_comando_do_gs_admin_citado_existe`: varre `docs/runbooks/*.md` e `README.md`, extrai toda invocação `gs-admin <subcomando> [flags...]`, valida contra `admin_cli._argument_parser()` que o subcomando e todas as flags `--*` citadas existem realmente.
    - `test_runbook_de_restauracao_existe_e_esta_linkado`: verifica que `docs/runbooks/restauracao.md` existe e é citado por `rollback.md`, `022-backup-externo.md` e `README.md`.

- [ ] **Step 1: Escrever `tests/test_runbooks_comandos.py` falhando**
  - Incluir os 2 testes acima.

- [ ] **Step 2: Rodar o teste para confirmar falha**
  - Run: `.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_runbooks_comandos.py`
  - Expected: FAIL (`docs/runbooks/restauracao.md` não existe / não está linkado).

- [ ] **Step 3: Criar `docs/runbooks/restauracao.md` e atualizar links**
  - Escrever o runbook seguindo os comandos reais da VPS via `docker exec` (nunca via checkout em `/srv/goblinshift/app`) e atualizar `rollback.md`, `022-backup-externo.md` e `README.md`.

- [ ] **Step 4: Rodar testes de runbooks e portões**
  - Run: `.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_runbooks_comandos.py tests/test_runbook_abuse_sql.py deploy/coolify/release/test_host_isolation.py`
  - Run: `uv run ruff check tests/test_runbooks_comandos.py`, `uv run ruff format --check tests/test_runbooks_comandos.py`, `uv run --no-sync mypy --no-incremental`.
  - Expected: PASS com 0 skips.

- [ ] **Step 5: Sabotagem rápida (não commitar)**
  - Inserir temporariamente `--delete-orfaos` em `restauracao.md`, confirmar FAIL em `test_todo_comando_do_gs_admin_citado_existe`, e reverter.

- [ ] **Step 6: Reportar arquivos exatos e saídas ao orquestrador para commit** (`docs(runbook): restauração do PostgreSQL em produção e validação dos comandos gs-admin`).

---

### Task 4: Front — Bancada espera conexão (`F5`) e rascunho pós-401 (`F2`) (`#442`)

**Files:**
- Create: `web/src/workbench/draft.ts`
- Create: `web/src/workbench/draft.test.ts`
- Modify: `web/src/workbench/parameterSource.ts:12-74` (`SourceRef.kind` passa a incluir `"draft"`)
- Modify: `web/src/workbench/WorkbenchPage.tsx:94-294`
- Modify: `web/src/workbench/Workbench.tsx:182-205,472-488`
- Modify: `web/src/text.ts:272-341` (adicionar chaves ao fim de `workbench`)
- Modify: `web/src/workbench/Workbench.test.tsx`, `web/src/workbench/reuse.test.tsx` (ou `WorkbenchPage.test.tsx`)
- Create: `web/e2e/specs/workbench-draft.spec.ts`
- Modify: `web/e2e/support/phases.ts` (incluir `workbench-draft.spec.ts` se exigido por `e2e:check-phases`)

**Interfaces:**
- Consumes: `StoredParameters` (`web/src/workbench/parameterSource.ts:32-34`), `readDismissedNoticeId` padrão `try/catch` (`web/src/notice/notice.ts:96-111`), `asGuidanceCode` (`web/src/components/feedback/FailureNotice.tsx:50-52`), `mutation.isPaused` e `mutation.error` (`web/src/workbench/Workbench.tsx:182-205,487`), `expectNoWcagViolations` (`web/e2e/support/test.ts`).
- Produces:
  - Em `web/src/workbench/draft.ts`:
    - `export const DRAFT_TTL_MS = 30 * 60_000;`
    - `export interface WorkbenchDraft { readonly recipeId: string; readonly recipeVersion: string; readonly stored: StoredParameters; readonly savedAtMs: number }`
    - `type DraftStorage = Pick<Storage, "getItem" | "setItem" | "removeItem">`
    - `export function saveDraft(storage: () => DraftStorage, draft: WorkbenchDraft): void` (chave `gs-rascunho:${draft.recipeId}`, valida/serializa apenas parâmetros sem nomes/ids de upload, erros de storage ignorados com segurança)
    - `export function takeDraft(storage: () => DraftStorage, recipeId: string, recipeVersion: string, nowMs: number): WorkbenchDraft | null` (lê, **remove sempre** a chave `gs-rascunho:${recipeId}`, valida com schema Zod, retorna `null` se expirado `> DRAFT_TTL_MS`, se `recipeVersion`/`recipeId` divergir, se JSON inválido ou storage bloqueado).
  - Em `web/src/text.ts` (fim de `workbench`):
    - `waitingConnection: "Esperando a conexão. A execução começa quando a internet voltar."`
    - `draftRestored: "Seus ajustes voltaram. Os arquivos precisam ser enviados de novo."`
  - Em `web/src/workbench/Workbench.tsx`:
    - Linha `:487` (`LiveRegion`): `mutation.isPending ? (mutation.isPaused ? TEXT.workbench.waitingConnection : TEXT.workbench.creatingRun) : presetNotice`. O `aria-disabled={mutation.isPending}` permanece.
    - Quando `mutation.error !== null` (no erro de `createRun`), se `asGuidanceCode(mutation.error.code)` for `"AUTHENTICATION_REQUIRED"` ou `"REAUTH_REQUIRED"`, chama `saveDraft(() => window.sessionStorage, { recipeId, recipeVersion, stored: currentStoredParameters, savedAtMs: Date.now() })` (apenas os parâmetros, sem ids/nomes de arquivo).
  - Em `web/src/workbench/parameterSource.ts` e `WorkbenchPage.tsx`:
    - `SourceRef`: `{ kind: "preset" | "run" | "draft"; id: string }`.
    - Se houver `?preset=` ou `?run=` na URL, ele vence; caso contrário, `WorkbenchPage` lê `takeDraft(() => window.sessionStorage, recipe.id, recipe.version, Date.now())` uma vez (e apaga sempre qualquer rascunho antigo ao entrar com URL de origem). Quando restaurado, pré-preenche o formulário e exibe `TEXT.workbench.draftRestored` no aviso de origem.

- [ ] **Step 1: Escrever testes que falham**
  - `web/src/workbench/draft.test.ts`: salvo e lido uma vez (`takeDraft` 2ª vez é `null`); outra `recipeVersion` dá `null` e apaga; `> DRAFT_TTL_MS` dá `null`; JSON inválido dá `null`; storage lançando exceção não quebra `saveDraft`/`takeDraft`; JSON salvo não contém `localId` nem nome de arquivo de upload.
  - `web/src/workbench/Workbench.test.tsx`: `"offline, Processar diz que espera a conexão e não pede nada"` (`onlineManager.setOnline(false)`, checa `TEXT.workbench.waitingConnection` e ausência de `POST /runs`) + `"ao voltar, o mesmo pedido sai com a mesma Idempotency-Key"`.
  - `web/src/workbench/reuse.test.tsx` (ou `WorkbenchPage.test.tsx`): `"401 ao processar guarda o rascunho e a volta o restaura com o aviso"`, `"rascunho de outra receita não entra"`, `"preset na URL vence o rascunho e apaga o salvo"`.
  - `web/e2e/specs/workbench-draft.spec.ts`: fluxo E2E com `@fake-api` + `expectNoWcagViolations`.

- [ ] **Step 2: Rodar Vitest dos alvos novos para confirmar falha**
  - Run: `cd web && npx vitest run src/workbench/draft.test.ts src/workbench/Workbench.test.tsx src/workbench/reuse.test.tsx --maxWorkers=2`
  - Expected: FAIL.

- [ ] **Step 3: Implementar `draft.ts`, `parameterSource.ts`, `WorkbenchPage.tsx`, `Workbench.tsx`, `text.ts` e `phases.ts`**
  - Seguir todas as restrições globais do front (sem cores cruas, tokens semânticos, zero `console.*` inesperado).

- [ ] **Step 4: Rodar todos os portões do front e Playwright E2E**
  - Run: `cd web && npx vitest run src/workbench --maxWorkers=2`
  - Run: `npm --prefix web run typecheck && npm --prefix web run lint && npm --prefix web run format:check && npm --prefix web run knip && npm --prefix web run type-coverage && npm --prefix web run e2e:check-phases`
  - Run (coordenado com orquestrador — 1 comando pesado por vez): `cd web && npx playwright test -c e2e specs/workbench-draft.spec.ts`
  - Expected: PASS com 0 skips e 0 violações WCAG.

- [ ] **Step 5: Reportar arquivos exatos e saídas ao orquestrador para commit** (`feat(web): Bancada anuncia espera offline e preserva rascunho após 401`).

---

### Task 5: CI — Lint OWASP da spec OpenAPI com Spectral (`#442`)

**Files:**
- Create: `tools/spectral/package.json`
- Create: `tools/spectral/package-lock.json`
- Create: `tools/spectral/.spectral.yaml`
- Create: `scripts/openapi-owasp.sh`
- Create: `tests/test_ci_openapi_owasp.py`
- Modify: `.github/workflows/ci.yml:177-218` (job `contract`)

**Interfaces:**
- Consumes: `web/openapi/openapi.json`, `actions/setup-node@949feb2413d6458794dcd2491c4babbbce0c15c1 # v7.1.0` em `.github/workflows/ci.yml`, `tests/test_ci_job_timeouts.py`, `tests/test_ci_npm_scripts.py`, `tests/test_ci_zizmor.py`, `tests/test_ci_contrato_compativel.py`.
- Produces:
  - `tools/spectral/package.json`: `"private": true`, dependências exatas (sem `^` ou `~`) para `@stoplight/spectral-cli` e `@stoplight/spectral-owasp-ruleset` + `"package-lock.json"` gerado com `npm --prefix tools/spectral install --package-lock-only --ignore-scripts` (ou instalado via `npm ci --ignore-scripts`).
  - `tools/spectral/.spectral.yaml`: `extends: ["spectral:owasp"]` com overrides explícitos **apenas** para regras comprovadamente inaplicáveis à arquitetura documentada (ex.: autenticação por cookie `__Host-gs_session` + header `X-CSRF-Token` vs OAuth2 bearer puro, com comentário justificativo em cada override).
  - `scripts/openapi-owasp.sh`: executa `tools/spectral/node_modules/.bin/spectral lint --ruleset tools/spectral/.spectral.yaml --fail-severity=error "$spec"`.
  - `.github/workflows/ci.yml` (`contract`): adiciona `Setup Node` (`node-version-file: web/.nvmrc`), `Instalar Spectral` (`run: npm --prefix tools/spectral ci --ignore-scripts`), e `Lint OWASP da spec (Spectral)` (`timeout-minutes: 2`, `run: ./scripts/openapi-owasp.sh web/openapi/openapi.json`), mantendo intacto o step `oasdiff` verificado por `test_ci_contrato_compativel.py`.
  - `tests/test_ci_openapi_owasp.py`: valida presença de `tools/spectral/package-lock.json`, versões exatas (sem faixa `^`/`~`), `extends: ["spectral:owasp"]`, step no job `contract` com `--ignore-scripts` e sem `continue-on-error`.

- [ ] **Step 1: Inventariar erros/avisos reais do `@stoplight/spectral-owasp-ruleset` contra `web/openapi/openapi.json`**
  - Instalar em `tools/spectral/` com versões exatas pinadas e rodar o ruleset puro contra `web/openapi/openapi.json` para listar cada regra acionada e separar: (a) o que deve ficar em `error`, (b) se alguma regra colide com decisões explícitas do GoblinShift (cookie/CSRF, 202/204, etc.), documentando justificativa linha a linha no `.spectral.yaml` sem mascarar problemas reais.

- [ ] **Step 2: Escrever `tests/test_ci_openapi_owasp.py` falhando antes de ligar no `ci.yml`**
  - Verificar contrato do workflow, lockfile, versões exatas e execução real do script.

- [ ] **Step 3: Rodar `tests/test_ci_openapi_owasp.py` para confirmar falha**
  - Run: `.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_ci_openapi_owasp.py`
  - Expected: FAIL antes de atualizar `ci.yml` / `.spectral.yaml`.

- [ ] **Step 4: Implementar `tools/spectral/.spectral.yaml`, `scripts/openapi-owasp.sh` e atualizar `.github/workflows/ci.yml`**
  - Garantir `chmod +x scripts/openapi-owasp.sh`.

- [ ] **Step 5: Rodar script real e todos os testes de CI**
  - Run: `./scripts/openapi-owasp.sh web/openapi/openapi.json`
  - Run: `.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_ci_openapi_owasp.py tests/test_ci_job_timeouts.py tests/test_ci_npm_scripts.py tests/test_ci_contrato_compativel.py tests/test_ci_zizmor.py`
  - Run: `uv run ruff check tests/test_ci_openapi_owasp.py` e `uv run ruff format --check tests/test_ci_openapi_owasp.py`
  - Expected: PASS com 0 skips e exit code `0` do Spectral (`--fail-severity=error`).

- [ ] **Step 6: Reportar arquivos exatos e saídas ao orquestrador para commit** (`ci(contract): adiciona lint OWASP da spec OpenAPI com Spectral`).

---

### Task 6 (Onda 2 — após Tasks 1 e 4): Termos de Uso e Aviso de Privacidade `v6` (`#442` + `#564`)

**Files:**
- Modify: `src/goblinshift/identity/terms.py:21` (`CURRENT_TERMS_VERSION = "v6"`)
- Modify: `docs/legal/aviso-de-privacidade.md`
- Modify: `docs/legal/termos-de-uso.md`
- Modify: `docs/legal/notas-internas.md`
- Modify: `tests/test_legal_texts.py`

**Interfaces:**
- Consumes: `AuditEventType` (`src/goblinshift/identity/audit.py`), `WEB_SESSION_RETENTION`, `AUDIT_RETENTION`, `PENDING_RETENTION` (`src/goblinshift/identity/purge.py`), `KEY_RETENTION` (`src/goblinshift/identity/accounts.py`), `ANONYMIZE_AFTER`, `DELETE_AFTER` (`src/goblinshift/runs/retention.py`), `RELEASED_RETENTION` (`src/goblinshift/capacity/ledger.py`), `UPLOAD_MAX_LIFETIME` (`src/goblinshift/files/limits.py`), chaves reais em `web/src/theme/theme.ts`, `web/src/notice/notice.ts`, `web/src/runs/alerts.ts`, `web/src/share/inbox.ts`, `web/src/workbench/draft.ts`.
- Produces:
  - Em `src/goblinshift/identity/terms.py`: `CURRENT_TERMS_VERSION = "v6"`.
  - Em `docs/legal/termos-de-uso.md`: cabeçalho `v6` + vigência `2026-12-05` + linha `v6` no histórico; controlador mantido com `"Return to Monkey Corporation (CNPJ em registro), de Curitiba (PR)"`.
  - Em `docs/legal/aviso-de-privacidade.md`: cabeçalho `v6` + vigência `2026-12-05` + linha `v6` no histórico, atualizando:
    - §3.1: incluir limites próprios da conta ajustados pelo administrador;
    - §3.2: cobrir todos os 17 membros de `AuditEventType` (`TERMS_ACCEPTED`, `ACCOUNT_UNBLOCKED`, `ACCOUNT_LIMITS_CHANGED`, `ACCOUNT_CREATED`, `ACCOUNT_LOOKED_UP`, `ACCOUNT_APPROVED`, etc.), `request_id` ("identificador da requisição") e valores antigos/novos;
    - §4: trocar "regras fixas e iguais" por limites padrão públicos com possibilidade de ajuste individual registrado na auditoria;
    - §5: incluir reservas de capacidade (`90 dias`), chaves inativas (`30 dias`), teto absoluto de upload (`30 dias`), separar contas à espera de liberação (`90 dias`, exclusão automática) de contas bloqueadas por abuso (revisão anual);
    - §7/§8: explicitar `GET /me/export` (JSON com sessões, chaves, auditoria, histórico resumido e presets) em Acesso e Portabilidade, recurso contra bloqueio em `contato@goblinshift.dev` vs eliminação em `privacidade@goblinshift.dev`, e refazer exclusões pós-backup pela telemetria (30 dias);
    - §9: listar explicitamente todas as chaves/caches usados no navegador (`gs-theme`, `gs-notice-dismissed`, `gs-run-alerts`, `gs-share` Cache Storage 1h, `gs-rascunho:*` `sessionStorage` 30 min) e notificações locais.
  - Em `docs/legal/notas-internas.md`: alinhar revisão datada para `v6`.
  - Em `tests/test_legal_texts.py`: adicionar `AUDIT_EVENT_PHRASES: dict[AuditEventType, str]` verificando `set(AUDIT_EVENT_PHRASES) == set(AuditEventType)`, `RETENTION_ROWS` validando prazos contra as constantes importadas do Python, e `test_aviso_lista_chaves_de_armazenamento_do_front` lendo as chaves diretamente dos arquivos `.ts` em `web/src/`.

- [ ] **Step 1: Escrever os testes novos em `tests/test_legal_texts.py` falhando**
  - `test_cada_evento_de_auditoria_tem_frase_no_aviso`
  - `test_aviso_cita_os_campos_extras_da_auditoria`
  - `test_prazos_do_aviso_saem_das_constantes`
  - `test_aviso_lista_chaves_de_armazenamento_do_front`

- [ ] **Step 2: Rodar `tests/test_legal_texts.py` para confirmar falha na `v5` atual**
  - Run: `.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_legal_texts.py`
  - Expected: FAIL nos testes novos.

- [ ] **Step 3: Atualizar `terms.py`, `aviso-de-privacidade.md`, `termos-de-uso.md` e `notas-internas.md` para `v6`**

- [ ] **Step 4: Rodar suites legais, identidade e front de legal**
  - Run: `.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_legal_texts.py tests/identity tests/api/test_me.py tests/api/test_me_export.py`
  - Run: `cd web && npx vitest run src/legal --maxWorkers=2`
  - Run: `uv run ruff check tests/test_legal_texts.py src/goblinshift/identity/terms.py`, `uv run ruff format --check ...`, `uv run --no-sync mypy --no-incremental`.
  - Expected: PASS com 0 skips.

- [ ] **Step 5: Sabotagem rápida (não commitar)**
  - Confirmar que alterar `WEB_SESSION_RETENTION` ou adicionar membro fictício a `AuditEventType` quebra `test_legal_texts.py` (reverter imediatamente).

- [ ] **Step 6: Reportar arquivos exatos e saídas ao orquestrador para commit** (`docs(legal): Termos e Aviso v6 alinhados ao código, retenções, auditoria e navegador`).

---

## Gate do PR A (antes do Task 7)

1. Orquestrador consolida commits em `feat/fechamento-issues-pre-abertura`, roda suíte de verificação local afetada + `uv run --no-sync mypy --no-incremental`, `ruff check`, `ruff format --check`, `lint-imports`, portões do front, e dispara revisor independente `Hydrogen High` (`revisor`).
2. Com `APPROVED_PRE_PUSH`, abrir PR A no GitHub (`Refs #442`, `Closes #564`), aguardar 100% dos checks verdes com `0` skips, revisão pré-merge aprovada, merge na `main` e `Coolify release` + jornadas pós-release verdes na VPS.

---

### Task 7 (PR B — Cutover `#366` / ADR 055 — somente após PR A publicado e confirmação explícita do dono na VPS)

**Pré-condição obrigatória:** parar e pedir confirmação explícita do dono antes de tocar em `ssh stillon`, verificando estar fora da janela `00:00–01:00 BRT`.

**Files:**
- Modify: `deploy/coolify/app.json` (`api`, `worker`, `maintenance`, bloco `secrets`)
- Modify: `docs/adr/055-papeis-do-banco-com-menor-privilegio.md:1-5,25-35` (Estado → `aceito`, data de implantação)
- Modify: `tests/test_db_roles.py` e `tests/test_deploy_compose.py` (se alguma asserção fixar `goblinshift` em `api`/`worker`/`maintenance`)

**Interfaces:**
- Consumes: `deploy/db-roles.sql` atualizado pela Task 2 já na `main`, `/srv/goblinshift/secrets/db_password_app` e `/srv/goblinshift/secrets/db_password_maintenance` provisionados na VPS.
- Produces:
  - Em `deploy/coolify/app.json`:
    - `api` e `worker`: `"GS_DB_USER": "gs_app"`, `"GS_DB_PASSWORD_FILE": "/run/secrets/db_password_app"`, secret `{"source": "db_password_app", "target": "/run/secrets/db_password_app"}` (substituindo `db_password`).
    - `maintenance`: `"GS_DB_USER": "gs_maintenance"`, `"GS_DB_PASSWORD_FILE": "/run/secrets/db_password_maintenance"`, secret `{"source": "db_password_maintenance", "target": "/run/secrets/db_password_maintenance"}`.
    - `migrate`: permanece com `goblinshift` e `/run/secrets/db_password`.
    - Bloco `secrets` raiz: adicionar `"db_password_app"` e `"db_password_maintenance"` apontando para `/srv/goblinshift/secrets/...`.

- [ ] **Step 1: Com confirmação do dono na VPS, provisionar segredos e senhas**
  - Gerar `/srv/goblinshift/secrets/db_password_app` e `db_password_maintenance` (`0644`, mesmo dono/padrão dos demais arquivos de segredo em `/srv/goblinshift/secrets/`, sem imprimir valores).
  - Reaplicar `deploy/db-roles.sql` da `main` em `goblinshift-postgres-1` (`ON_ERROR_STOP=1`).
  - Definir senhas de `gs_app` e `gs_maintenance` sem vazar no histórico de shell/logs e conferir `pg_authid` (`rolsuper=f`, `rolcanlogin=t`, `has_pwd=t`) + smoke `SELECT 1` com ambos os logins.

- [ ] **Step 2: Atualizar `deploy/coolify/app.json`, `ADR 055` e testes em `feat/db-roles-runtime-366`**

- [ ] **Step 3: Rodar testes de contrato do Compose e DB roles**
  - Run: `.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_db_roles.py tests/test_deploy_compose.py tests/test_compose_secrets.py tests/test_db_pool_budget.py`
  - Expected: PASS com 0 skips.

- [ ] **Step 4: Gate, merge do PR B, sync `git_commit_sha` + deploy no Coolify (`urt1che4zqbj4i6r9ccngexz`) e validação na VPS**
  - Validar `8/8` containers `healthy`, `/readyz=200`, `https://goblinshift.dev/livez=200`, zero `permission denied` nos logs de `api`, `worker` e `maintenance`, e `current_user` = `gs_app` / `gs_maintenance` via consultas seguras.

- [ ] **Step 5: Marcar checkboxes resolvidas na `#442` e fechar `#564`, `#442` e `#366` (após confirmação se houver pendência manual de infra/UI do Coolify como as 4 env vars legadas), atualizar `CONTINUACAO.md` e `docs/HANDOFF/retomada-goblinshift.md`.**

---

## Self-Review

- **1. Spec coverage:**
  - `#442` Privacidade código (19h/i, 32e, 52a/e) → Task 1.
  - `#442` Banco (`PUBLIC`, grants mínimos, `max_connections`) → Task 2.
  - `#442` Runbook de restauração (`20c`, `32d`) → Task 3.
  - `#442` Front (`F5` offline, `F2` rascunho pós-401) → Task 4.
  - `#442` Comentário Spectral OWASP CI → Task 5.
  - `#564` + `#442` Textos legais `v6` (`19a–f`, `52e`, T17 paridade) → Task 6.
  - `#366` + `#442` Menor privilégio ADR 055 → Task 7 (PR B).
- **2. Step scan:** todas as 7 Tasks listam exatamente os arquivos, assinaturas, valores constantes e nomes de testes, sem instruções vagas ou corpos duplicando a implementação.
- **3. Type consistency:** `forget_artifact_names`, `UPLOAD_MAX_LIFETIME`, `PENDING_RETENTION`, `request_deletion_of_stale_pending`, `pending_accounts_expired`, `WorkbenchDraft`, `saveDraft`, `takeDraft`, `SourceRef`, `CURRENT_TERMS_VERSION`, `AUDIT_EVENT_PHRASES` e `RETENTION_ROWS` mantêm grafia idêntica em `Interfaces` e nos `Steps`.
- **4. Review Focus:** todos os 5 cenários críticos mapeados explicitamente nos testes das Tasks 1, 2 e 4.
- **5. Proportion:** plano conciso e estruturado, proporcional ao design doc sem transcrição de implementações óbvias.
