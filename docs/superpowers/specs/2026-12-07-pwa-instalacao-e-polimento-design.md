# Design — Instalação PWA, Rich Install UI & Polimento de App (Abordagem 1)

- **Data:** 2026-12-07
- **Estado:** Aprovado pelo dono (preservando integralmente o layout e design system atuais do website no app PWA)
- **Base:** `main` (`65bb775da4cbc4015a0aa173d6365b7079aee9c8`)
- **ADR preservado:** [ADR 064](../../adr/064-service-worker-so-para-compartilhar-e-avisar.md) (`display: "minimal-ui"` e service worker fino sem cache de páginas/dados privados)

## 1. Intenção, Metas, Não-Metas e Anti-Metas

- **Por quê:** O GoblinShift já possui `manifest.webmanifest`, ícones base, `share_target` e `/sw.js` (ADR 064), mas não oferece descoberta na interface (`beforeinstallprompt` / orientação iOS Safari), nem os ativos e metadados modernos de instalação (ícone `maskable`, Rich Install UI com `screenshots`, `shortcuts` no ícone instalado e `<meta name="theme-color">` dinâmico claro/escuro).
- **Metas:**
  1. Oferecer instalação guiada em 1 clique no Chrome/Edge/Android (`beforeinstallprompt`) e instrução acessível em `<dialog>` nativo no iOS Safari, com botão discreto `"Instalar app"` / `"Install app"` no cabeçalho e no rodapé que só aparece quando instalável e desaparece automaticamente quando já aberto como app instalado.
  2. Elevar o [manifest.webmanifest](../../../web/public/manifest.webmanifest) com ícone `maskable` `512×512`, `screenshots` (`wide` e `narrow`) para Rich Install UI e `shortcuts` para as receitas principais e Histórico, tudo 100% dentro de `PROVENANCE.json` e sem arte restrita (`jade`/`fagulha`).
  3. Sincronizar `<meta name="theme-color">` com o tema ativo (`#fbf8f3` claro / `#231813` escuro) antes da primeira pintura (`theme-init.js`) e em tempo real (`useTheme.ts`), mais meta tags `apple-mobile-web-app-*` no `web/index.html`.
- **Não-metas:** Alterar `display: "minimal-ui"` para `standalone`, adicionar Workbox/`vite-plugin-pwa`, cachear páginas/assets/respostas da API no `sw.ts`, alterar `docker/nginx/templates/default.conf.template` (que já serve `^/[^/]+\.(?:png|jpg|ico|svg)$`, `/manifest.webmanifest` e `/sw.js`), ou exibir banners automáticos/modais intrusivos no carregamento da página.
- **Anti-metas (falha mesmo se tecnicamente funcionar):**
  - Exibir botão `"Instalar app"` morto em navegadores que não suportam instalação (Firefox desktop, Safari macOS sem suporte) ou quando já aberto como app instalado.
  - Perder foco para `document.body` ao instalar ou ao fechar o diálogo iOS (WCAG 2.4.3).
  - Quebrar `scripts/check-provenance.ts`, `scripts/brand-icons.test.ts`, `scripts/check-budget.ts`, `share/manifest.test.ts`, `theme/themeInit.test.ts`, `e2e/specs/focus.spec.ts` ou incluir `jade`/`fagulha` nas imagens em `web/public/`.
  - Violação de CSP (`script-src 'self'`, sem inline scripts) ou regressão WCAG 2.2 AA (`light`/`dark`, `PT-BR`/`EN`, desktop + mobile `390×844`).

## 2. Abordagens Consideradas e Decisão

1. **Abordagem 1 — Instalação Guiada + Polimento PWA Completo preservando ADR 064 (ESCOLHIDA):**
   - CTA discreto `"Instalar app"` no cabeçalho + rodapé quando instalável, diálogo acessível para iOS Safari, `maskable` 512×512, `screenshots` `wide`/`narrow` (Rich Install UI), `shortcuts`, `<meta name="theme-color">` sincronizado com claro/escuro e meta tags iOS, mantendo `display: "minimal-ui"` e SW fino sem cache de dados/páginas.
   - *Por quê:* entrega a melhor experiência real para o usuário (instalação em 1 clique, modal rico, atalhos, barra harmônica, zero risco de beco sem saída no OAuth e deploy imediato na próxima navegação).
2. **Abordagem 2 — `display: "standalone"` + página offline estática:** rejeitada por exigir revisão do ADR 064, dificultar o retorno no fluxo OAuth sem botão Voltar do browser e não agregar processamento offline (o processamento roda sob gVisor no servidor).
3. **Abordagem 3 — Enxuta sem `maskable` nem `screenshots`:** rejeitada por abrir mão do Rich Install UI e do recorte adaptativo seguro no Android.

## 3. Arquitetura e Especificação Técnica

### 3.1 Hook & Estado de Instalação (`web/src/pwa/useInstallPrompt.ts`)
- Tipos estritos (`strict: true`, `type-coverage 100%`, zero `any`), incluindo interface `BeforeInstallPromptEvent extends Event` com `readonly platforms: readonly string[]`, `readonly userChoice: Promise<{ readonly outcome: "accepted" | "dismissed" }>` e `prompt(): Promise<void>`.
- Detecção pura e testável (com injeção opcional de `window`/`navigator` para testes unitários sem flakiness):
  - `isInstalledMode(win)`: `matchMedia("(display-mode: minimal-ui)").matches || matchMedia("(display-mode: standalone)").matches || (win.navigator as { standalone?: boolean }).standalone === true`. Observa eventos `change` nas duas `MediaQueryList`.
  - `isIosSafari(nav)`: detecta iPhone/iPad/iPod (incluindo iPadOS `platform === "MacIntel" && maxTouchPoints > 1`) usando Safari real (exclui `CriOS`, `FxiOS`, `EdgiOS`, `OPiOS`).
- Estados expostos por `useInstallPrompt()`:
  - `mode: "prompt" | "ios" | "installed" | "unavailable"`
  - `installing: boolean` (impede duplo disparo concorrente enquanto o prompt nativo está aberto)
  - `iosDialogOpen: boolean`
  - `triggerInstall(): Promise<void>`:
    - Em `mode === "prompt"`: chama `deferredPrompt.prompt()`, aguarda `userChoice`, limpa `deferredPrompt` (`prompt()` só pode ser chamado uma vez por evento) e, se `"accepted"`, transiciona para `"installed"` chamando `onInstalled?.()`.
    - Em `mode === "ios"`: abre o diálogo de instruções iOS (`setIosDialogOpen(true)`).
  - `closeIosDialog(): void`: fecha o diálogo iOS.
- Escuta `beforeinstallprompt` (`event.preventDefault()`, armazena o evento) e `appinstalled` (limpa o evento, transiciona para `"installed"`, aciona `onInstalled?.()`).

### 3.2 UI de Instalação (`web/src/pwa/InstallAppButton.tsx`, `web/src/pwa/InstallIosDialog.tsx`, `web/src/app/Layout.tsx`)
Referências Mobbin consultadas: [Spellbook](https://mobbin.com/screens/f57b9d94-05cd-453a-8745-b762f09cf96c?utm_source=antigravity&utm_medium=ai-assistant&utm_source_platform=mcp), [Matter](https://mobbin.com/screens/d57b5a1c-f275-42bf-8a0c-4512b2226229?utm_source=antigravity&utm_medium=ai-assistant&utm_source_platform=mcp) e [Maze](https://mobbin.com/screens/e0f060c9-42ee-4952-ab9e-d616346ef379?utm_source=antigravity&utm_medium=ai-assistant&utm_source_platform=mcp) — ação discreta + diálogo limpo de passos numerados.
- **Cabeçalho (`Layout.tsx`):** quando `mode === "prompt" || mode === "ios"`, renderiza `<InstallAppButton placement="header" ... />` (`<Button type="button" variant="secondary" size="sm">` ou botão compacto com `min-h-11`, ícone `Download` de `lucide-react` com `aria-hidden="true"`, rótulo `"Instalar app"` / `"Install app"`), posicionado ao lado dos controles do cabeçalho com `flex-wrap` preservando reflow em `390×844`.
- **Rodapé (`Layout.tsx`):** quando `mode === "prompt" || mode === "ios"`, renderiza `<InstallAppButton placement="footer" ... />` com estilo de item do rodapé (`min-h-11`, alinhado aos links legais/status).
- **Gestão de foco (WCAG 2.4.3):** se o botão do cabeçalho/rodapé estiver com foco quando o app for instalado (`onInstalled`) e os botões saírem do DOM, chamar `focusScreenTitle()` (já existente em `Layout.tsx:141`) para evitar queda de foco para `document.body`.
- **Diálogo iOS (`InstallIosDialog.tsx`):** `<dialog>` modal nativo seguindo exatamente `ConfirmDialog.tsx` (`showModal()`, Esc fecha, `aria-labelledby`/`aria-describedby`, devolução nativa de foco para o botão que abriu), exibindo 3 passos curtos numerados em `<ol>`:
  1. Toque no botão **Compartilhar** na barra do Safari;
  2. Escolha **Adicionar à Tela de Início**;
  3. Toque em **Adicionar** para abrir o GoblinShift como app.
  Com botão único `"Entendi"` / `"Got it"` (`min-h-11`, `data-initial-focus`).
- **i18n PT-BR/EN:** novo bloco `pwa` em `web/src/text.ts` e `web/src/i18n/en.ts`, consumido via `useLocale()` para troca ao vivo.

### 3.3 Tema Dinâmico (`<meta name="theme-color">`) & Meta Tags iOS
- **`web/index.html`:**
  - Adicionar `<meta name="theme-color" content="#231813" />` (valor inicial escuro, atualizado sincronamente antes da primeira pintura por `theme-init.js`).
  - Adicionar `<meta name="mobile-web-app-capable" content="yes" />`, `<meta name="apple-mobile-web-app-capable" content="yes" />`, `<meta name="apple-mobile-web-app-title" content="GoblinShift" />` e `<meta name="apple-mobile-web-app-status-bar-style" content="default" />`.
- **`web/public/theme-init.js` + `web/src/theme/theme.ts` + `web/src/theme/useTheme.ts`:**
  - `THEME_COLORS = { light: "#fbf8f3", dark: "#231813" } as const` (cores exatas de `--surface` claro e escuro em `tokens.css`).
  - Ambos (`theme-init.js` na carga inicial e `useTheme.ts` ao aplicar/alternar tema) atualizam `document.querySelector('meta[name="theme-color"]')?.setAttribute("content", THEME_COLORS[resolved])`.
  - Atualizar `web/src/theme/themeInit.test.ts` e `web/src/theme/ThemeSwitcher.test.tsx` / `useTheme` para garantir a sincronização.

### 3.4 Manifest Rico & Ativos em `web/public/` + Proveniência (`PROVENANCE.json`)
- **`web/public/icon-maskable-512.png` (`512×512`, PNG):** gerado a partir do escudo da Rúbia (`public/icon-512.png` / `logo-a1-escudo`) com margem de segurança maskable (~68% do lado dentro da zona segura de 80%) sobre fundo `#231813`, paleta otimizada, registrado em `web/src/assets/art/PROVENANCE.json` (`derived_from: "logo-a1-escudo"`).
- **`web/public/pwa-wide.png` (`1280×800`, PNG) e `web/public/pwa-narrow.png` (`400×800`, PNG):** capturas da interface limpa da vitrine (derivadas de `oficina.png` — sem `jade`/`fagulha` — e `bancada-celular.png` — sem `jade`/`fagulha`), otimizadas e registradas em `web/src/assets/art/PROVENANCE.json` (respeitando `docs/art/LICENSE-ART.md` e `scripts/check-provenance.ts`).
- **`web/public/manifest.webmanifest`:**
  - `icons`: incluir `purpose: "any"` nos PNGs existentes (`192x192`, `512x512`) e adicionar `{ "src": "/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable" }`.
  - `screenshots`: declarar `pwa-wide.png` (`1280x800`, `form_factor: "wide"`) e `pwa-narrow.png` (`400x800`, `form_factor: "narrow"`).
  - `shortcuts`: 4 atalhos (`Image Forge` `/bancada/image-forge`, `PDF Press` `/bancada/pdf-press`, `Media Mill` `/bancada/media-mill`, `Histórico` `/historico`) usando `/icon-192.png` (`192x192`).
  - Manter `display: "minimal-ui"`, `id: "/"`, `start_url: "/"`, `scope: "/"` e `share_target` intactos.
- **Testes de contrato atualizados:** `web/scripts/brand-icons.test.ts` (validar `any` + `maskable`, dimensões reais de `pwa-wide.png` e `pwa-narrow.png`, e `shortcuts`), `web/scripts/check-provenance.test.ts` e `web/src/share/manifest.test.ts`.

## 4. Verificação, Revisões & Critérios de Entrega

- **PR único focado (`feat/pwa-instalacao`):**
  - Local: `npm --prefix web run format:check`, `typecheck`, `lint`, `type-coverage` (`100%`), `knip`, `test` (Vitest incluindo novos testes de `useInstallPrompt`, `InstallAppButton`, `InstallIosDialog`, `themeInit`, `brand-icons` e `manifest`), `build`, `node web/scripts/check-budget.ts`, `node web/scripts/check-provenance.ts`, `e2e:check-phases`, e Playwright E2E (`pwa-install.spec.ts` cobrindo `beforeinstallprompt`, diálogo iOS, modo já instalado, `theme-color` claro/escuro, desktop + mobile `390×844`, `PT-BR`/`EN`, `axe` 0 violações + `focus.spec.ts` + `theme.spec.ts`).
  - Gate pré-merge: 3 revisões independentes `Hydrogen High` (`code`, `design` + WCAG 2.2 AA, `security` cobrindo CSP/`theme-init.js`/manifest/proveniência), `24/24` checks de CI verdes com `0` skips verificados nos logs, deploy na VPS (`ssh stillon`) fora da janela de backup (`goblinshift-pg-backup.service = inactive`) e jornadas pós-release verdes.
