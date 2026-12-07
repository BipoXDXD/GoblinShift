# Design Consolidado — Onda de Higiene CI/Dependabot, Vitrine v3 & Onboarding Pós-Abertura

- **Data:** 2026-12-07
- **Estado:** Aprovado pelo dono
- **Base:** `main` (`9946cace970defc80f1c918c11bf9873c2343707`)

## 1. Intenção, Metas, Não-Metas e Anti-Metas

- **Por quê:** Com o cadastro público aberto (`GS_SIGNUP_MODE=open`), o Google OAuth em produção (`ADR 023`) e as 5 receitas finalmente na geração `v3` (`PR #623` + `PR #626`), restam três lacunas de alto impacto: (1) dois alertas Dependabot abertos (`glob` moderate e `minimatch` low) mais duas fricções de CI/release vistas na `9946cace` (timeout QEMU `arm64` no build da SPA e HTTP 502 transitório em `gate.py`); (2) documentação, vitrine e guia de API ainda desatualizados para `media-mill` v3; e (3) ausência de orientação leve de primeira visita na Oficina e na Bancada com `?exemplo=1`.
- **Metas:**
  1. Zerar os 2 alertas Dependabot abertos (`#7` `glob >= 14.0.6` em `tools/spectral` e `#6` `minimatch >= 11.0.10` em `web`), preservando 100% do backport vendorizado de `picomatch` e dos gates de supply-chain (`scripts/checar-supply-chain-npm.sh` e `scripts/openapi-owasp.sh`).
  2. Eliminar a emulação QEMU `arm64` do estágio Node em `docker/web.Dockerfile` (`FROM --platform=$BUILDPLATFORM`) e tornar `deploy/coolify/release/gate.py` resiliente a falhas 5xx/rede transitórias da GitHub API.
  3. Alinhar `README.md`, `README.en.md`, `web/src/account/ApiGuidePage.tsx` e a vitrine (`docs/img/vitrine/`) à geração completa `v3` (incluindo `media-mill` v3 / ADR 078).
  4. Entregar onboarding leve e não intrusivo (PT-BR/EN, WCAG 2.2 AA, desktop + mobile `390×844`): faixa dispensável de 3 passos na Oficina, ação direta `"Testar exemplo"` em cada cartão de receita e aviso contextual curto na Bancada quando carregada com arquivo de exemplo.
- **Não-metas:** Alterar migrations de banco, mudar contratos OpenAPI, alterar `/opt/coolify-release/receiver.py`, mexer no palco 3D (`OficinaHero`), criar modais/tours bloqueantes ou alterar qualquer recurso de outros projetos na VPS (`stillon.tech`).
- **Anti-metas (falha mesmo se tecnicamente funcionar):**
  - Quebrar `scripts/openapi-owasp.sh` (Spectral) ao atualizar `glob` em `tools/spectral`, ou quebrar `scripts/picomatch_backport.py` / `scripts/checar-supply-chain-npm.sh` em `web`.
  - Retry em `gate.py` que mascare erros `4xx`, falhas de validação de SHA/attempt ou desrespeite timeout global.
  - Links aninhados (`<a>` dentro de `<a>`) em `RecipeCard`, quebra de foco por teclado, contraste abaixo de WCAG AA, ou regressão visual em `oficina.png` / goblins restritas (`jade`, `fagulha`) na vitrine.
  - Strings hardcoded sem tradução em `web/src/i18n/en.ts` ou capturas estáticas de `TEXT` que quebrem troca ao vivo `PT-BR <-> EN`.

## 2. Abordagens Consideradas e Decisão

1. **Abordagem 1 — 2 PRs desacoplados: PR 1 Higiene & CI → PR 2 Vitrine/Docs v3 & Onboarding (ESCOLHIDA):**
   - **PR 1 (`chore/higiene-ci-e-dependabot`):** Dependabot `#7` e `#6`, `FROM --platform=$BUILDPLATFORM` em `docker/web.Dockerfile`, e retry com backoff curto em `deploy/coolify/release/gate.py`.
   - **PR 2 (`feat/vitrine-v3-e-onboarding`):** `README.md`, `README.en.md`, `ApiGuidePage.tsx` v3, regeneração da vitrine (`media-mill` v3) e onboarding leve pós-abertura (Oficina + `RecipeCard` + Bancada).
   - *Por quê:* isola completamente supply-chain/Dockerfile/release-gate de UI/documentação, permite rollback independente e faz o próprio PR 2 já rodar numa CI livre do timeout QEMU `arm64`.
2. **Abordagem 2 — PR único unificado:** rejeitada por misturar lockfiles npm, Dockerfile multi-arch e script de release com mudanças de UI e ativos PNG/GIF da vitrine no mesmo PR.
3. **Abordagem 3 — Enxuta sem onboarding na UI:** rejeitada por deixar sem aproveitamento a abertura pública (`GS_SIGNUP_MODE=open` + OAuth em produção) para guiar novos visitantes até a primeira execução em 1 clique.

## 3. PR 1 — Higiene de Dependências, Build SPA Multi-Arch & Release Gate

### 3.1 Dependabot `#6` (`minimatch` em `web`) e `#7` (`glob` em `tools/spectral`)
- **`web/package.json` + `web/package-lock.json` (`#6`, low):**
  - Atualizar `overrides` em `web/package.json` garantindo `minimatch >= 11.0.10` em todas as árvores `>=7 <12` (ex.: `"minimatch@>=7 <11": "^11.0.10"` e `"minimatch@>=11 <11.0.10": "^11.0.10"` ou resolução equivalente no lockfile gerado com Node `24.22.3` / `npm 12`, preservando `"libc"` e `web/vendor/picomatch-4.0.7-backport4.tgz`).
  - Validar `python3 scripts/picomatch_backport.py verify .`, `npm --prefix web ci --ignore-scripts` e suíte frontend (`typecheck`, `lint`, `vitest`, `build`).
- **`tools/spectral/package.json` + `tools/spectral/package-lock.json` (`#7`, moderate):**
  - Origem confirmada: `node_modules/@rollup/plugin-commonjs` exige `glob: ^7.1.6` (resolvido hoje como `7.2.3`).
  - Estratégia: verificar primeiro se há atualização de `@stoplight/spectral-cli` ou `@rollup/plugin-commonjs` via `overrides` que remova/atualize `glob` para `>= 14.0.6` mantendo compatibilidade real; caso contrário, aplicar `overrides: { "glob": "^14.0.6" }` e **provar em runtime** executando `npm --prefix tools/spectral ci --ignore-scripts` + `./scripts/openapi-owasp.sh web/openapi/openapi.json` (`0` erros, saída limpa) e verificar se o Spectral executa todas as regras OWASP (incluindo teste negativo controlado em temp file para garantir que o linter não ficou silencioso).

### 3.2 Eliminação de Emulação QEMU `arm64` no Build da SPA (`docker/web.Dockerfile`)
- Alterar linha 5 de `docker/web.Dockerfile`:
  - De `FROM node:26.13.1-trixie-slim@sha256:... AS build`
  - Para `FROM --platform=$BUILDPLATFORM node:26.13.1-trixie-slim@sha256:... AS build`
- Preservar o estágio final `FROM nginx:1.30.6@sha256:...` **sem** `--platform=$BUILDPLATFORM` (continua gerando `linux/amd64` e `linux/arm64` nativos para o Nginx; apenas o artefato estático `/web/dist/` é construído na arquitetura nativa do runner).
- Atualizar `tests/test_nginx_spa.py::test_estagio_node_do_build_e_fixado_por_digest` para exigir `--platform=$BUILDPLATFORM` junto ao digest SHA-256 fixado, e garantir que `tests/test_web_image_build_context.py` continue passando sem alterações de segurança.

### 3.3 Retry Transitório na GitHub API em `deploy/coolify/release/gate.py`
- Na função `api(path: Any) -> Any`:
  - Tratar apenas erros **transitórios de transporte/upstream**: status HTTP `{500, 502, 503, 504}` (e `429` respeitando `Retry-After` limitado) ou exceções `http.client.HTTPException` / `OSError` (`TimeoutError`, `ConnectionResetError`).
  - Máximo de `3` tentativas com backoff exponencial curto e limitado (ex.: `1s`, `2s`, usando `time.sleep` injetável/monkeypatchável nos testes).
  - **Nunca** fazer retry em `4xx` (`400`, `401`, `403`, `404`, `422`), respostas JSON inválidas ou erros de validação em `validate(...)`.
  - Incluir o código HTTP / tipo de falha na mensagem de erro final (`ValueError`) sem nunca vazar `GH_TOKEN`.
- Adicionar suíte de testes unitários cobrindo: sucesso na 1ª tentativa, retry bem-sucedido após `502` / `503` / `TimeoutError`, esgotamento de tentativas após `502` persistente, ausência de retry em `403`/`404` e preservação integral de `validate(...)`.

## 4. PR 2 — Vitrine & Docs `media-mill` v3 + Onboarding Pós-Abertura

### 4.1 Referências Mobbin & Direção Visual (WCAG 2.2 AA, Dark Tavern — ADR 032)
Referências inspecionadas no Mobbin MCP para nortear hierarquia, espaçamento e affordances:
- **WorkOS** ([tela de início dark mode](https://mobbin.com/screens/f677d703-2f96-4509-ba6a-5202b73296d0?utm_source=antigravity&utm_medium=ai-assistant&utm_source_platform=mcp)): faixa horizontal numerada `1 · 2 · 3` ("Quick start") com baixa densidade e botão explícito `Dismiss` no topo.
- **Vercel** ([get started sandboxes](https://mobbin.com/screens/a6a9687e-bcda-48eb-bd0c-a92d4e0e000b?utm_source=antigravity&utm_medium=ai-assistant&utm_source_platform=mcp)): bloco de primeiros passos conciso separando orientação de ação imediata sem modal.
- **ElevenLabs** ([developer quickstart](https://mobbin.com/screens/fff7b2c5-a015-4027-ab22-901ef51647f2?utm_source=antigravity&utm_medium=ai-assistant&utm_source_platform=mcp)): atalhos diretos e bloco de código pronto para copiar com clareza visual.
- **GitBook** ([developer platform home](https://mobbin.com/screens/380d843b-3d72-4faf-a3ac-9f510df4093c?utm_source=antigravity&utm_medium=ai-assistant&utm_source_platform=mcp)): trio horizontal limpo em dark mode com hierarquia de título + descrição curta + ação.

### 4.2 Onboarding Leve na Oficina (`HomePage.tsx` + `RecipeCard.tsx`)
- **Faixa compacta dispensável (`QuickStartStrip` em `web/src/app/QuickStartStrip.tsx`):**
  - Posicionada **abaixo do `<section>` do hero** e acima de `#receitas` (preserva 100% do `OficinaHero` 3D e do recorte `oficina.png` na vitrine).
  - Estrutura: cabeçalho curto (`"Como começar em 3 passos"` / `"Get started in 3 steps"`), botão `"Ocultar guia"` / `"Dismiss guide"` (`min-h-11`, persistência segura em `localStorage["gs-onboarding-dismissed"] = "1"` com `try/catch`) e `<ol>` de 3 passos em `grid-cols-1 md:grid-cols-3`:
    1. **Teste sem enviar nada:** explique que todas as receitas têm arquivo de exemplo pronto para experimentar em 1 clique.
    2. **Aplique ajustes prontos v3:** destaque os presets do sistema (ex.: AVIF Web, Storyboard 3×3 WebP, Podcast MP3 mono) sem precisar configurar do zero.
    3. **Baixe ou reutilize:** saídas privadas por 24 h, reuso zero-copy entre receitas, CLI `gs` e Webhooks HMAC.
  - Sem modal, sem overlay, sem dependência de backend e 100% reativo à troca ao vivo `PT-BR <-> EN` (`useLocale` / leitura dinâmica de `TEXT`).
- **Ação direta `"Testar exemplo"` nos cartões da Oficina (`RecipeCard.tsx`):**
  - `RecipeCard` recebe prop opcional `sampleTo?: string` (preenchida na `HomePage` com `workbenchSamplePath(recipe.id)` e omitida na página de compartilhamento `SharePage`).
  - Layout sem links aninhados: o `<Link to={to} className="card-link ...">` permanece como ação principal cobrindo o card via `::after`, enquanto o link secundário `<Link to={sampleTo} className="relative z-10 ...">` fica no rodapé do card lado a lado (com `min-h-11`, separação clara, foco próprio visível e `sr-only` citando o nome da receita, ex.: `"Testar exemplo de Media Mill"`).

### 4.3 Aviso Contextual Curto na Bancada com Amostra (`Workbench.tsx`)
- Quando a amostra é carregada (via `?exemplo=1` ou botão `"Testar com arquivo de exemplo"`):
  - Exibir um aviso leve dispensável (`SampleGuideNotice`, `role="status"`, tokens `bg-info-bg` / `border-info-accent` / `text-info-fg`, botão `"Ocultar"` `min-h-11`) logo acima da seção de parâmetros / `SystemPresets`:
    - Quando `systemPresets.length > 0`: orienta a escolher um ajuste pronto abaixo (opcional) e clicar em **Executar**.
    - Quando `systemPresets.length === 0`: orienta a revisar os parâmetros e clicar em **Executar**.
  - Fecha automaticamente ao submeter a execução, remover todos os arquivos ou clicar em `"Ocultar"`.
  - Não aparece quando o usuário sobe arquivos normalmente (preservando `bancada-celular.png` e `jornada.gif`).

### 4.4 Documentação, `ApiGuidePage.tsx` e Vitrine `media-mill` v3
- **`README.md` e `README.en.md`:**
  - Atualizar abertura, tabela de receitas, seção detalhada de receitas e descrição da imagem do executor (`libvpx 1.15.2` estático BSD-3, `loudnorm` EBU R128 1-pass, miniaturas configuráveis + contact sheet Pillow, transcodificação WebM VP9 opt-in `<= 60 s`, 4 presets de sistema v3, `v2` deprecated com `sunset_at = 2027-06-01`, ADR 078).
  - Validar `tests/test_readme.py` e paridade PT-BR/EN.
- **`web/src/account/ApiGuidePage.tsx`:**
  - Atualizar o snippet `POST /api/v1/runs` de `"recipe_version": 1` para `"recipe_version": 3`.
  - Enriquecer o quickstart da CLI `gs` incluindo um exemplo prático de `media-mill` v3 (além do `image-forge` v3).
  - Garantir paridade de copy PT-BR/EN (`web/src/text.ts`, `web/src/i18n/en.ts`) e testes existentes de `ApiGuidePage`.
- **Vitrine (`web/e2e/vitrine/vitrine.spec.ts` + `docs/img/vitrine/`):**
  - Atualizar o preenchimento de `media-mill` em `vitrine.spec.ts` para exercitar a v3 (ex.: aplicar preset v3 / contact sheet WebP ou áudio MP3 + `normalize_loudness`) garantindo que `receita-media-mill.png` exiba resultados da v3 sem exceder `PNG_MAX` (`350 KiB`) nem incluir `jade`/`fagulha`.
  - Regenerar `docs/img/vitrine/` via `cd web && npm run vitrine` e validar com `pytest tests/test_vitrine_imagens.py tests/test_readme.py`.

## 5. Verificação, Revisões & Critérios de Entrega

- **PR 1:**
  - Local: `pytest tests/test_nginx_spa.py tests/test_web_image_build_context.py tests/test_security_workflows.py` + novos testes de `gate.py`, `./scripts/openapi-owasp.sh`, `python3 scripts/picomatch_backport.py verify .`, build + testes `web` (`npm run typecheck`, `npm run lint`, `npm test`, `npm run build`).
  - Gate pré-merge: revisão independente `Hydrogen High` (`code` + `security`), `100%` dos checks de CI verdes com `0` skips (confirmando tempo reduzido em `Imagem do Nginx com a SPA`), e pós-merge confirmar `Coolify release`, jornadas na VPS e encerramento dos 2 alertas Dependabot.
- **PR 2:**
  - Local: testes unitários Vitest (`HomePage`, `RecipeCard`, `QuickStartStrip`, `Workbench`, `ApiGuidePage`), `npm run typecheck`, `npm run lint`, `npm run type-coverage`, `npm run knip`, `npm run vitrine`, Playwright E2E incluindo desktop + mobile (`390×844`) e auditoria WCAG 2.2 AA (`PT-BR` e `EN`, `light` e `dark`), mais `pytest tests/test_vitrine_imagens.py tests/test_readme.py`.
  - Gate pré-merge: revisões independentes `Hydrogen High` (`code` + `design` com WCAG 2.2 AA), `100%` dos checks de CI verdes com `0` skips, deploy + validação na VPS (`ssh stillon`) fora da janela de backup (`goblinshift-pg-backup.service = inactive`).
