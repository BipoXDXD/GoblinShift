// Foco visível e ordem do Tab (P9; WCAG 2.4.3, 2.4.7, 2.4.11 e 2.4.13 como referência do anel).
// Percorre cada tela só com Tab e, em cada parada, mede o anel desenhado de verdade.
import type { Page } from "@playwright/test";
import { parse, toGamut, wcagContrast } from "culori";

import { CSV_FILES } from "../fixtures/files";
import { BancadaPage } from "../pages/BancadaPage";
import { E2E } from "../support/env";
import { SCREENS } from "../support/screens";
import { expect, test, THEMES, useTheme } from "../support/test";

const MIN_RING_PX = 2;
const MIN_RING_CONTRAST = 3;
// Teto de paradas por tela, só para pegar armadilha de foco: a maior é o Histórico com uma página
// cheia (25 linhas com o link da execução e o "Reutilizar parâmetros", mais filtros e moldura).
const MAX_TAB_STOPS = 100;
const FOOTER_TAB_ORDER = [
  "Termos de Uso",
  "Aviso de Privacidade",
  "Acessibilidade",
  "Créditos",
  "Estado do serviço",
];
// O bloco de execuções recentes da Oficina, que muda com a conta: com execuções, os links delas;
// sem nenhuma, o "Primeira vez?" com o arquivo de exemplo.
const RECENT_RUN_STOP =
  /, criada em |^Ver o histórico completo$|^Teste com um arquivo de exemplo\.$/;

/** O que o navegador desenhou para o elemento focado, lido no próprio navegador. */
interface FocusStop {
  readonly name: string;
  readonly ring: { style: string; widthPx: number; color: string } | null;
  readonly background: string;
  readonly inViewport: boolean;
  readonly obscured: boolean;
  readonly filePicker: boolean;
}

// Mapeia para sRGB pelo algoritmo do CSS Color 4 (via OKLCH), como o navegador pinta.
const toRgb = toGamut("rgb", "oklch");

function contrast(foreground: string, background: string): number {
  const fg = parse(foreground);
  const bg = parse(background);
  if (fg === undefined || bg === undefined) {
    throw new Error(`cor ilegível: ${foreground} sobre ${background}`);
  }
  return wcagContrast(toRgb(fg), toRgb(bg));
}

for (const theme of THEMES) {
  for (const screen of SCREENS) {
    test(`${screen.name}, tema ${theme}: todo foco por Tab tem anel de 2 px e 3:1, à vista @keyboard @fake-api`, async ({
      page,
      fakeApi,
    }) => {
      await useTheme(page, theme);
      await screen.open(page, fakeApi);

      const stops = await tabThrough(page);
      expect(stops.length, "a tela tem algo focável por Tab").toBeGreaterThan(0);
      const missing = stops.filter((stop) => stop.ring === null);
      expect(
        missing.filter(({ filePicker }) => !filePicker).map(({ name }) => name),
        "[sabotage:focus-ring-missing]",
      ).toEqual([]);
      expect(
        missing.filter(({ filePicker }) => filePicker).map(({ name }) => name),
        "[sabotage:focus-file-picker]",
      ).toEqual([]);
      const rings = stops.flatMap(({ ring, name, background }) =>
        ring === null ? [] : [{ ...ring, name, background }],
      );
      expect(
        rings.filter(({ widthPx }) => widthPx < MIN_RING_PX).map(({ name }) => name),
        "[sabotage:focus-ring-width]",
      ).toEqual([]);
      expect(
        rings
          .filter(({ color, background }) => contrast(color, background) < MIN_RING_CONTRAST)
          .map(({ name }) => name),
        "[sabotage:focus-ring-contrast]",
      ).toEqual([]);
      const problems = stops.flatMap((stop) => ringProblems(stop));
      expect(problems).toEqual([]);
    });
  }
}

test("Oficina: o Tab segue a leitura, do pular para o conteúdo aos cartões @keyboard", async ({
  page,
}) => {
  await page.goto("/");
  // A tela é um chunk lazy: o Tab só começa com ela pintada, senão percorre a moldura vazia.
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  const stops = (await tabThrough(page)).map((stop) => stop.name);
  // A conta real acumula as execuções das outras specs, e a API falsa começa sem nenhuma: na
  // remota, o bloco das recentes sai dos dois lados da comparação.
  const comparable = (names: readonly string[]): readonly string[] =>
    E2E.remote ? names.filter((name) => !RECENT_RUN_STOP.test(name)) : names;
  expect(comparable(stops)).toEqual(
    comparable([
      "Pular para o conteúdo",
      "GoblinShift",
      "Histórico",
      "Acesso",
      "Tema Sistema",
      "PT — Português (Brasil)",
      "EN — English",
      // O primeiro uso vem antes do palco na ordem do DOM (HomePage): a um clique no celular.
      "Testar com um exemplo",
      "ou escolha uma receita",
      "Usar a API com chave",
      // O seletor do elenco do palco 3D (ADR 038); sem GPU, como no CI, a cena não monta e o palco
      // e os botões Girar e Pose inicial não entram no Tab.
      "Rúbia",
      "Fagulha",
      "Ferrugem",
      "Jade",
      "Lua",
      "Nyx",
      "Ocultar guia",
      "Abrir a Bancada da CSV Janitor",
      "Testar exemplo de CSV Janitor",
      "Abrir a Bancada da Image Forge",
      "Testar exemplo de Image Forge",
      "Abrir a Bancada da Downloads Detox",
      "Testar exemplo de Downloads Detox",
      "Abrir a Bancada da PDF Press",
      "Testar exemplo de PDF Press",
      "Abrir a Bancada da Media Mill",
      "Testar exemplo de Media Mill",
      // O "Primeira vez?" das execuções recentes, que a API falsa começa vazias.
      "Teste com um arquivo de exemplo.",
      // O rodapé vem depois de todo o conteúdo.
      ...FOOTER_TAB_ORDER,
    ]),
  );
});

test("Bancada: arquivos → lista → parâmetros → Executar, e o foco segue o item movido @keyboard", async ({
  page,
}) => {
  const bancada = new BancadaPage(page);
  await bancada.open("csv-janitor");
  await bancada.addFiles(CSV_FILES);
  const [first, second] = CSV_FILES;

  const names = (await tabThrough(page)).map((stop) => stop.name);
  const order = [
    "Pular para o conteúdo",
    "Oficina",
    "Escolher arquivos",
    "Escolher pasta",
    // Em cada item, a leitura: nome e ações do arquivo, depois os botões de ordem.
    `Remover ${first.name}`,
    `Mover para cima ${first.name}`,
    `Mover para baixo ${first.name}`,
    `Remover ${second.name}`,
    `Mover para cima ${second.name}`,
    `Mover para baixo ${second.name}`,
    "Delimitador dos arquivos de entrada",
    "Executar",
  ];
  const positions = order.map((name) => names.indexOf(name));
  expect(positions, `paradas: ${names.join(" | ")}`).not.toContain(-1);
  expect(positions, "[sabotage:run-tab-order]").toEqual([...positions].sort((a, b) => a - b));
  // Executar fecha o conteúdo; depois dele, só os links do rodapé.
  const expectedEnd = ["Executar", ...FOOTER_TAB_ORDER];
  expect(names.slice(-expectedEnd.length), "[sabotage:run-tab-order]").toEqual(expectedEnd);

  // Mover por teclado: o foco fica no botão do item movido, agora na posição 1.
  await page.getByRole("button", { name: `Mover para cima ${second.name}` }).focus();
  await page.keyboard.press("Enter");
  expect(await bancada.order()).toEqual([second.name, first.name]);
  await expect(page.getByRole("button", { name: `Mover para cima ${second.name}` })).toBeFocused();
});

test("Bancada: Enviar de novo por teclado leva o foco ao Remover do item @keyboard", async ({
  page,
}) => {
  const [file] = CSV_FILES;
  // O primeiro envio do conteúdo cai na rede; o de novo segue para a API.
  await page.route("**/api/v1/uploads/*/content", (route) => route.abort(), { times: 1 });
  const bancada = new BancadaPage(page);
  await bancada.open("csv-janitor");

  await page.getByLabel("Escolher arquivos").setInputFiles([file]);
  const retry = page.getByRole("button", { name: `Enviar de novo ${file.name}` });
  await retry.focus();
  await page.keyboard.press("Enter");

  // O botão some com o novo envio; sem levar o foco adiante, ele cairia no <body> (WCAG 2.4.3).
  await expect(retry).toBeHidden();
  await expect(page.getByRole("button", { name: `Remover ${file.name}` })).toBeFocused();
});

/**
 * Todas as paradas de Tab da página, do primeiro focável ao último, medidas no navegador.
 *
 * A troca de rota põe o foco no h1 (FocusHeading), no meio da página. Por isso o Tab primeiro
 * avança até sair da página (o foco volta ao body) e só então percorre a volta inteira, que
 * começa no primeiro focável e termina quando o foco sai da página de novo.
 */
async function tabThrough(page: Page): Promise<FocusStop[]> {
  await tabUntilFocusLeavesPage(page, () => Promise.resolve());
  const stops: FocusStop[] = [];
  await tabUntilFocusLeavesPage(page, async () => {
    stops.push(await readStop(page));
  });
  return stops;
}

async function tabUntilFocusLeavesPage(page: Page, onStop: () => Promise<void>): Promise<void> {
  for (let index = 0; index < MAX_TAB_STOPS; index += 1) {
    await page.keyboard.press("Tab");
    if (await page.evaluate(() => document.activeElement === document.body)) {
      return;
    }
    await onStop();
  }
  throw new Error(`mais de ${String(MAX_TAB_STOPS)} paradas de Tab: armadilha de foco?`);
}

async function readStop(page: Page): Promise<FocusStop> {
  const device = page.viewportSize();
  if (device === null) {
    throw new Error("a spec não tem viewport para servir de régua");
  }
  const stop = await page.evaluate(readFocusStop, device.width);
  if (stop === null) {
    throw new Error("o foco saiu da página no meio da leitura");
  }
  return stop;
}

function ringProblems(stop: FocusStop): string[] {
  if (stop.ring === null) {
    return [`${stop.name}: sem anel de foco`];
  }
  const problems: string[] = [];
  if (stop.ring.style !== "solid") {
    problems.push(`${stop.name}: outline-style ${stop.ring.style}`);
  }
  if (stop.ring.widthPx < MIN_RING_PX) {
    problems.push(`${stop.name}: anel de ${String(stop.ring.widthPx)} px`);
  }
  const ratio = contrast(stop.ring.color, stop.background);
  if (ratio < MIN_RING_CONTRAST) {
    problems.push(`${stop.name}: anel com ${ratio.toFixed(2)}:1 sobre ${stop.background}`);
  }
  if (!stop.inViewport) {
    problems.push(`${stop.name}: fora da viewport`);
  }
  if (stop.obscured) {
    problems.push(`${stop.name}: coberto por outro elemento (2.4.11)`);
  }
  return problems;
}

/**
 * Roda no navegador, depois de qualquer transição do elemento terminar. O anel pode estar no próprio elemento ou num pseudo-elemento: o cartão da
 * Oficina desenha o anel no ::after do link, que cobre o cartão (base.css, .card-link).
 *
 * `deviceWidth` é a largura do aparelho, não o `innerWidth`: com `isMobile`, o Chromium alarga
 * o layout viewport até o conteúdo que estoura, e um foco além da largura do aparelho contaria
 * como à vista (a mesma régua do support/reflow.ts). Só faz diferença quando o foco roda com
 * `isMobile`, e hoje o projeto `mobile` não roda este spec (`grepInvert: /@keyboard/`).
 */
async function readFocusStop(deviceWidth: number): Promise<FocusStop | null> {
  const focused = document.activeElement;
  if (!(focused instanceof HTMLElement) || focused === document.body) {
    return null;
  }
  // Controle visualmente oculto (sr-only) não mostra o próprio anel: quem a pessoa vê é o label
  // que o contém, como o "Escolher arquivos" (base.css, .file-picker). Medir o input aprovaria um
  // anel de 1 px recortado; sem label visível, o anel não existe.
  const focusedRect = focused.getBoundingClientRect();
  const visuallyHidden = focusedRect.width <= 1 || focusedRect.height <= 1;
  const element = visuallyHidden ? (focused.closest("label") ?? focused) : focused;
  // O anel entra com transição (a classe `transition` inclui outline-color): mede o estado final.
  await Promise.all(element.getAnimations().map((animation) => animation.finished));
  const ringOf = (pseudo: string | null) => {
    if (element === focused && visuallyHidden) {
      return null;
    }
    const style = getComputedStyle(element, pseudo);
    const widthPx = Number.parseFloat(style.outlineWidth);
    return style.outlineStyle === "none" || widthPx === 0
      ? null
      : { style: style.outlineStyle, widthPx, color: style.outlineColor };
  };
  const ownRing = ringOf(null);
  const ring = ownRing ?? ringOf("::after") ?? ringOf("::before");
  // O anel fica do lado de fora (outline-offset), sobre o fundo de quem contém a caixa dele.
  const ringBox = ownRing === null ? (element.offsetParent ?? element) : element;
  let background = "rgb(255, 255, 255)";
  for (let node = ringBox.parentElement; node !== null; node = node.parentElement) {
    const color = getComputedStyle(node).backgroundColor;
    if (color !== "rgba(0, 0, 0, 0)" && color !== "transparent") {
      background = color;
      break;
    }
  }
  // WCAG 2.4.11 (mínimo AA): o foco não pode ficar inteiramente escondido. Inteiro à vista seria
  // pedir mais que o navegador faz: num textarea alto, o Chromium rola só até o cursor aparecer.
  const rect = element.getBoundingClientRect();
  const visible = {
    top: Math.max(rect.top, 0),
    bottom: Math.min(rect.bottom, window.innerHeight),
    left: Math.max(rect.left, 0),
    right: Math.min(rect.right, deviceWidth),
  };
  const inViewport = visible.bottom > visible.top && visible.right > visible.left;
  const hit = document.elementFromPoint(
    (visible.left + visible.right) / 2,
    (visible.top + visible.bottom) / 2,
  );
  const obscured = hit !== null && !element.contains(hit) && !hit.contains(element);
  // Aproximação do nome acessível que basta aqui: aria-label, o label do campo ou o texto dos
  // filhos separado por espaço (o resumo "Tema" + "Sistema" vira "Tema Sistema").
  const label = "labels" in focused ? (focused.labels as NodeListOf<HTMLLabelElement>)[0] : null;
  const childText = Array.from(focused.childNodes, (child) => child.textContent ?? "").join(" ");
  const name = (focused.getAttribute("aria-label") ?? label?.textContent ?? childText)
    .replace(/\s+/g, " ")
    .trim();
  return {
    name,
    ring,
    background,
    inViewport,
    obscured,
    filePicker: element.matches(".file-picker"),
  };
}
