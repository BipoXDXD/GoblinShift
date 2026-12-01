// Exercita o auxiliar com DOM real, sem carregar a aplicação, WebGL ou modelos 3D.
import { stripVTControlCharacters } from "node:util";

import { INTRO_LIMIT_MS, SCENE_READY_MS, sceneHost, waitSceneStill } from "../support/oficina3d";
import { expect, test } from "../support/test";

const SCENE_IN_INTRO = '<main data-oficina-3d="pronto"><div data-movimento="entrada"></div></main>';

test("a prontidão operacional espera a cena parar depois do prazo da entrada", async ({ page }) => {
  test.setTimeout(SCENE_READY_MS + 5_000);
  await page.setContent(SCENE_IN_INTRO);
  const startedAt = await page.evaluate((delayMs) => {
    const host = document.querySelector<HTMLElement>("[data-movimento]");
    if (host === null) throw new Error("palco sintético ausente");
    window.setTimeout(() => {
      host.dataset["movimento"] = "parado";
    }, delayMs);
    return performance.now();
  }, INTRO_LIMIT_MS + 1_000);

  await waitSceneStill(page);

  const elapsed = await page.evaluate((start) => performance.now() - start, startedAt);
  expect(elapsed).toBeGreaterThan(INTRO_LIMIT_MS);
  await expect(sceneHost(page)).toHaveAttribute("data-movimento", "parado");
});

test("a prontidão operacional rejeita a cena que continua na entrada", async ({ page }) => {
  // O helper precisa encerrar pelo próprio prazo, antes do teto deste teste.
  test.setTimeout(SCENE_READY_MS + 10_000);
  await page.setContent(SCENE_IN_INTRO);

  const failure = await waitSceneStill(page).then(
    () => null,
    (reason: unknown) => reason,
  );
  expect(failure).toBeInstanceOf(Error);
  if (!(failure instanceof Error))
    throw new Error("o helper deveria rejeitar a entrada persistente");
  const message = stripVTControlCharacters(failure.message);
  expect(message).toContain("toHaveAttribute(expected) failed");
  expect(message).toContain("data-movimento");
  expect(message).toContain('Expected: "parado"');
  expect(message).toContain('Received: "entrada"');
  await expect(sceneHost(page)).toHaveAttribute("data-movimento", "entrada");
});
