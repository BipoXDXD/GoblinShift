# ADR 078: Evolução Aditiva de `media-mill` para v3 (Miniaturas, Tira de Contato, Áudio v3 e WebM VP9)

- **Data:** 2026-12-07
- **Estado:** Aceito
- **Relacionado:** [ADR 036](036-media-mill-ffmpeg-minimo-no-executor.md), [ADR 063](063-media-mill-v2-audio-com-perda-e-corte.md), [ADR 077](077-receitas-v3-evolucao-aditiva.md), `NOTICE`

## Contexto

Com a publicação do PR `#623` (ADR 077), `image-forge`, `csv-janitor`, `pdf-press` e `downloads-detox` evoluíram aditivamente para v3, deixando `media-mill` como a única receita do catálogo ainda em v2 (`src/goblinshift/catalog/versions.py`). A pesquisa competitiva (`docs/pesquisa/concorrencia-imagem-e-midia.md`) identificou quatro lacunas de alto valor no `media-mill`:

1. **Miniaturas configuráveis e tira de contato (contact sheet):** mais opções de quantidade (`0, 1, 3, 6, 9`), instantes customizados em porcentagem (`thumbnail_positions_pct`), formatos modernos (`jpeg`, `webp`, `png`), largura máxima ajustável (`320, 640, 960, 1280 px`) e montagem de grade (`contact_sheet`) via Pillow.
2. **Áudio v3 explícito (zero conversão silenciosa):** escolha explícita de canais (`preserve`, `mono`, `stereo`, sem upmix sintético quando a fonte já é mono), taxa de amostragem (`44100`/`48000`) e normalização de loudness EBU R128 (`normalize_loudness` via filtro `loudnorm` em 1 passo, registrando LUFS medidos no relatório).
3. **Transcodificação opt-in de vídeo curto para WebM VP9:** saída `.webm` (`libvpx-vp9` + `libopus`) com teto de altura (`360p`/`480p`/`720p`, sem upscale) e qualidade fechada (`compact`/`balanced`/`high`) dentro de orçamento seguro de 1 vCPU sob gVisor.

## Decisão

1. **Superconjunto aditivo em v3:** publicar `media-mill` v3 como `VersionStatus.CURRENT`, marcando `media-mill` v2 como `DEPRECATED` com `sunset_at = sunset_after_merge(date(2027, 1, 31))` (`>= 90` dias), mantendo `v1` e `v2` congeladas e os snapshots em `tests/catalog/congeladas/` intocados.
2. **FFmpeg LGPL + `libvpx` estático (BSD-3) no estágio `ffmpeg` (`docker/executor.Dockerfile`):**
   - Compilar `libvpx` estaticamente (`--disable-shared --enable-static --prefix=/opt/codecs --disable-examples --disable-tools --disable-docs --disable-unit-tests --disable-vp8 --disable-vp9-decoder --enable-vp9-encoder`), com versão e SHA-256 verificados após duas origens espelho e cópia das licenças (`LICENSE` e `PATENTS`) em `/opt/ffmpeg/share/doc/ffmpeg/libvpx/` + registro no `NOTICE`.
   - Manter `--disable-everything`, zero `--enable-gpl`, zero `--enable-nonfree` e zero `--enable-version3`. Acrescentar apenas `--enable-libvpx`, encoder `libvpx_vp9`, muxer `webm` e filtro `loudnorm`.
3. **Limites determinísticos no sandbox gVisor:**
   - **Vídeo curto WebM VP9:** `transcode_video=True` aceita duração efetiva pós-`trim` de até `60 s` (`MAX_TRANSCODE_DURATION_MS = 60_000`); entradas acima de `60 s` sem recorte são recusadas por item com `RejectionCode.VIDEO_TRANSCODE_TOO_LONG` (migrations expand-and-contract `0051` e `0052` na CHECK `run_input_error_code_check`). Execução com `-deadline realtime -cpu-used 5 -b:v 0 -row-mt 0 -threads 1`, `CallTimeouts.transcode_s = 120` dentro de `video_s = 180` e `DEFAULT_BUDGET_S = 480`. Saídas gravadas em `OutputGroup.VIDEO` (`video/`) e armazenadas sem recompressão no ZIP (`_STORED_SUFFIXES` com `.webm`).
   - **Áudio sem surpresa:** `audio_channels="stereo"` em fonte mono mantém 1 canal e emite `ItemNoticeCode.MEDIA_AUDIO_ALREADY_MONO`; `extract_audio` com `opus` + `44100 Hz` é recusado na validação (Opus opera a `48 kHz`); `loudnorm` em 1 passo evita segunda leitura/passagem.
   - **Tira de contato (`contact_sheet`):** exige `>= 2` miniaturas efetivas e monta grade uniforme em `OutputGroup.THUMBNAILS` usando Pillow, gravando geometria e timestamps efetivos no `report.json`.
4. **Contrato OpenAPI aditivo e Bancada:** `oasdiff breaking` = `0` erros, Spectral OWASP = `0` erros, 4 presets prontos do sistema (`podcast-mp3-mono`, `storyboard-3x3-webp`, `clip-webm-720p`, `audio-lossless-flac`) e Bancada abrindo v1/v2 no formulário v3 (`reusableVersions: [1, 2]`).

## Consequências

- Todas as 5 receitas do GoblinShift passam a operar em v3 com paridade completa de contrato, OpenAPI, Bancada PT-BR/EN e acessibilidade WCAG 2.2 AA.
- A imagem do executor permanece LGPL 2.1+, autocontida e auditada por `tests/test_executor_ffmpeg_configure.py`, `tests/test_executor_image.py` e `scripts/check_runtime_licenses.py`, com acompanhamento de CVEs do `libvpx` pelo `ARG LIBVPX_VERSION`.
