# Design — Trilha B: Evolução das Receitas v3 (`PR #623`)

- **Data:** 2026-12-07
- **Branch:** `feat/receitas-v3`
- **ADR:** [077-receitas-v3-evolucao-aditiva.md](file:///Users/01bipo/Documents/Projetos/Python/GoblinShift/docs/adr/077-receitas-v3-evolucao-aditiva.md)

## 1. Objetivo

Entregar a evolução v3 de quatro receitas (`image-forge`, `csv-janitor`, `pdf-press`, `downloads-detox`) preservando integralmente os contratos v1/v2 e o orçamento do executor gVisor, com paridade PT-BR/EN no frontend, acessibilidade WCAG 2.2 AA, cobertura de testes sem `skip` e conformidade OpenAPI/Spectral/oasdiff.

## 2. Escopo Detalhado por Camada

### 2.1 Contrato Compartilhado de Receitas (`processing.recipe`, `runs.comparison`, `packaging.zip_writer`)
- `ItemWarningCode` recebe:
  - `IMAGE_TARGET_SIZE_UNMET`: `target_max_bytes` pedido não pôde ser atingido mesmo na menor qualidade permitida (o menor arquivo encontrado é gravado com o aviso no item).
  - `CSV_SHORT_ROWS_FILLED`: linhas curtas foram preenchidas com `""` via `fill_short_rows=True`.
  - `DETOX_EXTENSION_MISMATCH`: extensão declarada no nome original diverge da assinatura mágica detectada.
  - `DETOX_EMPTY_FILE`: arquivo texto com 0 bytes aceito.
- `runs/comparison.py`: `ImageFormat.AVIF = "avif"`.
- `packaging/zip_writer.py`: adicionar `.avif` a `_STORED_SUFFIXES`.

### 2.2 `image-forge` v3
- `processing/image_forge/params_v3.py`: `OutputFormatV3` (`preserve`, `jpeg`, `png`, `webp`, `avif`), `ParamsV3` com:
  - Todos os campos da v2 (`fit`, `scale_percent`, `webp_quality`, `webp_lossless`, `jpeg_*`, `make_thumbnails`), mais:
  - `avif_quality: int = 65` (`30..95`, válido apenas quando `output_format in {PRESERVE, AVIF}`).
  - `png_optimize: bool = False` e `png_quantize_colors: int | None = None` (`2..256`), válidos quando `output_format in {PRESERVE, PNG}`.
  - `target_max_bytes: int | None = None` (`1024..52428800`), válido apenas para saída estritamente com perda: `output_format in {JPEG, WEBP, AVIF}` (quando `WEBP`, exige `webp_lossless=False`; recusa `PRESERVE` ou `PNG` para evitar ambiguidade em lotes mistos).
- `processing/image_forge/encoding.py` + `plan.py` + `recipe.py`:
  - `SaveFormat.AVIF = "avif"` (`.avif`).
  - Quantização PNG com Pillow nativo (`Quantize.FASTOCTREE` para imagens com alfa, `Quantize.MEDIANCUT` caso contrário, seguido de `optimize=True` quando `png_optimize=True` ou quantização ativa).
  - Busca binária determinística em `target_max_bytes`: testa primeiro a qualidade configurada; se exceder o alvo, executa busca binária no intervalo `[min_quality, configured_quality]` (máx. `8` iterações). Registra em `details` apenas quando `target_max_bytes is not None`: `target_max_bytes`, `target_max_bytes_met`, `target_search_iterations`, `effective_quality`. Emite `ItemWarningCode.IMAGE_TARGET_SIZE_UNMET` se nem a qualidade mínima atingir o limite.
- `catalog/image_forge_v3.py` + `catalog/versions.py`: `ImageForgeV3Parameters`, preset de sistema adicional `avif-web-1600` (`AVIF 1600`), `IMAGE_FORGE_V2` → `DEPRECATED`.

### 2.3 `csv-janitor` v3
- `processing/csv_janitor/params.py` + `catalog/csv_janitor_v3.py`:
  - `SortDirection` (`asc`, `desc`), `SortKey(column, direction="asc", numeric=False)`, `MAX_SORT_KEYS = 3`.
  - `sort_by: tuple[SortKey, ...]` (sem colunas duplicadas).
  - `rename_columns: Mapping[str, str]` (máx. `MAX_COLUMNS`, chaves e valores não vazios e únicos no cabeçalho final).
  - `drop_empty_columns: bool = False`.
  - `fill_short_rows: bool = False`.
  - `deduplicate_normalized: bool = False` (exige `deduplicate_by` não vazio quando `True`).
- `processing/csv_janitor/reading.py` + `janitor.py` + `recipe.py`:
  - Quando `fill_short_rows=True`, linhas com menos campos que o cabeçalho recebem padding de `""` e incrementam `filled_short_rows_count`; linhas mais longas continuam rejeitadas (`CSV_STRUCTURE_INVALID`).
  - Ordem determinística na v3: normalização → filtros → deduplicação (normalizada por `strip().casefold()` na chave se `deduplicate_normalized=True`) → projeção (`output_columns`) → ordenação (`sort_by`, valores numéricos via `Decimal` inválidos/vazios ordenados no fim com desempate estável) → `drop_empty_columns` (recusa se todas as colunas ficarem vazias) → `rename_columns` → estatísticas (`column_stats`: até `5` `top_values` com truncamento seguro a 80 chars, guardados em `details["column_stats_json"]` / relatório JSON da receita) → `formula_guard` e serialização.

### 2.4 `pdf-press` v3
- `processing/pdf_press/params.py` + `composition.py` + `catalog/pdf_press_v3.py`:
  - `SplitRange(first_page, last_page)`: intervalos inclusivos de páginas sem depender de `upload_id` (aplicados a cada documento no `split`).
  - `split_ranges: tuple[SplitRange, ...] | None = None`: válido apenas em `operation=split`, mutuamente exclusivo com `pages_per_document` explícito no modelo v3, limite `MAX_OUTPUT_DOCUMENTS`.
  - `_split_ranges`: gera um PDF por `(entrada, intervalo)` verificando `MAX_INPUT_PAGES`, `MAX_OUTPUT_PAGES` e `MAX_OUTPUT_DOCUMENTS` antes de gravar qualquer byte, e registra cada saída em `page-map.json`.

### 2.5 `downloads-detox` v3
- `processing/downloads_detox/params.py` + `naming.py` + `recipe.py` + `catalog/downloads_detox_v3.py`:
  - `NameCase` (`preserve`, `slug`): `slug` normaliza o stem para minúsculas ASCII via `safe_stem` + hífens.
  - `name_template: str | None = None` (`1..80` chars): válido apenas se não contiver `\`, `/`, `..`, caracteres de controle, nem chaves fora de `{index}`, `{name}`, `{kind}`. No catálogo v3, `name_template` e `name_mode == INDEXED` (`name_prefix` explícito) respeitam precedência clara: `name_template` só é aceito quando `name_mode == PRESERVE` ou explícito sem conflito (validator claro: se `name_template` informado, `name_prefix` explícito não pode conflitar; forma canônica permite usar `{index}` diretamente). Vamos documentar explicitamente: em `Params`, `name_template` é mutuamente exclusivo com `name_mode=indexed` explícito para evitar ambiguidade!
  - Relatório: emite `ItemWarningCode.DETOX_EXTENSION_MISMATCH` quando a extensão original difere da assinatura (`classify.expected_extensions`), e `ItemWarningCode.DETOX_EMPTY_FILE` quando um TXT tem `size == 0`.

### 2.6 Frontend (`web/src/recipes/` + `web/src/runs/` + i18n)
- Atualizar `FormVersions` em `web/src/recipes/types.ts` e `registry.tsx` para versão `3` nas 4 receitas (`reusableVersions: [1, 2]`).
- Atualizar formulários, schemas Zod, settings, fieldFor, labels PT-BR (`text.ts`) & EN (`en.ts`), traduções dos 4 novos `ItemWarningCode`, `fakeApi.ts`, testes Vitest e spec E2E Playwright (desktop + mobile + axe WCAG 2.2 AA).
