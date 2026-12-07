# ADR 077: Evolução Aditiva para Versões 3 das Receitas (`image-forge`, `csv-janitor`, `pdf-press`, `downloads-detox`)

- **Data:** 2026-12-07
- **Estado:** Aceito

## Contexto

As versões 1 e 2 das cinco receitas publicadas em `src/goblinshift/catalog/versions.py` têm schema e defaults congelados em `tests/catalog/congeladas/` (GoblinShiftPlan 1.6, ADR 066, ADR 067, ADR 070). A pesquisa competitiva (`docs/pesquisa/concorrencia-imagem-e-midia.md` e `docs/pesquisa/concorrencia-pdf-csv-e-organizacao.md`) mapeou recursos de alto valor ainda não expostos nas v2:

1. **`image-forge` v3:** saída **AVIF** (`image/avif`), otimização/quantização de **PNG** sem dependência GPL (`png_optimize`, `png_quantize_colors` via Pillow `MEDIANCUT`/`FASTOCTREE`), e busca binária de **tamanho-alvo** em bytes (`target_max_bytes`) em saídas com perda (`jpeg`, `webp`, `avif`).
2. **`csv-janitor` v3:** ordenação explícita (`sort_by`, até 3 chaves, comparação textual ou `Decimal` opt-in), renomeação de colunas (`rename_columns`), remoção de colunas vazias (`drop_empty_columns`), preenchimento opt-in de linhas curtas (`fill_short_rows`), deduplicação normalizada (`deduplicate_normalized`), além de estatísticas por coluna (`column_stats`) e contagem de linhas curtas preenchidas no relatório.
3. **`pdf-press` v3:** divisão por múltiplos intervalos livres (`split_ranges`) em uma única execução `split` (mutuamente exclusiva com `pages_per_document`), preservando rotação, compressão sem perdas, `strip_metadata` e `page-map.json`.
4. **`downloads-detox` v3:** normalização de caixa/slug (`name_case`), modelo de nome com lista fechada de placeholders (`name_template`: `{index}`, `{name}`, `{kind}`) e aviso no relatório para arquivo texto vazio (`DETOX_EMPTY_FILE`), mantendo rejeição estrita em `classify()` quando a assinatura mágica diverge da extensão.

## Decisão

1. **Superconjuntos aditivos em v3:** publicar `image-forge` v3, `csv-janitor` v3, `pdf-press` v3 e `downloads-detox` v3 como `VersionStatus.CURRENT`, marcando as v2 correspondentes como `DEPRECATED` com `sunset_at = sunset_after_merge(date(2027, 1, 31))` (prazo >= 90 dias). `media-mill` v2 segue `CURRENT` sem v3 nesta onda.
2. **Congelamento preservado:** modelos, defaults e snapshots JSON de v1 e v2 permanecem intactos. Novas variantes v3 recebem snapshots próprios em `tests/catalog/congeladas/`.
3. **Execução segura no sandbox gVisor:**
   - **Image Forge:** Pillow 13.0.0 embute `avif` (`PIL.features.check("avif") == True`) e quantização nativa sem `libimagequant` (evita GPL). `target_max_bytes` limita a busca binária a no máximo `8` iterações determinísticas em memória e só vale quando a saída é estritamente com perda.
   - **CSV Janitor:** `Decimal` evita overflow/NaN; `column_stats` fica no `report.json` (nunca expõe células crudas em logs/telemetria) com valores truncados para teto seguro; `fill_short_rows` é opt-in (`False` por padrão).
   - **PDF Press:** `split_ranges` valida contra `MAX_OUTPUT_DOCUMENTS` e `MAX_OUTPUT_PAGES` antes de gravar qualquer byte.
   - **Downloads Detox:** `name_template` aceita exclusivamente `{index}`, `{name}`, `{kind}` e caracteres seguros de caminho relativo (rejeitando `..`, `/` ou chaves desconhecidas), passando pelo sanitizador `safe_stem`/`OutputDir`.
4. **Contrato OpenAPI estritamente aditivo:** `oasdiff breaking` = `0` erros e Spectral OWASP = `0` erros; a Bancada abre execuções e presets v1/v2 nos formulários v3 (`reusableVersions: [1, 2]`).

## Consequências

- Clientes existentes de v1 e v2 continuam operando sem quebra dentro da janela de `Sunset` (RFC 8594).
- O contrato e os formulários da Bancada evoluem sem migração destrutiva de banco (`run_item` armazena avisos por código `ItemWarningCode` já extensível em JSON/texto).
