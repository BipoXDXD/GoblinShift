# Instalação PWA, Rich Install UI & Polimento de App — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Tornar a instalação PWA do GoblinShift descobríveI e polida (CTA `"Instalar app"` no cabeçalho e rodapé quando instalável, diálogo acessível iOS Safari, `icon-maskable-512.png`, `screenshots` `wide`/`narrow`, `shortcuts` e `<meta name="theme-color">` dinâmico claro/escuro), preservando integralmente o layout/design system do website e o ADR 064 (`display: "minimal-ui"`, SW fino).

**Architecture:** Três frentes totalmente independentes sem arquivos em comum — (1) ativos/manifest/proveniência, (2) `index.html` + `<meta name="theme-color">` sincronizado com tema, e (3) hook `useInstallPrompt` + componentes `InstallAppButton`/`InstallIosDialog` integrados ao `Layout.tsx` — seguidas por validação E2E Playwright (`pwa-install.spec.ts`) e 3 revisões independentes (`code`, `design`, `security`).

**Tech Stack:** React 19, TypeScript strict (`type-coverage 100%`), Tailwind CSS v4 (tokens ADR 032), Vitest + Testing Library + axe, Playwright E2E, Pillow (geração determinística de `icon-maskable-512.png` e screenshots em `web/public/`).

**Spec:** `docs/superpowers/specs/2026-12-07-pwa-instalacao-e-polimento-design.md`

## Global Constraints

- Manter 100% do layout e design system do website (mesmos tokens `tokens.css`, componentes `Button`/`<dialog>`, tipografia e estrutura — sem bottom-bar ou redesign paralelo).
- Preservar `ADR 064`: `display: "minimal-ui"`, `id: "/"`, `start_url: "/"`, `scope: "/"`, `share_target` e `web/src/sw.ts` inalterados.
- Zero `any`, `type-coverage` 100%, `knip` 0 issues, `eslint --max-warnings=0`, `check-provenance.ts` 0 violações, `check-budget.ts` 0 violações, zero arte restrita (`jade`/`fagulha`) em `web/public/`.
- Nunca usar inline script em `web/index.html` (CSP `script-src 'self'`).
- Paridade estrita PT-BR/EN (`web/src/text.ts` e `web/src/i18n/en.ts`), WCAG 2.2 AA (`light`/`dark`, desktop + mobile `390×844`) e devolução de foco WCAG 2.4.3.

## Review Focus

- `beforeinstallprompt` só pode ser consumido uma vez (`prompt()` seguido de limpeza da referência) e não pode quebrar caso `prompt()` rejeite ou seja acionado duas vezes seguidas → estado `installing` + `try/finally` + teste unitário.
- Ao concluir a instalação (`appinstalled` ou `outcome === "accepted"`), os botões `"Instalar app"` saem do DOM; se o foco estiver em um deles, não pode cair em `document.body` → chamar `focusScreenTitle()` (WCAG 2.4.3) com teste dedicado.
- iPadOS 13+ reporta `navigator.platform === "MacIntel"` com `maxTouchPoints > 1`, enquanto Chrome/Firefox/Edge no iOS incluem `CriOS`/`FxiOS`/`EdgiOS`/`OPiOS` no `userAgent` → cobrir todos esses casos em `useInstallPrompt.test.ts`.
- `<meta name="theme-color">` precisa refletir `#fbf8f3` (claro) ou `#231813` (escuro) tanto na primeira pintura via `theme-init.js` quanto ao alternar tema em `useTheme.ts`, inclusive quando o usuário escolhe `"Claro"` num SO escuro → cobrir em `themeInit.test.ts`, `ThemeSwitcher.test.tsx` e `theme.spec.ts`.
- Toda nova imagem `.png` na raiz de `web/public/` precisa estar em `PROVENANCE.json` com SHA-256 exato, sem `jade`/`fagulha`, e respeitar as dimensões declaradas no `manifest.webmanifest` → validar com `check-provenance.ts` e `brand-icons.test.ts`.

---

### Task 1: Ativos PWA (`maskable` + `screenshots`), `PROVENANCE.json` e `manifest.webmanifest`

**Files:**
- Create: `web/public/icon-maskable-512.png`
- Create: `web/public/pwa-wide.png`
- Create: `web/public/pwa-narrow.png`
- Modify: `web/public/manifest.webmanifest`
- Modify: `web/src/assets/art/PROVENANCE.json`
- Modify: `web/scripts/brand-icons.test.ts`
- Modify: `web/src/share/manifest.test.ts`

**Interfaces:**
- Produces: ativos PNG na raiz de `web/public/` servidos pelo Nginx (`^/[^/]+\.(?:png|jpg|ico|svg)$`), manifesto enriquecido com `maskable`, `screenshots` e `shortcuts`, e testes de contrato verdes.

- [ ] **Step 1: Gerar `icon-maskable-512.png`, `pwa-wide.png` e `pwa-narrow.png`**
  - `icon-maskable-512.png` (`512×512`): emblema de `web/public/icon-512.png` escalado para ~68% (~348 px) centralizado sobre `#231813` (dentro da zona segura de 80% do W3C/Android).
  - `pwa-wide.png` (`1280×800`): derivado de `docs/img/vitrine/oficina.png` (que já exclui `jade` e `fagulha`), ajustado para exatamente `1280×800` sobre fundo `#231813`/`#fbf8f3` sem distorcer aspecto.
  - `pwa-narrow.png` (`400×800`): derivado de `docs/img/vitrine/bancada-celular.png` (já `400×800`, sem `jade`/`fagulha`).
- [ ] **Step 2: Registrar os 3 novos PNGs em `web/src/assets/art/PROVENANCE.json` com SHA-256 exatos** (`derived_from: "logo-a1-escudo"` / `"rubia-3d"` conforme arte presente, passando `node web/scripts/check-provenance.ts`).
- [ ] **Step 3: Atualizar `web/public/manifest.webmanifest`** adicionando `purpose: "any"` nos PNGs atuais, entrada `maskable` para `/icon-maskable-512.png`, `screenshots` (`wide` `1280x800` e `narrow` `400x800`) e `shortcuts` (`Image Forge`, `PDF Press`, `Media Mill`, `Histórico`).
- [ ] **Step 4: Atualizar `web/scripts/brand-icons.test.ts` e `web/src/share/manifest.test.ts` e validar**
  - Run: `node web/scripts/check-provenance.ts && npm --prefix web run test -- scripts/brand-icons.test.ts scripts/check-provenance.test.ts src/share/manifest.test.ts && npm --prefix web run format:check`
- [ ] **Step 5: Commit atômico da Task 1.**

---

### Task 2: `<meta name="theme-color">` Dinâmico & Meta Tags iOS (`index.html`, `theme-init.js`, `useTheme.ts`)

**Files:**
- Modify: `web/index.html`
- Modify: `web/public/theme-init.js`
- Modify: `web/src/theme/theme.ts`
- Modify: `web/src/theme/useTheme.ts`
- Modify: `web/src/theme/themeInit.test.ts`
- Modify: `web/src/theme/ThemeSwitcher.test.tsx`

**Interfaces:**
- Produces: `THEME_COLORS = { light: "#fbf8f3", dark: "#231813" } as const` e `applyThemeColor(doc: Document, resolved: ResolvedTheme): void` em `web/src/theme/theme.ts`, sincronizados com `web/public/theme-init.js`.

- [ ] **Step 1: Escrever testes em `themeInit.test.ts` e `ThemeSwitcher.test.tsx` (TDD — RED)** verificando `<meta name="theme-color">` em `"light"` (`#fbf8f3`) e `"dark"` (`#231813`) na carga inicial e ao alternar tema.
- [ ] **Step 2: Atualizar `web/index.html`, `web/public/theme-init.js`, `web/src/theme/theme.ts` e `web/src/theme/useTheme.ts`** (incluindo `mobile-web-app-capable`, `apple-mobile-web-app-capable`, `apple-mobile-web-app-title`, `apple-mobile-web-app-status-bar-style`).
- [ ] **Step 3: Rodar testes e verificações estáticas**
  - Run: `npm --prefix web run test -- src/theme/ && npm --prefix web run format:check && npm --prefix web run typecheck && npm --prefix web run lint`
- [ ] **Step 4: Commit atômico da Task 2.**

---

### Task 3: Hook `useInstallPrompt` + UI `"Instalar app"` (`Layout.tsx`, `InstallIosDialog.tsx`, i18n)

**Files:**
- Create: `web/src/pwa/useInstallPrompt.ts`
- Create: `web/src/pwa/useInstallPrompt.test.ts`
- Create: `web/src/pwa/InstallAppButton.tsx`
- Create: `web/src/pwa/InstallIosDialog.tsx`
- Create: `web/src/pwa/InstallApp.test.tsx`
- Modify: `web/src/text.ts`
- Modify: `web/src/i18n/en.ts`
- Modify: `web/src/app/Layout.tsx`
- Modify: `web/src/app/Layout.test.tsx`

**Interfaces:**
- Produces:
  - `useInstallPrompt(options?: { readonly onInstalled?: () => void }): InstallPromptState`
  - `InstallAppButton({ placement, installing, onClick }: InstallAppButtonProps): ReactElement`
  - `InstallIosDialog({ open, onClose }: InstallIosDialogProps): ReactElement`

- [ ] **Step 1: Escrever testes Vitest (TDD — RED)** cobrindo:
  - `useInstallPrompt`: `unavailable` padrão, captura `beforeinstallprompt` → `mode: "prompt"`, `triggerInstall()` chama `prompt()` uma única vez e limpa referência, `accepted` / `appinstalled` → `installed` + `onInstalled`, `dismissed` volta a `unavailable` até novo evento, detecção de `display-mode: minimal-ui | standalone` / `navigator.standalone`, detecção iOS Safari (iPhone + iPadOS `MacIntel` + `maxTouchPoints > 1`, excluindo `CriOS`/`FxiOS`/`EdgiOS`).
  - `InstallApp` + `Layout`: botão oculto por padrão; visível no cabeçalho e rodapé quando instalável; clique em `ios` abre `<dialog>` acessível (`axeViolations === []`) com 3 passos e troca ao vivo `PT-BR <-> EN`; fechar com `"Entendi"` ou `Esc` devolve foco ao disparador; instalar com foco no botão move foco para `h1` sem cair em `document.body`.
- [ ] **Step 2: Implementar `web/src/pwa/*`, chaves `pwa` em `text.ts`/`en.ts` e integração em `Layout.tsx`** mantendo 100% os tokens e componentes do design system atual.
- [ ] **Step 3: Validar suíte frontend completa**
  - Run: `npm --prefix web run format:check && npm --prefix web run typecheck && npm --prefix web run lint && npm --prefix web run type-coverage && npm --prefix web run knip && npm --prefix web run test && npm --prefix web run build`
- [ ] **Step 4: Commit atômico da Task 3.**

---

### Task 4: E2E Playwright (`pwa-install.spec.ts`) & Validação Integrada

**Files:**
- Create: `web/e2e/specs/pwa-install.spec.ts`

**Interfaces:**
- Consumes: Tasks 1, 2 e 3 integradas.

- [ ] **Step 1: Criar `web/e2e/specs/pwa-install.spec.ts`** cobrindo:
  - ausência de botão morto sem `beforeinstallprompt` e em modo já instalado;
  - disparo de `beforeinstallprompt` sintético exibe `"Instalar app"` no cabeçalho e rodapé (desktop + mobile `390×844`, `light`/`dark`, `PT-BR`/`EN`, 0 violações `axe`), clique chama `prompt()` e oculta o botão movendo o foco para `h1`;
  - iOS Safari exibe `"Instalar app"`, clique abre o diálogo `<dialog>` com 3 passos (0 violações `axe`, reflow mobile `390×844`) e fechar devolve o foco;
  - `<meta name="theme-color">` alterna entre `#fbf8f3` e `#231813` ao trocar o tema;
  - `GET /manifest.webmanifest` retorna `display: "minimal-ui"`, `maskable`, `screenshots` (`wide`/`narrow`) e `shortcuts` válidos.
- [ ] **Step 2: Rodar verificações finais (0 skips)**
  - Run: `npm --prefix web run e2e:check-phases && node web/scripts/check-provenance.ts && node web/scripts/check-budget.ts && CI=1 npx --prefix web playwright test -c web/e2e/playwright.config.ts web/e2e/specs/pwa-install.spec.ts web/e2e/specs/theme.spec.ts web/e2e/specs/focus.spec.ts --workers=2 && npm --prefix web run e2e:check-skips -- e2e-results/all.json`
- [ ] **Step 3: Commit atômico da Task 4.**
