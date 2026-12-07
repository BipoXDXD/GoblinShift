# Design Consolidado — Onda Pós-Abertura (Observabilidade Webhooks/Dashboards IaC/`30 MiB` + `media-mill` v3)

- **Data:** 2026-12-07
- **Estado:** Aprovado pelo dono
- **Base:** `main` (`4f7f7e25d3b69e0ed0d3006b8b485d76517efe06`)

## 1. Intenção, Metas, Não-Metas e Anti-Metas

- **Por quê:** Eliminar o último ponto cego operacional após a abertura pública (`GS_SIGNUP_MODE=open`) — Webhooks HMAC sem alertas/dashboards IaC, nota legal desatualizada sobre o gateway de borda e drift do YAML no Coolify `edge` — e fechar 100% do catálogo de receitas na geração `v3` (`media-mill`).
- **Metas:**
  1. Cobrir o ciclo completo de Webhooks (entregas + backlog na `maintenance`) em wide events e alertas OpenObserve, além de dashboards versionados como código (IaC) compatíveis com `openobserve:v1.1.2`.
  2. Alinhar `docs/legal/` ao teto real de `30 MiB` (`10m × 3`) sem quebrar a versão vigente `v6` dos termos, e sincronizar o recurso Coolify `edge` (`tvpvf42dg6j3mpddcysf6fe5`) no deploy do PR 1.
  3. Publicar `media-mill` v3 (ADR 078) com miniaturas configuráveis, tira de contato (contact sheet), controles explícitos de áudio (`channels`, `sample_rate`, `loudnorm` EBU R128) e transcodificação opt-in de vídeo curto para WebM VP9 (`libvpx-vp9`), preservando `v1`/`v2` congeladas e `0` GPL/nonfree.
- **Não-metas:** Alterar `/opt/coolify-release/receiver.py`, adicionar codecs GPL (`x264`/`x265`), suporte a vídeos longos (`> 60 s`) em VP9, editar `CURRENT_TERMS_VERSION = "v6"` exigindo reaceite, ou mexer em `stillon.tech`.
- **Anti-metas (falha mesmo se tecnicamente funcionar):**
  - Spans de webhook contaminando os 3 SLOs existentes (`aceitacao`, `execucao`, `download`) ou vazando URLs, segredos ou payloads.
  - Conversão silenciosa de áudio/vídeo no `media-mill` v3 ou estouro do orçamento do executor (`video_s = 180 s`, `DEFAULT_BUDGET_S = 480 s`) em 1 vCPU sob gVisor.
  - Quebra de contrato OpenAPI (`oasdiff breaking > 0`) ou de qualquer regra Spectral OWASP / `test_span_fitness.py` / `test_executor_ffmpeg_configure.py`.

## 2. Abordagens Consideradas e Decisão

1. **Abordagem 1 — 2 PRs independentes: Trilha B primeiro, Trilha A em seguida (ESCOLHIDA):**
   - **PR 1 — Trilha B:** telemetria de webhooks + backlog na manutenção, 3 alertas e 3 dashboards IaC no OpenObserve, alinhamento editorial dos `30 MiB` em `docs/legal/` e sync do recurso Coolify `edge` no deploy.
   - **PR 2 — Trilha A (`media-mill` v3 Completo — ADR 078):** build estático de `libvpx` + `loudnorm` no estágio `ffmpeg` do executor/dev, contrato v3 aditivo, presets de sistema, Bancada PT-BR/EN, OpenAPI e E2E.
   - *Por quê:* isola o risco de compilação C/gVisor multi-arch do executor da entrega de observabilidade/docs, mantendo revisões focadas e rollback independente.
2. **Abordagem 2 — PR único integrado (A + B juntos):** rejeitada por acoplar compilação C (`libvpx`/FFmpeg), contrato v3, UI, OpenObserve IaC e docs legais no mesmo ciclo de revisão e rollback.
3. **Abordagem 3 — 3 PRs separando a recompilação do FFmpeg antes do `media-mill` v3:** rejeitada por quebrar temporariamente a invariante de `tests/test_executor_ffmpeg_configure.py` (só habilitar encoders/muxers usados por receitas publicadas) sem ganho funcional intermediário.

## 3. PR 1 — Trilha B: Observabilidade de Webhooks, Dashboards IaC, Docs `30 MiB` & Sync `edge`

### 3.1 Telemetria de Webhooks e Backlog na Manutenção
- **`WebhookDispatcher._emit_telemetry` (`src/goblinshift/webhooks/dispatcher.py`):**
  - Adicionar `WideEventKind.WEBHOOK_DELIVERY = "webhook_delivery"` em `src/goblinshift/platform/telemetry.py`.
  - Marcar o span `webhook.delivery` com `main = True`, `event.kind = "webhook_delivery"` e `service.role = "maintenance"`. Todos os atributos `webhook.*` permanecem em `WIDE_EVENT_FIELDS`; nunca expor URL, segredo ou payload.
- **Métricas de backlog no `maintenance.cycle` (`src/goblinshift/webhooks/store.py` + `src/goblinshift/entrypoints/maintenance.py`):**
  - `WEBHOOK_OVERDUE_AFTER = timedelta(minutes=5)` e `count_delivery_backlog(session, now) -> tuple[int, int]` retornando `(pending, overdue)` usando o índice parcial existente `webhook_delivery_pending_due_idx` (zero migration).
  - Contabilizar falhas do sub-tick `_safe_dispatch_tick` entre voltas (`WebhookDispatchMonitor`) e emitir no ciclo `"webhooks"` os atributos `maintenance.webhooks_pending`, `maintenance.webhooks_overdue` e `maintenance.webhooks_dispatch_failed`.
  - Quando `overdue > 0`, emitir warning `alert = "webhooks_overdue"` com `events = overdue`.
- **Invariante:** spans `webhook.delivery` com `main = true` não alteram `aceitacao`, `execucao` ou `download`.

### 3.2 Alertas e Dashboards como Código (IaC) no OpenObserve `v1.1.2`
- **3 novos alertas** em `deploy/openobserve/catalog.py` + `deploy/openobserve/sql/`:
  1. `causa-webhooks-atrasados` (`WARNING`, `10 min`, `silence 180 min`): `maintenance_webhooks_overdue > 0` ou `maintenance_webhooks_dispatch_failed > 0` em `>= 3` voltas no período.
  2. `causa-webhooks-falhando` (`WARNING`, `15 min`, `silence 180 min`): `>= 5` entregas com `webhook_outcome = 'failed'` (excluindo `ssrf_blocked`).
  3. `causa-webhooks-ssrf-bloqueado` (`WARNING`, `15 min`, `silence 180 min`): `>= 3` bloqueios `webhook_error_code = 'ssrf_blocked'`.
- **Dashboards IaC (`deploy/openobserve/dashboards.py`, `client.py`, `provision.py`, `__main__.py`):**
  - Provisionamento idempotente com prefixo `gs-` (cria, atualiza in-place quando divergente, remove órfãos com prefixo `gs-`, preserva dashboards sem prefixo; 2ª execução = no-op).
  - **3 dashboards:** `gs-slos-e-queima`, `gs-borda-e-pos-abertura`, `gs-webhooks-e-ci`, usando exclusivamente colunas declaradas no schema (`TRACE_COLUMNS`, `LOG_COLUMNS` e `service_name='goblinshift-ci'`).

### 3.3 Documentação Jurídica (`30 MiB`) e Deploy na VPS
- `docs/legal/aviso-de-privacidade.md` (item 5 + nota editorial `2026-12-07` em `v6`, sem alterar `CURRENT_TERMS_VERSION = "v6"`): refletir teto de **30 MiB** (`3 arquivos de 10 MiB`, rotação por tamanho / recriação do proxy).
- `docs/legal/notas-internas.md`: atualizar itens de rotação de logs do gateway registrando `json-file` `10m × 3` em `deploy/coolify/gateway.json`.
- **Deploy PR 1 (`ssh stillon`, fora de `00:00–01:00 BRT`, `goblinshift-pg-backup.service = inactive`):**
  - `Coolify release` da app + jornadas pós-release;
  - `python3 -m openobserve provision` (40 alertas + 3 dashboards, 2ª execução idempotente, `false_triggers = 0`);
  - Sync do recurso Coolify `edge` (`tvpvf42dg6j3mpddcysf6fe5`) e validação de `edge-proxy-1` (`json-file 10m × 3`, `caddy validate`, `goblinshift.dev/{livez,readyz}=200`, `stillon.tech/=200`).

## 4. PR 2 — Trilha A: `media-mill` v3 Completo (ADR 078)

### 4.1 Executor FFmpeg (`docker/executor.Dockerfile` + `docker/worker-dev.Dockerfile`)
- Manter `--disable-everything`, zero `--enable-gpl`, zero `--enable-nonfree`, zero `--enable-version3`.
- Build estático de `libvpx` (BSD-3, versão + SHA-256 fixados em duas origens espelho + licença em `/opt/ffmpeg/share/doc/ffmpeg/libvpx/`).
- Flags adicionais no FFmpeg: `--enable-libvpx`, `--enable-encoder=...,libvpx_vp9`, `--enable-muxer=...,webm`, `--enable-filter=...,loudnorm`.
- Benchmark prévio em 1 thread (`10 s` 720p30 VP9 realtime + Opus + `loudnorm`): `2,19 s` (~4,5× tempo real); validar também dentro da imagem do executor sob gVisor.

### 4.2 Contrato `media-mill` v3 (Superconjunto Aditivo — ADR 078)
- `MEDIA_MILL_V3` (`CURRENT`), `MEDIA_MILL_V2` (`DEPRECATED`, `sunset_at = 2027-06-01T00:00:00Z`), `v1`/`v2` e snapshots congelados intactos.
- **Miniaturas & Contact Sheet (Pillow):** `thumbnail_count: Literal[0, 1, 3, 6, 9] = 1`, `thumbnail_positions_pct: list[int] | None = None` (1..9 inteiros `0..100` crescentes, mutuamente exclusivo com `thumbnail_count != 1`), `thumbnail_format: Literal["jpeg", "webp", "png"] = "jpeg"`, `thumbnail_max_side_px: Literal[320, 640, 960, 1280] = 640`, `contact_sheet: bool = False` (exige `>= 2` miniaturas; registra geometria e timestamps efetivos no `report.json`).
- **Áudio v3 opt-in:** `audio_channels: Literal["preserve", "mono", "stereo"] = "preserve"` (sem upmix sintético: `stereo` em fonte mono preserva mono com notice explícito), `audio_sample_rate_hz: Literal[44100, 48000] | None = None` (`opus` + `44100` recusado em 422), `normalize_loudness: bool = False` (`loudnorm` 1-pass `I=-16:TP=-1.5:LRA=11:print_format=json`, LUFS de entrada/saída no `report.json`).
- **Vídeo curto WebM VP9 opt-in:** `transcode_video: bool = False`, `video_max_height: Literal[360, 480, 720] = 720` (sem upscale, dimensões pares), `video_quality: Literal["compact", "balanced", "high"] = "balanced"` (`CRF 38/33/28`, `-deadline realtime -cpu-used 5 -b:v 0 -row-mt 0 -threads 1`, `+bitexact`, sem metadados/capítulos, áudio selecionado em `libopus 128k` quando presente). Teto efetivo pós-`trim` `<= 60 s` quando `transcode_video=True` (`VIDEO_TRANSCODE_TOO_LONG`), `CallTimeouts.transcode_s = 120` dentro de `video_s = 180` e `DEFAULT_BUDGET_S = 480`.
- **Regra geral de saída:** pelo menos 1 entre `extract_audio`, miniaturas `> 0` ou `transcode_video`.
- **Presets de sistema v3:** `podcast-mp3-mono`, `storyboard-3x3-webp`, `clip-webm-720p`, `audio-lossless-flac`.
- **Frontend & Contrato:** `web/src/recipes/media-mill/` (`reusableVersions: [1, 2]`, `useDraftLocaleSync`, i18n PT-BR/EN, WCAG 2.2 AA desktop + mobile `390×844`), OpenAPI aditivo (`oasdiff breaking = 0`, Spectral OWASP `= 0`) e E2E Playwright.
