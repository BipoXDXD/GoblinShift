# Media Mill v3 (`ADR 078`) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Evoluir aditivamente o `media-mill` para v3 com miniaturas configuráveis + contact sheet (Pillow), áudio v3 opt-in (`channels`, `sample_rate_hz`, `loudnorm` EBU R128) e transcodificação de vídeo curto para WebM VP9 (`libvpx-vp9` estático BSD-3 no executor), incluindo migrations `0051`/`0052`, OpenAPI, Bancada PT-BR/EN e E2E.

**Architecture:** Onda 1 constrói em paralelo a camada C estática (`libvpx` + `loudnorm` em `docker/executor.Dockerfile`) e o núcleo `processing/media_mill` v3 + migrations `0051`/`0052` (escopos disjuntos). Onda 2 integra Onda 1, publica o modelo de catálogo v3/presets/OpenAPI e implementa o formulário v3 em `web/src/recipes/media-mill/` com paridade PT-BR/EN e E2E WCAG 2.2 AA.

**Tech Stack:** FFmpeg 8.1.2 + libvpx (BSD-3), Pillow, Python 3.14, Pydantic v2, Alembic, PostgreSQL 18, React/TypeScript, Zod, Vitest, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-07-observabilidade-webhooks-e-media-mill-v3-design.md` (§4) e `docs/adr/078-media-mill-v3-miniaturas-audio-e-video-vp9.md`

## Global Constraints

- `Hydrogen High` via `/swarm` (`workspace: "share"` para implementação, `workspace: "inherit"` para 3 revisores: `code`, `security`, `design`).
- Zero `--enable-gpl`, zero `--enable-nonfree`, zero `--enable-version3` no FFmpeg; `libvpx` estático com SHA-256 conferido em 2 origens espelho e licença copiada.
- `v1` e `v2` congeladas (`tests/catalog/congeladas/media-mill-v{1,2}.json` intocados).
- Migrations `0051` (`NOT VALID`) e `0052` (`VALIDATE CONSTRAINT`) em expand-and-contract.
- `git add <caminho>` explícito; nunca `git add -A`/`.`, nunca `--no-verify`.
- Mac 16 GB RAM: 1 build Docker / suíte pesada por vez, removendo imagens/containers temporários ao fim.

---

### Task 1 (Onda 1): Executor FFmpeg com `libvpx` Estático & `loudnorm` (`worker-ffmpeg-executor`)
**Files:**
- Modify: `docker/executor.Dockerfile`, `NOTICE`, `tests/test_executor_ffmpeg_configure.py`, `tests/test_executor_image.py`
- Verify: `docker build` local do estágio `ffmpeg` (ou imagem completa), `tests/test_executor_ffmpeg_configure.py`, `tests/test_compose_dev_ffmpeg.py`, benchmark `10 s 720p30` VP9 + `loudnorm` em 1 thread, limpeza de containers/imagens temporárias.

### Task 2 (Onda 1): Núcleo `processing/media_mill` v3 + Migrations `0051`/`0052` (`worker-media-mill-core`)
**Files:**
- Modify: `src/goblinshift/processing/recipe.py`, `src/goblinshift/processing/packaging/zip_writer.py`, `src/goblinshift/processing/registry.py`, `src/goblinshift/processing/media_mill/{__init__,version,rejection,plan,commands,recipe}.py`
- Create: `src/goblinshift/processing/media_mill/params_v3.py`, `migrations/versions/0051_codigo_video_transcode_too_long.py`, `migrations/versions/0052_valida_codigo_video_transcode_too_long.py`, `tests/media_mill/{test_params_v3,test_recipe_v3}.py`
- Modify: `tests/media_mill/test_commands.py`, `tests/test_migration_503_incremental.py`

### Task 3 (Onda 2): Catálogo `media-mill` v3, Snapshots & OpenAPI (`worker-catalog-openapi`)
**Files:**
- Create: `src/goblinshift/catalog/media_mill_v3.py`, `tests/catalog/congeladas/media-mill-v3.json`, `tests/media_mill/test_catalog_model_v3.py`
- Modify: `src/goblinshift/catalog/versions.py`, `tests/catalog/test_catalog.py`, `tests/api/{test_catalog,test_presets,test_runs}.py`, `web/openapi/openapi.json`, `web/src/api/schema.d.ts`

### Task 4 (Onda 2): Frontend v3 PT-BR/EN, Presets & E2E WCAG 2.2 AA (`worker-frontend-v3`)
**Files:**
- Modify: `web/src/recipes/types.ts`, `web/src/recipes/registry.tsx`, `web/src/recipes/media-mill/{schema,settings,MediaMillFields}.*`, `web/src/text.ts`, `web/src/i18n/en.ts`, `web/src/test/catalogBody.ts`, `web/src/api/contract.test.ts`, `web/src/workbench/SystemPresets.test.tsx`, `web/src/runs/RunItems.test.tsx`
- Create: `web/e2e/specs/media-mill-v3.spec.ts`

### Task 5: Integração, Gate Local, 3 Revisões Independentes, PR, CI & Produção VPS
- Integrar Onda 1 + Onda 2, rodar suíte completa backend + contrato (`oasdiff` + Spectral OWASP) + frontend (`vitest` + `build` + Playwright desktop & mobile `390×844`) + build executor local.
- 3 revisões independentes `Hydrogen High` (`code`, `security`, `design`) até `APPROVED`.
- PR contra `main`, 100% checks CI GREEN (`0` skips), merge, acompanhar `Coolify release` e jornadas, validar na VPS (`alembic_version = 0052`, `/api/v1/catalog` com v3 `current`, 8/8 containers `running`), gravar recibos e atualizar handoffs.
