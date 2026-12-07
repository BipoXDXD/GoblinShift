# PR 2 — Vitrine & Docs `media-mill` v3 + Onboarding Pós-Abertura

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Alinhar `README.md`, `README.en.md`, `ApiGuidePage.tsx` e a vitrine (`docs/img/vitrine/`) ao `media-mill` v3 (ADR 078), e entregar onboarding leve de primeira visita (PT-BR/EN, WCAG 2.2 AA) na Oficina e na Bancada com amostra.

**Architecture:** Três blocos independentes de baixo acoplamento: (1) componentes de onboarding na Oficina (`QuickStartStrip`, `RecipeCard` com `sampleTo`) e aviso contextual na Bancada (`SampleGuideNotice`), (2) atualização do `ApiGuidePage.tsx` para v3 + copy i18n PT-BR/EN, e (3) atualização de `README.md`/`README.en.md` e regeneração da vitrine (`vitrine.spec.ts` → `docs/img/vitrine/`).

**Tech Stack:** React 19, TypeScript strict (`type-coverage 100%`), Tailwind CSS v4, Vitest + Testing Library + axe, Playwright E2E, Python (`pytest`).

**Spec:** `docs/superpowers/specs/2026-12-07-higiene-ci-vitrine-v3-e-onboarding-design.md`

## Global Constraints

- Manter `type-coverage` em 100%, zero `any`, zero `knip` unused exports e zero violações `axe` WCAG 2.2 AA em `light`/`dark`, `PT-BR`/`EN`, desktop e mobile (`390×844`).
- Paridade estrita PT-BR/EN em `web/src/text.ts` e `web/src/i18n/en.ts`; nunca capturar strings de `TEXT` fora do render de forma que quebre troca ao vivo de idioma.
- Zero links aninhados em `RecipeCard`; preservar `OficinaHero` 3D e o recorte `oficina.png`.
- Vitrine dentro dos orçamentos de `tests/test_vitrine_imagens.py` (`PNG <= 350 KiB`, `GIF <= 3 MiB`, pasta `<= 6 MiB`, zero `jade`/`fagulha`) e todos os links válidos em `tests/test_readme.py`.

## Review Focus

- `localStorage` indisponível ou lançando `SecurityError` (iframe/modo privado restrito) não pode quebrar a renderização de `QuickStartStrip` → encapsular leitura/escrita em `try/catch` com teste dedicado.
- Troca de idioma `PT-BR <-> EN` com `QuickStartStrip`, `RecipeCard` e `SampleGuideNotice` montados precisa atualizar todos os textos imediatamente sem recarregar a página → teste Vitest/Playwright cobrindo troca ao vivo.
- `RecipeCard` em `SharePage.tsx` não recebe `sampleTo` → confirmar que o link secundário `"Testar exemplo"` só aparece na `HomePage` e nunca na `SharePage`.
- `SampleGuideNotice` na Bancada não pode aparecer ao subir arquivos manualmente (evitando poluir fluxos normais e capturas `bancada-celular.png`/`jornada.gif`) e deve sumir ao submeter ou esvaziar a lista.
- `vitrine.spec.ts` para `media-mill` v3 precisa selecionar parâmetros que existam na v3 e não acionem arte de `jade`/`fagulha` na captura final.

---

### Task 1: Copy i18n PT-BR/EN + `QuickStartStrip` e `RecipeCard` com `"Testar exemplo"`

**Files:**
- Modify: `web/src/text.ts`
- Modify: `web/src/i18n/en.ts`
- Create: `web/src/app/QuickStartStrip.tsx`
- Create: `web/src/app/QuickStartStrip.test.tsx`
- Modify: `web/src/recipes/RecipeCard.tsx`
- Modify: `web/src/app/HomePage.tsx`
- Modify: `web/src/app/HomePage.test.tsx`

**Interfaces:**
- Produces:
  - `QuickStartStrip(): ReactElement | null` (chave `localStorage`: `"gs-onboarding-dismissed"`, valor `"1"`)
  - `RecipeCard({ recipeId, to, sampleTo }: { readonly recipeId: RecipeId; readonly to: string; readonly sampleTo?: string }): ReactElement`

- [ ] **Step 1: Escrever testes Vitest para `QuickStartStrip` e `RecipeCard` na `HomePage` (TDD — RED)**

Em `web/src/app/QuickStartStrip.test.tsx`:
- renderiza os 3 passos numerados, respeita `axeViolations` sem erros;
- ao clicar em `"Ocultar guia"`, remove a faixa e grava `localStorage["gs-onboarding-dismissed"] = "1"`;
- inicia oculta quando `localStorage["gs-onboarding-dismissed"] === "1"`;
- funciona normalmente se `localStorage.getItem`/`setItem` lançarem exceção;
- atualiza os textos ao alternar idioma `PT-BR -> EN`.

Em `web/src/app/HomePage.test.tsx`:
- verifica que cada cartão de receita exibe link `"Abrir a Bancada"` e link irmão `"Testar exemplo"` apontando para `/bancada/<id>?exemplo=1` sem links aninhados (`a a` = `0`).

- [ ] **Step 2: Rodar os testes e confirmar falha esperada**

Run: `npm --prefix web run test -- src/app/QuickStartStrip.test.tsx src/app/HomePage.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Implementar chaves PT-BR/EN, `QuickStartStrip.tsx`, atualização de `RecipeCard.tsx` e integração em `HomePage.tsx`**

- Adicionar blocos `home.quickStart` e `home.tryRecipeSample` / `home.tryRecipeSampleOf` em `web/src/text.ts` e `web/src/i18n/en.ts` (lendo `TEXT` dentro dos componentes para reatividade ao vivo).
- Criar `QuickStartStrip.tsx` (inspirado em WorkOS/Vercel: `<section aria-labelledby={...}>` abaixo do hero e acima de `#receitas`, `<ol className="grid grid-cols-1 gap-4 md:grid-cols-3">`, botão `"Ocultar guia"` `min-h-11`).
- Em `RecipeCard.tsx`, aceitar `sampleTo?: string` e renderizar o rodapé do card com o `<Link to={to} className="card-link ...">` e, quando `sampleTo` existir, `<Link to={sampleTo} className="relative z-10 inline-flex min-h-11 items-center ...">` com `<span className="sr-only">` nomeando a receita.
- Em `HomePage.tsx`, renderizar `<QuickStartStrip />` entre o `<section>` do hero e `<section id={RECIPES_ANCHOR}>`, e passar `sampleTo={workbenchSamplePath(recipe.id)}` nos `RecipeCard`.

- [ ] **Step 4: Rodar testes e checagens de tipo**

Run: `npm --prefix web run test -- src/app/QuickStartStrip.test.tsx src/app/HomePage.test.tsx src/share/SharePage.test.tsx && npm --prefix web run typecheck`
Expected: PASS.

- [ ] **Step 5: Commit atômico da Task 1**

```bash
git add web/src/text.ts web/src/i18n/en.ts web/src/app/QuickStartStrip.tsx web/src/app/QuickStartStrip.test.tsx web/src/recipes/RecipeCard.tsx web/src/app/HomePage.tsx web/src/app/HomePage.test.tsx
git commit -m "feat(web): adiciona guia de primeiros passos dispensável e atalho de exemplo nos cartões"
```

---

### Task 2: Aviso Contextual de Amostra na Bancada (`Workbench.tsx`) + Guia da API v3 (`ApiGuidePage.tsx`)

**Files:**
- Modify: `web/src/text.ts`
- Modify: `web/src/i18n/en.ts`
- Modify: `web/src/workbench/Workbench.tsx`
- Modify: `web/src/workbench/Workbench.test.tsx`
- Modify: `web/src/account/ApiGuidePage.tsx`
- Modify: `web/src/account/ApiGuidePage.test.tsx`

**Interfaces:**
- Consumes: `sample.status`, `systemPresets.length`, `entries.length` em `Workbench.tsx`
- Produces: banner contextual dispensável `role="status"` quando amostra é carregada + snippets v3 em `ApiGuidePage.tsx`.

- [ ] **Step 1: Escrever testes Vitest para aviso contextual da Bancada e snippets v3 do `ApiGuidePage` (TDD — RED)**

- Em `web/src/workbench/Workbench.test.tsx`:
  - ao abrir com `sampleRequested` (ou clicar em `"Testar com arquivo de exemplo"`), exibe aviso contextual orientando ajustes prontos (quando existem) e botão Executar;
  - fecha ao clicar em `"Ocultar"`, ao remover todos os arquivos ou ao submeter;
  - não exibe o aviso quando o usuário adiciona arquivos manualmente.
- Em `web/src/account/ApiGuidePage.test.tsx`:
  - confirma `"recipe_version": 3` no snippet `POST /api/v1/runs`;
  - confirma exemplo CLI `media-mill` v3 no quickstart.

- [ ] **Step 2: Rodar testes e confirmar falha esperada**

Run: `npm --prefix web run test -- src/workbench/Workbench.test.tsx src/account/ApiGuidePage.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Implementar aviso contextual na `Workbench.tsx` e atualizar `ApiGuidePage.tsx`**

- Adicionar `workbench.sampleGuide` (`withPresets`, `withoutPresets`, `dismiss`) em `web/src/text.ts` e `web/src/i18n/en.ts`.
- Em `Workbench.tsx`, rastrear `sampleGuideVisible` (ativado quando a amostra termina de carregar com sucesso, resetado ao dispensar, ao limpar arquivos ou ao submeter) e renderizar banner `role="status"` compacto acima de `SystemPresets` / parâmetros.
- Em `ApiGuidePage.tsx`, atualizar `"recipe_version": 1` → `"recipe_version": 3` e acrescentar 1 comando `uv run gs run media-mill clipe.mp4 --param thumbnail_count=9 --param contact_sheet=true --param audio_format=mp3 --param normalize_loudness=true --wait --out saida/` no snippet CLI.

- [ ] **Step 4: Rodar testes frontend e verificações estáticas**

Run: `npm --prefix web run test -- src/workbench/Workbench.test.tsx src/account/ApiGuidePage.test.tsx && npm --prefix web run typecheck && npm --prefix web run lint && npm --prefix web run type-coverage && npm --prefix web run knip`
Expected: PASS.

- [ ] **Step 5: Commit atômico da Task 2**

```bash
git add web/src/text.ts web/src/i18n/en.ts web/src/workbench/Workbench.tsx web/src/workbench/Workbench.test.tsx web/src/account/ApiGuidePage.tsx web/src/account/ApiGuidePage.test.tsx
git commit -m "feat(web): adiciona orientação contextual de amostra na Bancada e atualiza Guia da API para v3"
```

---

### Task 3: Atualizar `README.md`, `README.en.md`, Vitrine `media-mill` v3 e E2E WCAG 2.2 AA

**Files:**
- Modify: `README.md`
- Modify: `README.en.md`
- Modify: `web/e2e/vitrine/vitrine.spec.ts`
- Modify: `docs/img/vitrine/*` (gerados por `npm --prefix web run vitrine`)
- Modify: `web/e2e/specs/i18n-a11y-audit.spec.ts` (ou novo teste E2E cobrindo onboarding desktop + mobile `390×844` PT-BR/EN `light`/`dark`)

**Interfaces:**
- Consumes: `docs/adr/078-media-mill-v3-miniaturas-audio-e-video-vp9.md`, `tests/test_vitrine_imagens.py`, `tests/test_readme.py`
- Produces: READMEs PT-BR/EN 100% atualizados para as 5 receitas v3 + vitrine regenerada + cobertura E2E de onboarding.

- [ ] **Step 1: Atualizar `README.md` e `README.en.md` para `media-mill` v3**

Atualizar abertura, tabela de vitrine, tabela detalhada de receitas (`media-mill` v3 com ADR 078, `v2` deprecated `sunset_at = 2027-06-01`, 4 presets v3, miniaturas configuráveis + contact sheet Pillow, `audio_channels`/`audio_sample_rate_hz`/`loudnorm`, `transcode_video` WebM VP9 opt-in `<= 60 s`) e seção da imagem do executor (`libvpx 1.15.2` estático BSD-3, `loudnorm`, zero GPL/nonfree).

- [ ] **Step 2: Atualizar `web/e2e/vitrine/vitrine.spec.ts` para `media-mill` v3 e regenerar `docs/img/vitrine/`**

Ajustar a entrada `media-mill` em `RECIPES` para exercitar a v3 (ex.: aplicar preset `Grade 3x3 WebP` ou configurar `contact_sheet` + `normalize_loudness`) e executar:
```bash
cd web && npm run vitrine
```
Validar os orçamentos e links com:
```bash
uv run pytest tests/test_vitrine_imagens.py tests/test_readme.py -v
```
Expected: PASS (0 skips, zero goblins restritas, dentro do orçamento de bytes/dimensões).

- [ ] **Step 3: Cobrir onboarding e atalho `"Testar exemplo"` em E2E Playwright (desktop + mobile `390×844`, WCAG 2.2 AA PT-BR/EN)**

Adicionar cenários em `web/e2e/specs/` cobrindo:
- `QuickStartStrip` visível na 1ª visita em PT-BR e EN (`light`/`dark`, desktop + mobile `390×844`), zero violações axe, e dispensada após clique em `"Ocultar guia"` (persistindo após reload);
- clique em `"Testar exemplo"` no card de uma receita abre a Bancada já com o arquivo de exemplo e o aviso contextual visível.

Run: `npm --prefix web run e2e -- e2e/specs/i18n-a11y-audit.spec.ts` (e spec afetado).
Expected: PASS (0 skips).

- [ ] **Step 4: Commit atômico da Task 3**

```bash
git add README.md README.en.md web/e2e/vitrine/vitrine.spec.ts docs/img/vitrine/ web/e2e/specs/
git commit -m "docs(vitrine): atualiza READMEs e vitrine para media-mill v3 e valida onboarding E2E"
```
