// Protege o efeito que o jsdom não observa: o navegador entregar um arquivo salvo depois do
// clique real. A API falsa segue o contrato completo; Blob, URL, link e download são reais.
import { mkdir, readFile } from "node:fs/promises";
import { dirname, isAbsolute, relative, sep } from "node:path";
import { fileURLToPath } from "node:url";

import { ACCOUNT_EXPORT_FIXTURE } from "../fixtures/accountExport";
import { AcessoPage } from "../pages/AcessoPage";
import { expect, test } from "../support/test";

test.use({ auth: "none" });

test(
  "baixar os dados entrega um arquivo JSON completo e sem segredos @fake-api",
  async ({ page, fakeApi, apiKey }, testInfo) => {
    await fakeApi.signIn();
    const acesso = new AcessoPage(page);
    await acesso.open();
    const downloadButton = acesso
      .section("Seus dados")
      .getByRole("button", { name: "Baixar meus dados (JSON)", exact: true });
    await expect(downloadButton).toBeVisible();

    // Registrar antes do clique evita perder o evento. Não substituir APIs do navegador: revogar
    // a URL cedo demais, deixar de clicar no link ou entregar um Blob vazio deve falhar aqui.
    const downloading = page.waitForEvent("download");
    await downloadButton.click();
    const download = await downloading;
    expect(download.suggestedFilename()).toBe("goblinshift-conta.json");

    // outputPath é exclusivo do caso/projeto. O arquivo fica na cópia do projeto, sem downloads
    // na home ou temporários externos; desktop e mobile não disputam o mesmo destino.
    const savedPath = testInfo.outputPath("account-export", "goblinshift-conta.json");
    const projectRoot = fileURLToPath(new URL("../../../", import.meta.url));
    const insideProject = relative(projectRoot, savedPath);
    expect(isAbsolute(insideProject)).toBe(false);
    expect(insideProject === ".." || insideProject.startsWith(`..${sep}`)).toBe(false);
    await mkdir(dirname(savedPath), { recursive: true });
    await download.saveAs(savedPath);
    expect(await download.failure()).toBeNull();

    const contents = await readFile(savedPath, "utf8");
    const exported: unknown = JSON.parse(contents);
    expect(exported).toEqual(ACCOUNT_EXPORT_FIXTURE);
    expect(Object.keys(exported as Record<string, unknown>).sort()).toEqual([
      "account",
      "api_keys",
      "generated_at",
      "limits",
      "presets",
      "runs",
      "security_events",
      "sessions",
      "terms",
      "usage",
    ]);
    // É a credencial canário realmente usada pela API falsa, não uma string avulsa que nunca
    // entrou no estado. Asserção booleana evita imprimir o valor em uma eventual falha.
    expect(apiKey.length > 0).toBe(true);
    expect(
      contents.includes(apiKey),
      "a exportação não inclui a credencial de autenticação",
    ).toBe(false);
    await expect(downloadButton).not.toHaveAttribute("aria-busy", "true");
  },
);
