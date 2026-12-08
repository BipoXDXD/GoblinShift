# GoblinShift

[Português (Brasil)](README.md) · **English**

Batch file-processing API and web workbench built around five **v3** recipes (**CSV Janitor v3**, **Image Forge v3**, **Downloads Detox v3**, **PDF Press v3**, and **Media Mill v3**), with private results, deterministic manifests, **signed anti-SSRF HMAC-SHA256 webhooks**, and every run attempt isolated inside a networkless **gVisor** sandbox.

Live at [goblinshift.dev](https://goblinshift.dev): the Workshop, the Workbench, legal/documentation pages, and the [API reference](https://goblinshift.dev/docs) are public; public sign-up is open in production (`GS_SIGNUP_MODE=open`, [ADR 023](docs/adr/023-cadastro-fechado-ate-a-abertura.md)) via Google or GitHub OAuth (with versioned terms acceptance, per-account quotas, and API key issuance).

![Image Forge journey: upload files, choose parameters, run, and download](docs/img/vitrine/jornada.gif)

## The five recipes

Full **v3** parameters and per-recipe limits are detailed in [Recipes](#recipes).

| Recipe | Id | What it does | Screenshot |
|---|---|---|---|
| CSV Janitor (`v3`) | `csv-janitor` | Cleans CSV tables: encodings (`UTF-8`, `Windows-1252`, `Latin-1`), BOM, delimiters, whitespace, empty-column removal, column renaming, sorting (`sort_by`), normalized deduplication, filters, casing, `column_stats`, and formula injection guards. | <a href="docs/img/vitrine/receita-csv-janitor.png"><img src="docs/img/vitrine/receita-csv-janitor.png" alt="Completed CSV Janitor run" width="240"></a> |
| Image Forge (`v3`) | `image-forge` | Resizes and crops images (`contain`, `cover`, `scale`) without upscaling, converts between JPEG, PNG (GPL-free optimization and quantization), WebP, and AVIF, targets max byte budgets (`target_max_bytes`), and generates thumbnails. | <a href="docs/img/vitrine/receita-image-forge.png"><img src="docs/img/vitrine/receita-image-forge.png" alt="Completed Image Forge run" width="240"></a> |
| Downloads Detox (`v3`) | `downloads-detox` | Organizes messy download batches by file signature (including PDF, WebP, and GIF), deduplicates by content hash, normalizes filenames (`name_case` slug, `name_template`), and rejects executables, scripts, HTML, and SVG. | <a href="docs/img/vitrine/receita-downloads-detox.png"><img src="docs/img/vitrine/receita-downloads-detox.png" alt="Completed Downloads Detox run" width="240"></a> |
| PDF Press (`v3`) | `pdf-press` | Merges PDFs, splits by page count or free-form page intervals (`split` / `split_ranges`), or selects page ranges (`select`) with rotation, lossless recompression, and annotation metadata stripping (`strip_metadata`). | <a href="docs/img/vitrine/receita-pdf-press.png"><img src="docs/img/vitrine/receita-pdf-press.png" alt="Completed PDF Press run" width="240"></a> |
| Media Mill (`v3`) | `media-mill` | Extracts audio from videos (WAV, FLAC, MP3, AAC `.m4a`, or Opus) with channel, sample-rate, and EBU R128 `loudnorm` controls, trims ranges (`trim_start_ms`/`trim_end_ms`), builds configurable thumbnails + Pillow contact sheets (`contact_sheet`), and transcodes short videos (`<= 60 s`) to WebM VP9. | <a href="docs/img/vitrine/receita-media-mill.png"><img src="docs/img/vitrine/receita-media-mill.png" alt="Completed Media Mill run" width="240"></a> |

The Workshop, the mobile Workbench, and the Run History:

<a href="docs/img/vitrine/oficina.png"><img src="docs/img/vitrine/oficina.png" alt="Workshop showing recipes and recent runs" width="300"></a>
<a href="docs/img/vitrine/bancada-celular.png"><img src="docs/img/vitrine/bancada-celular.png" alt="Image Forge Workbench on a mobile screen" width="120"></a>
<a href="docs/img/vitrine/historico.png"><img src="docs/img/vitrine/historico.png" alt="Run history with filters" width="240"></a>

## Architecture

```mermaid
flowchart LR
  nav[Browser] --> cf[Cloudflare] --> caddy[Caddy] --> nginx["Nginx serving the SPA"] --> api["FastAPI API"]
  api --> pg[("PostgreSQL: state and queue")]
  worker[worker] --> pg
  worker --> ctl["executor-ctl on host"] --> box["one gVisor container per attempt, networkless"]
  api --> storage[("local storage")]
  worker --> storage
  maint[maintenance] --> pg
  maint --> storage
  api -.-> otel["OpenTelemetry Collector"]
  worker -.-> otel
  maint -.-> otel
  otel --> oo[OpenObserve]
```

Architecture layers and import boundaries are specified in [3.2](docs/GoblinShiftPlan.md#s3-2) and enforced by `lint-imports` in CI.
The worker never talks to Docker directly: it asks the host-side `executor-ctl` daemon to launch one ephemeral gVisor container per attempt ([ADR 004](docs/adr/004-container-gvisor-por-tentativa.md)).
At the edge, Caddy terminates TLS ([ADR 014](docs/adr/014-proxy-de-borda-caddy.md)) and only trusts Cloudflare client IP headers when connections originate from Cloudflare IP ranges ([ADR 041](docs/adr/041-ip-do-cliente-atras-da-cloudflare.md)).

## Security & zero-retention privacy

- **Networkless gVisor sandbox:** every attempt runs in its own ephemeral `runsc` container (`--network=none`) over a fixed-size workspace ([ADR 004](docs/adr/004-container-gvisor-por-tentativa.md), [ADR 005](docs/adr/005-area-do-executor-em-filesystem-fixo.md)).
- **Short retention & privacy by design ([Privacy Notice](docs/legal/aviso-de-privacidade.md)):** uploaded inputs and processed outputs expire automatically within **48 hours** (unused uploads within 24 h, incomplete uploads within 1 h), with **no storage backups** and on-demand early deletion (`DELETE /api/v1/runs/{id}/artifacts`). Telemetry and access logs truncate client IPs (`/24` IPv4, `/48` IPv6) and pseudonymize accounts via HMAC (`user.hash`), never recording file contents, filenames, or parameter values.
- **Anti-SSRF signed webhooks:** outbound webhook delivery enforces HTTPS on port 443, dual DNS resolution (at registration and immediately before delivery) blocking private/loopback/link-local/CGNAT ranges, TCP IP pinning with SNI preservation, no redirects, and AES-256-GCM encryption at rest ([ADR 076](docs/adr/076-webhooks-assinados-e-egress-anti-ssrf.md)).
- **Threat model & authz matrix:** the [threat model](docs/seguranca/modelo-de-ameacas.md) is verified by `tests/security/test_threat_model.py`, and `tests/security/test_authz_matrix.py` fails on any new route missing an explicit authorization entry.
- **Strict CSP:** no inline scripts; identical policy enforced by production Nginx and browser E2E tests.
- **Supply-chain & secret hygiene:** `gitleaks` on pre-commit and CI; CodeQL and `pip-audit` are required merge checks ([ADR 044](docs/adr/044-auditoria-e-codeql-obrigatorios-no-merge.md)).
- To report a security vulnerability, see [SECURITY.md](SECURITY.md).

## Tests and CI

[![CI](https://github.com/BipoXDXD/GoblinShift/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/BipoXDXD/GoblinShift/actions/workflows/ci.yml)

- `pytest` against real PostgreSQL (Testcontainers), strict `mypy`, and `lint-imports` architectural contracts.
- Vitest + Testing Library for frontend components, schemas, and accessibility/theme invariants.
- Playwright on desktop (1280 px) and mobile (400 px), with `axe-core` WCAG 2.2 A/AA checks across both light/dark themes and both PT-BR/EN locales.
- Mutation-style E2E guard (`npm run e2e:sabotage`): injects one deliberate defect per spec and fails if the spec stays green.
- Schemathesis with `--checks=all` against the local API, plus additive-only `/api/v1` OpenAPI checks (`oasdiff` + Spectral).
- Real end-to-end journeys under gVisor in CI for CSV Janitor, Image Forge, Downloads Detox, and PDF Press; PDF Press and Media Mill also run against production after every release (`e2e-producao.yml`).
- Automated PostgreSQL backup restoration tested monthly in GitHub Actions.

## Credits and licenses

- Source code is licensed under Apache-2.0: [LICENSE](LICENSE) and [NOTICE](NOTICE).
- Artwork: `"GoblinShift Art (https://goblinshift.dev), CC BY 4.0"`, with reserved trademarks; see [LICENSE-ART](docs/art/LICENSE-ART.md) for terms and exclusions (Jade and Fagulha are excluded from CC BY 4.0).
- Showcase images in `docs/img/vitrine/` are generated by `cd web && npm run vitrine` using the local production build and in-process fake API. On the same commit, `docs/img/vitrine/vitrine.json` is byte-for-byte reproducible (it records the `commit` SHA); PNG bytes vary across hosts due to font rasterization.

## Documentation

| Document | Contents |
|---|---|
| [Plan](docs/GoblinShiftPlan.md) | Requirements, HTTP contract, stack, architecture, deployment, slices, and ADRs |
| [References](docs/GoblinShiftReferencias.md) | Books and official documentation cited by the plan |
| [Review](docs/GoblinShiftAvaliacao.md) | Plan review and issue-to-section traceability |
| [ADRs](docs/adr/) | Architecture Decision Records (001–078) |

## Stack

**Backend & Sandbox:** Python 3.14 · FastAPI · PostgreSQL 18 (also acting as the job queue) · SQLAlchemy 2 · Alembic · OpenTelemetry + OpenObserve · Docker Compose + Nginx · isolated gVisor (`runsc`) executor.
**Frontend:** React 19 · TypeScript 6 · Vite 8 · TanStack Query · Zod · Vitest · Playwright.

## Local development

Requirements: [uv](https://docs.astral.sh/uv/), Docker with Compose, and full FFmpeg in `PATH` (`brew install ffmpeg` or `apt install ffmpeg`), used by Media Mill tests to synthesize test videos and by `vitrine-gif.ts`.

```bash
uv sync                       # Python environment and dependencies
./scripts/install-hooks.sh    # pre-commit hook blocking leaked secrets (gitleaks)
./scripts/dev-secrets.sh      # local secrets in .secrets/ and .env (gitignored)
docker compose up --build     # postgres, migrate, api, worker, maintenance, nginx, otel-collector, openobserve
curl http://localhost/readyz
```

The web UI is served at `http://localhost/`. Nginx is built from `docker/web.Dockerfile`, compiling the SPA in a Node stage and serving it with strict CSP and the security headers defined in [3.6](docs/GoblinShiftPlan.md#s3-6); `/api/`, `/auth/`, `/livez`, and `/readyz` proxy to the API, static assets and `robots.txt` are served directly (missing files return 404), and all other routes fall back to `index.html`. Static text assets (HTML, CSS, JS, SVG, manifest) are gzip-compressed; API JSON responses are never compressed to prevent BREACH attacks where client-controlled strings sit alongside one-time secrets. `/docs` (Swagger UI served locally without CDNs) and `/openapi.json` also route to the API. Nginx enforces per-client `limit_req` of 10 rpm (burst 10) on `/auth/*`, 20 rps (burst 40) on `/api/`, and 5 rps (burst 10) on `/readyz`, returning `429` `application/problem+json` with `Retry-After`. The API enforces `ConcurrencyLimitMiddleware` at 28 concurrent requests (returning `503` `problem+json` with `Retry-After: 1` from the 29th; `/livez` and `/readyz` are exempt), beneath uvicorn's `--limit-concurrency 72`. `/readyz` caches its result for 1 s.

The local worker uses `goblinshift-worker-dev` ([`docker/worker-dev.Dockerfile`](docker/worker-dev.Dockerfile)): the app image plus the minimal `ffmpeg` and `ffprobe` binaries copied from `docker/executor.Dockerfile` (FFmpeg 8.1.2, static LAME 3.100, Opus 1.6.1, and `libvpx 1.15.2` BSD-3, `libvpx-vp9`, `webm`, and `loudnorm`, zero GPL/`nonfree`/`version3`; [ADR 036](docs/adr/036-media-mill-ffmpeg-minimo-no-executor.md), [ADR 063](docs/adr/063-media-mill-v2-audio-com-perda-e-corte.md), [ADR 078](docs/adr/078-media-mill-v3-miniaturas-audio-e-video-vp9.md)), while the production app image ships without FFmpeg (`tests/test_compose_dev_ffmpeg.py`). OpenObserve is available locally at `http://127.0.0.1:5080` with credentials from `.env`.

## Checks (matching CI)

```bash
uv run ruff check . && uv run ruff format --check .
uv run mypy                   # strict mode
uv run lint-imports           # architectural contracts (docs/GoblinShiftPlan.md, 3.2)
uv run pytest                 # includes real PostgreSQL via Testcontainers
```

After modifying the worker, maintenance, or runner, `./scripts/stress-runs.sh [suites]` runs `N` `tests/runs` suites in parallel (default: 5).

### Web interface (`web/`)

Requirements: Node 26 (version pinned in `web/.nvmrc`). Bilingual UI (`PT | EN`) with live header toggle. Screens: Workshop (recipes, presets, recent runs), Workbench (files and v3 parameters, seamlessly reopening v1/v2 runs and presets in current forms), Run Detail (status, previews, before/after comparison, warnings, downloads), History, and Access (session, terms, API keys, webhooks).

The design system lives in `web/src/styles/` (`tokens.css`: OKLCH Dark Tavern palette with light/dark semantic roles, [ADR 032](docs/adr/032-paleta-taverna-escura.md); self-hosted OFL-1.1 fonts in [`web/LICENCAS-FONTES.md`](web/LICENCAS-FONTES.md)), guarded by WCAG contrast tests (`contrast.test.ts`) and class-scale/no-inline-style tests (`classScale.test.ts`). The app is also installable as a **PWA** (`public/manifest.webmanifest` with `display: "minimal-ui"`, maskable icon, wide/narrow screenshots, 4 `shortcuts`, theme-synced `<meta name="theme-color">`, and a discreet `Install app` control with iOS/iPadOS Safari guidance), preserving the Workshop layout and the thin `/sw.js` with zero page/asset caching ([ADR 064](docs/adr/064-service-worker-so-para-compartilhar-e-avisar.md)). The hero stage renders the six goblins in 3D via Three.js when GPU is available and reduced motion is off, with static fallback art ([ADR 027](docs/adr/027-3d-na-abertura.md), [ADR 030](docs/adr/030-motor-e-asset-do-3d-da-abertura.md), [ADR 038](docs/adr/038-elenco-em-3d-na-abertura.md), [ADR 058](docs/adr/058-lua-volta-e-elenco-hi3d-quality.md)).

```bash
cd web
npm ci
npm run typecheck             # tsc -b
npm run lint                  # ESLint: typescript-eslint strict type-checked, jsx-a11y, react-hooks
npm run format:check          # Prettier
npm test                      # Vitest + Testing Library (jsdom)
npm run knip                  # dead code and unused dependencies
npm run type-coverage         # 100% typed without any
npm run build
npm run budget                # bundle size budgets (JS, CSS, fonts, 3D hero)
```

To sync the OpenAPI contract (`web/openapi/openapi.json`) and generated TypeScript types (`web/src/api/schema.d.ts`) after API schema changes:

```bash
uv run gs-export-openapi              # from repo root
(cd web && npm run generate:api)
```

### Browser E2E (Playwright, `web/e2e/`)

Specs run on Chromium in desktop (1280 px) and mobile (400 px), plus a dedicated mobile WebKit 3D stage suite (`npm run e2e:webkit`, [docs/testing/webkit-palco-3d.md](docs/testing/webkit-palco-3d.md)):

```bash
npx playwright install --only-shell chromium   # once
npm run build && npm run e2e
npm run e2e:sabotage                           # Devil's Advocate mutation check
E2E_BASE_URL=http://localhost GS_E2E_API_KEY=... npm run e2e
E2E_VPS=1 E2E_BASE_URL=https://goblinshift.dev GS_E2E_API_KEY=... npm run e2e
```

CI and VPS read-only runs also execute Firefox r1575 on Ubuntu 24.04 AMD64 via [`scripts/ci_firefox.py`](scripts/ci_firefox.py). Full real-browser + gVisor journeys run in CI (`scripts/e2e-gvisor.sh`).

## Public CLI (`gs`)

The `gs` CLI talks to `/api/v1` over HTTP using `GS_API_KEY` (required for `run`, `status`, `download`, and `reuse`) and `GS_API_URL` (default `https://goblinshift.dev`):

```bash
export GS_API_KEY="gsk_..."
uv run gs recipes
uv run gs run image-forge photo.jpg --param fit=contain --param max_width=1600 --wait --out out/
uv run gs status <run_id>
uv run gs download <run_id> --out out/ --all
uv run gs reuse <artifact_id> --filename next-input.jpg
```

Pass `--json` to `recipes`, `run`, `status`, or `reuse` for machine-readable output.

## CSV Janitor standalone CLI

The table-cleaning recipe ([1.3](docs/GoblinShiftPlan.md#s1-3)) is a pure-stdlib Python library in `goblinshift.processing.csv_janitor`:

```bash
echo '{"input_delimiter": ";", "trim_columns": ["name"], "deduplicate_by": ["email"]}' > params.json
uv run gs-csv-janitor --params params.json --output-dir clean/ contacts.csv sales.csv
```

## Recipes

All five recipes (`csv-janitor`, `image-forge`, `downloads-detox`, `pdf-press`, and `media-mill`) operate on **v3**, evolved strictly additively ([ADR 077](docs/adr/077-receitas-v3-evolucao-aditiva.md), [ADR 078](docs/adr/078-media-mill-v3-miniaturas-audio-e-video-vp9.md)). Earlier versions (`v1` and `v2`) remain accepted as `deprecated` with RFC 8594 `Sunset` headers for at least 90 days (including `media-mill` v2 with `sunset_at = 2027-06-01`, [ADR 063](docs/adr/063-media-mill-v2-audio-com-perda-e-corte.md), [ADR 066](docs/adr/066-versao-2-ao-lado-da-1.md), [ADR 067](docs/adr/067-primeiras-versoes-2-das-receitas.md), [ADR 070](docs/adr/070-pdf-press-v2-intervalos-rotacao-compressao.md), and [ADR 078](docs/adr/078-media-mill-v3-miniaturas-audio-e-video-vp9.md)), and the Workbench automatically reopens `v1`/`v2` runs and presets in the current **v3** forms.

| Recipe | Current version | Capabilities | Recipe limits |
|---|---|---|---|
| `csv-janitor` | **3** (`1`, `2` deprecated) | Cleans CSV tables ([1.3](docs/GoblinShiftPlan.md#s1-3)) with stdlib only. **v2:** `input_encoding` (`utf-8`, `windows-1252`, `latin-1`), `output_bom`, `collapse_whitespace_columns`. **v3** ([ADR 077](docs/adr/077-receitas-v3-evolucao-aditiva.md)): `sort_by` (up to 3 keys, lexical or opt-in `Decimal` numeric sort), `rename_columns`, `drop_empty_columns`, `fill_short_rows` (opt-in, emits `CSV_SHORT_ROWS_FILLED`), `deduplicate_normalized`, and per-column `column_stats` in `report.json`. | 5 tables up to 8 MiB each (20,000 records and 100 columns per table) |
| `image-forge` | **3** (`1`, `2` deprecated) | Resizes/crops images (`fit`: `contain`, `cover`, `scale`; `scale_percent`) without upscaling, applies EXIF orientation, converts Display P3 to sRGB, extracts MPO primary frame, strips metadata, and creates optional `thumbnails/` ([1.2](docs/GoblinShiftPlan.md#s1-2)). **v2:** WebP (`webp_quality`, `webp_lossless`) and system presets (`Web 1600`, `E-mail 1024`, `Redes 1080`). **v3** ([ADR 077](docs/adr/077-receitas-v3-evolucao-aditiva.md)): **AVIF** output (`output_format=avif`, `avif_quality`, preset `AVIF 1600`), GPL-free **PNG** optimization/quantization (`png_optimize`, `png_quantize_colors` via Pillow `MEDIANCUT`/`FASTOCTREE`), and deterministic binary search for `target_max_bytes` (up to 8 iterations on lossy outputs, emitting `IMAGE_TARGET_SIZE_UNMET` if unmet). | 100 images, up to 50 MiB per file, 24 MP and 8192 px per axis (checked before decoding) |
| `downloads-detox` | **3** (`1`, `2` deprecated) | Signature-classifies into `images/`, `tables/`, `text/`, `archives/`, and (since **v2**) `documents/` (PDF, WebP, GIF), deduplicates by SHA-256 and size, and rejects executables, scripts, HTML, and SVG ([1.4](docs/GoblinShiftPlan.md#s1-4)). **v3** ([ADR 077](docs/adr/077-receitas-v3-evolucao-aditiva.md)): slug/case normalization (`name_case`: `preserve` / `slug`), closed-placeholder `name_template` (`{index}`, `{name}`, `{kind}`, exclusive with `name_mode=preserve`), and `DETOX_EMPTY_FILE` warning on empty text files, keeping strict rejection on magic/extension mismatches. | 100 files, up to 50 MiB per file, 480 MiB per batch |
| `pdf-press` | **3** (`1`, `2` deprecated) | Merges (`merge`), splits (`split`), or selects pages/ranges (`select`) via `qpdf`/`pikepdf`, publishing `page-map.json` ([1.5](docs/GoblinShiftPlan.md#s1-5), [ADR 035](docs/adr/035-pdf-press-com-pikepdf.md)). **v2** ([ADR 070](docs/adr/070-pdf-press-v2-intervalos-rotacao-compressao.md)): range items in `select`, `rotation` (0/90/180/270), `compression=lossless`, and `strip_metadata` (default `true`). **v3** ([ADR 077](docs/adr/077-receitas-v3-evolucao-aditiva.md)): free-form `split_ranges` in `split` (mutually exclusive with explicit `pages_per_document`). Rejects passwords, forms, signatures, attachments, and active content. | 20 PDFs, up to 50 MiB per file, 256 MiB per batch, 200 input pages, 400 output pages, and 200 output documents |
| `media-mill` | **3** (`1`, `2` deprecated; `v2` `sunset_at = 2027-06-01`) | Extracts one audio track and thumbnails into `thumbnails/` from signature- and `ffprobe`-verified MP4/MOV (H.264 + AAC/PCM) and WebM (VP8/VP9 + Opus/Vorbis) ([1.5](docs/GoblinShiftPlan.md#s1-5), [ADR 036](docs/adr/036-media-mill-ffmpeg-minimo-no-executor.md)). **v1:** 16-bit WAV or FLAC. **v2** ([ADR 063](docs/adr/063-media-mill-v2-audio-com-perda-e-corte.md)): lossy **MP3** (LAME), **AAC** (`.m4a`), and **Opus** (`audio_bitrate_kbps`) plus millisecond trimming (`trim_start_ms`, `trim_end_ms`). **v3** ([ADR 078](docs/adr/078-media-mill-v3-miniaturas-audio-e-video-vp9.md)): configurable thumbnails (`thumbnail_count` `0/1/3/6/9`, `thumbnail_positions_pct`, `thumbnail_format` JPEG/WebP/PNG, `thumbnail_max_side_px` `320..1280` — `320/640/960/1280`) + Pillow contact sheet (`contact_sheet`, requires `>= 2` thumbnails), explicit audio controls (`audio_channels`: `preserve`/`mono`/`stereo`, `audio_sample_rate_hz`: `44100`/`48000` — Opus requires `48000`, `normalize_loudness` 1-pass EBU R128 `loudnorm`), opt-in short-video (`<= 60 s` post-trim) transcoding to **WebM VP9** (`transcode_video`, `libvpx-vp9` + `libopus`, `video_max_height` `360/480/720`, `video_quality` `compact`/`balanced`/`high`), and 4 system presets (`podcast-mp3-mono`, `storyboard-3x3-webp`, `clip-webm-720p`, `audio-lossless-flac`). | 5 videos up to 256 MiB each (512 MiB per batch), 300 s (WebM VP9 transcoding up to 60 s post-trim), 1920 × 1080, 60 fps, 48 kHz, stereo |

Every run publishes `report.json`, `manifest.json` (inputs, hashes, parameters, executor image digest, duplicates, rejections), and a deterministic `<recipe>.zip` built by the common packager inside the executor ([ADR 019](docs/adr/019-layout-de-out-pacote-e-papeis.md)). Outputs byte-identical to an input reuse the uploaded object ([ADR 020](docs/adr/020-detox-reaproveita-o-objeto-da-entrada.md)). All uploaded inputs and outputs expire within 48 hours (unused uploads in 24 h; incomplete uploads in 1 h), with no storage backup. Exact parameter schemas and limits are published in the OpenAPI spec and `GET /api/v1/catalog`.

## Presets, previews, and result deletion

- **Presets** ([plan 1.6](docs/GoblinShiftPlan.md#s1-6)): up to 100 private saved configurations per account (`POST/GET/PUT/DELETE /api/v1/presets`, optimistic concurrency via `ETag` and `If-Match`, `POST /api/v1/presets/{id}/runs`).
- **Previews** ([ADR 037](docs/adr/037-previews-em-grupo-e-papel-proprios.md)): compact derivatives in `previews/` (`preview` role, excluded from manifests and ZIPs, served via `GET /api/v1/artifacts/{id}/preview` with `attachment`, `nosniff`, CSP `sandbox`, and `no-store`): CSV sample (up to 100 rows / 64 KiB), Image Forge JPEG (`512 × 512`), PDF Press `page-map.json` snippet, and Media Mill JPEG thumbnails (`≤ 640 px`).
- **Early deletion:** `DELETE /api/v1/runs/{id}/artifacts` (scope `files:write`, `202 Accepted`) immediately revokes availability of outputs, reports, manifests, ZIPs, and previews before the 48 h TTL.

## Signed webhooks

Webhook endpoints (`/api/v1/webhooks`, [ADR 076](docs/adr/076-webhooks-assinados-e-egress-anti-ssrf.md)) deliver terminal run notifications (`run.succeeded`, `run.failed`, `run.canceled`), up to 5 active endpoints per account. Management is restricted to web sessions (in `/acesso` and the API); creating an endpoint (`POST /api/v1/webhooks`) and rotating its secret (`POST /api/v1/webhooks/{id}/rotate-secret`) require recent authentication and return `signing_secret` (`whsec_*`) once with `Cache-Control: no-store`. Also supports editing (`PATCH`), soft deletion (`DELETE`), test pings (`POST /test`, `webhook.test`), and the last 20 delivery attempts (`GET /deliveries`).

- **Transactional outbox & `gs-maintenance` dispatcher:** deliveries are enqueued in `webhook_delivery` inside the same database transaction as the terminal run transition and dispatched in short sub-cycles (`GS_WEBHOOK_DISPATCH_INTERVAL_S=2.0`) with up to 5 attempts (`30s`, `120s`, `600s`, `3600s` backoff) and automatic cancellation if the endpoint is paused/deleted or the account requests deletion.
- **Anti-SSRF & IP pinning:** accepts only `https://` on port `443` (≤ 512 chars), without credentials, fragments, IP literals, or internal suffixes (`.localhost`, `.local`, `.internal`, `.arpa`, `.localdomain`). DNS is resolved on registration and again right before each delivery attempt (rejecting private, loopback, link-local/metadata, CGNAT, and IPv4-mapped IPv6 ranges), pinning the TCP socket to the validated IP while preserving `sni_hostname` and `Host`, with `follow_redirects=False`, `3s` connect / `10s` total timeouts, and response discard after `4096` bytes.
- **HMAC-SHA256 signing & encryption at rest:** requests include `X-GoblinShift-Signature: v1=<hex>` (HMAC-SHA256 over `<unix_timestamp>.<raw_json_body>`), `X-GoblinShift-Delivery`, `X-GoblinShift-Event`, and `X-GoblinShift-Timestamp`, carrying only run metadata and counts. Signing secrets are encrypted at rest with AES-256-GCM bound to `(owner_id, endpoint_id)` using the key in `GS_WEBHOOK_SECRET_KEY_FILE`.

## Accounts, API keys, and admin CLI

Web login (Google or GitHub) creates an account on first sign-in when `GS_SIGNUP_MODE=open` (with `403 TERMS_NOT_ACCEPTED` until the user accepts the active terms via `POST /api/v1/me/terms/accept`, [ADR 029](docs/adr/029-aceite-versionado-dos-termos.md)). Sessions can mint scoped API keys (`gsk_<16_hex_public_id>_<256_bit_secret>`, stored as SHA-256, 30-day default / 90-day max TTL) in `POST /api/v1/api-keys`. API errors follow RFC 9457 (`application/problem+json`) with `X-Request-ID`.

```bash
uv run gs-admin create-user --display-name "Ana"
uv run gs-admin issue-key --user <id> --scopes files:read,files:write,runs:read,runs:write --days 30 > key.txt
uv run gs-admin revoke-key --key <public_id>
uv run gs-admin block --user <id> --dry-run                # runbook: docs/runbooks/abuso.md
uv run gs-admin approve --user <id>                        # approves pending user when GS_SIGNUP_MODE=closed
uv run gs-admin request-deletion --user <id> --dry-run
uv run gs-admin find-user --user-hash <hash>               # telemetry user.hash -> account id
uv run gs-admin orphan-files                               # read-only storage vs stored_object check
```

## Production deployment & self-hosting

Production is deployed by the [Coolify release](deploy/coolify/release/README.md) workflow after `main` CI passes. The workflow publishes signed AMD64 digests for the app, Nginx, and executor images to the release receiver (`deploy/coolify/release/receiver.py`), which updates Coolify, verifies container health/digests, and updates the `executor-ctl` image allowlist (`/var/lib/coolify-release/goblinshift/executor-images.json`). Rollbacks use `git revert` on `main` ([docs/runbooks/rollback.md](docs/runbooks/rollback.md)).

Self-hosting and VPS operation notes:

- **Secrets directory (`/srv/goblinshift/secrets/`, mode `700` owner `goblinshift`, files `644`):** mounted at `/run/secrets/<name>` inside `deploy/coolify/app.json` and `deploy/coolify/infra.json` (never passed as env vars): `db_password`, `google_client_secret`, `github_client_secret`, `csrf_secret`, `login_cookie_secret`, `cursor_secret`, `user_hash_secret`, `webhook_secret_key` (`GS_WEBHOOK_SECRET_KEY_FILE`, plus optional `GS_WEBHOOK_SECRET_KEY_PREVIOUS_FILE` for zero-downtime key rotation), and observability files ([deploy/openobserve/README.md](deploy/openobserve/README.md)).
- **Key environment variables in Coolify:** `GS_PUBLIC_ORIGIN` (`https://goblinshift.dev`), `GS_GOOGLE_CLIENT_ID`, `GS_GITHUB_CLIENT_ID`, and `GS_SIGNUP_MODE` (`open` in production; defaults to `closed` per [ADR 023](docs/adr/023-cadastro-fechado-ate-a-abertura.md)).
- **Executor image (`ghcr.io/bipoxdxd/goblinshift-executor`):** built from [`docker/executor.Dockerfile`](docker/executor.Dockerfile) on digest-pinned `python:3.14.10-slim-trixie`, containing only `goblinshift/processing/`, Pillow 13.0.0 (native AVIF + GPL-free PNG quantization), `pikepdf` 10.16.0 (`qpdf`), and minimal FFmpeg 8.1.2 with static LAME 3.100 (LGPL 2+), Opus 1.6.1 (BSD-3), and `libvpx 1.15.2` (BSD-3 + `PATENTS`), `libvpx-vp9`, `webm`, and `loudnorm` (zero GPL/`nonfree`/`version3`; [ADR 078](docs/adr/078-media-mill-v3-miniaturas-audio-e-video-vp9.md)). Runs as `61000:61001` with `ENTRYPOINT ["python", "-m", "goblinshift.processing.executor", "/work"]`.
- **Host acceptance, worst-case & chaos tests:** `deploy/gvisor.sh`, `deploy/executor-ctl/install.sh`, weekly `goblinshift-acceptance.timer` (`deploy/acceptance/run.py`), `acceptance.chaos` (SIGKILL/cgroup freeze fencing proofs), and `uv run pytest -m executor_image` / `-m executor_ctl`.
- **Encrypted external backups:** daily `age`-encrypted PostgreSQL dumps uploaded to a Backblaze B2 bucket with 30-day compliance Object Lock ([ADR 022](docs/adr/022-backup-externo.md)), tested monthly in CI (`uv run pytest tests/backup`, restore runbook in [docs/runbooks/restauracao.md](docs/runbooks/restauracao.md)).
- **SLOs & alerts:** versioned OpenObserve SQL alerts and SLIs in [`deploy/openobserve/`](deploy/openobserve/README.md) (`uv run pytest -m openobserve`).

## Repository structure

```text
src/goblinshift/
  entrypoints/       API (/api/v1), gs-worker and gs-maintenance processes, CLIs (gs-admin, gs-csv-janitor, gs-export-openapi)
  platform/          configuration, database, telemetry, and schema compatibility
  processing/        recipes (csv_janitor/, image_forge/, downloads_detox/, pdf_press/, media_mill/), packager, and executor
  runs/              run lifecycle: acceptance, queue, fencing, worker, maintenance
  files/             storage, uploads, artifacts, usages, transfers, and retention
  catalog/           published recipe versions, schemas, and defaults
  identity/          accounts and API keys
  presets/           private per-account presets with ETag revisions
  webhooks/          signed endpoints (HMAC-SHA256), AES-256-GCM encryption, anti-SSRF egress, and dispatcher
migrations/          Alembic (expand/contract)
docker/              app, executor, Nginx+SPA, and OpenTelemetry Collector images/configs
deploy/              VPS provisioning, gVisor, Coolify release, encrypted backups, OpenObserve alerts, and acceptance/chaos tests
web/                 React SPA (Vite + TypeScript); src/api is the sole API boundary
```

## Docker builds and architecture

Use `make image` to build and verify images native to the active Docker daemon, `make image-release` to export multi-arch (`linux/amd64` and `linux/arm64`) artifacts under `.docker-artifacts/`, and `make up` for the native local stack. Custom builds and verification use `scripts/docker-build.sh`.
