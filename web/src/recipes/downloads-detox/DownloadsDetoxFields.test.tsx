import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { axeViolations } from "../../test/axe";
import { TEXT } from "../../text";
import type { RecipeDraft } from "../types";
import { DownloadsDetoxFields } from "./DownloadsDetoxFields";
import type { DownloadsDetoxSettings } from "./schema";

const SETTINGS: DownloadsDetoxSettings = {
  defaults: {
    deduplicate: true,
    group_by: "kind",
    name_mode: "preserve",
    name_prefix: "foto",
    name_case: "preserve",
    name_template: "",
  },
  limits: { maxPrefixChars: 20, maxTemplateChars: 80 },
};

function setup(errors: ReadonlyMap<string, string> = new Map()) {
  const onDraftChange = vi.fn<(draft: RecipeDraft<"downloads-detox">) => void>();
  const user = userEvent.setup();
  render(
    <DownloadsDetoxFields
      settings={SETTINGS}
      errors={errors}
      onDraftChange={onDraftChange}
      inputs={[]}
    />,
  );
  const lastDraft = (): RecipeDraft<"downloads-detox"> => {
    const draft = onDraftChange.mock.lastCall?.[0];
    if (draft === undefined) {
      throw new Error("onDraftChange não foi chamado");
    }
    return draft;
  };
  return { user, lastDraft };
}

const prefix = () => screen.queryByRole("textbox", { name: "Prefixo da numeração" });
const nameMode = () => screen.getByRole("combobox", { name: "Nomes dos arquivos" });
const nameCase = () => screen.getByRole("combobox", { name: "Padronização dos nomes" });
const nameTemplate = () => screen.getByRole("textbox", { name: "Modelo de nome personalizado" });

describe("DownloadsDetoxFields", () => {
  it("a opção por tipo cita documentos", () => {
    setup();

    const option = screen.getByRole("option", { name: TEXT.downloadsDetox.groupByOptions.kind });
    expect(option).toHaveTextContent("documentos");
  });

  it("descreve as pastas com os tipos aceitos", () => {
    setup();

    expect(
      screen.getByRole("combobox", { name: "Organização em pastas" }),
    ).toHaveAccessibleDescription(TEXT.downloadsDetox.acceptedHint);
    expect(TEXT.downloadsDetox.acceptedHint).toMatch(/PDF/);
  });

  it("mostra os defaults do catálogo, sem o prefixo enquanto os nomes são preservados", () => {
    setup();

    expect(screen.getByRole("checkbox", { name: "Remover arquivos repetidos" })).toBeChecked();
    expect(screen.getByRole("combobox", { name: "Organização em pastas" })).toHaveValue("kind");
    expect(nameMode()).toHaveValue("preserve");
    expect(prefix()).toBeNull();
  });

  it("numerar mostra o prefixo com o default e o máximo do catálogo", async () => {
    const { user, lastDraft } = setup();

    await user.selectOptions(nameMode(), "indexed");

    expect(prefix()).toHaveValue("foto");
    expect(prefix()).toHaveAccessibleDescription(/Até 20 caracteres\./);
    expect(lastDraft()).toEqual({
      ok: true,
      command: {
        recipe_id: "downloads-detox",
        recipe_version: 3,
        parameters: {
          deduplicate: true,
          group_by: "kind",
          name_mode: "indexed",
          name_prefix: "foto",
          name_case: "preserve",
          name_template: null,
        },
      },
    });
    expect(nameTemplate()).toBeDisabled();
    expect(nameTemplate()).toHaveAccessibleDescription(
      /Disponível apenas quando Nomes dos arquivos está em Manter os nomes originais\./,
    );
  });

  it("name_case slug e name_template vão no comando quando preserve", async () => {
    const { user, lastDraft } = setup();
    expect(nameTemplate()).toBeEnabled();
    expect(nameTemplate()).toHaveAccessibleDescription(/\{index\}, \{name\} e \{kind\}/);

    await user.selectOptions(nameCase(), "slug");
    await user.click(nameTemplate());
    await user.paste("{kind}-{index}-{name}");

    expect(lastDraft()).toEqual({
      ok: true,
      command: {
        recipe_id: "downloads-detox",
        recipe_version: 3,
        parameters: {
          deduplicate: true,
          group_by: "kind",
          name_mode: "preserve",
          name_case: "slug",
          name_template: "{kind}-{index}-{name}",
        },
      },
    });
  });

  it("voltar a preservar os nomes tira o prefixo do comando", async () => {
    const { user, lastDraft } = setup();
    await user.selectOptions(nameMode(), "indexed");
    const field = prefix();
    if (field === null) {
      throw new Error("prefixo ausente");
    }
    await user.clear(field);

    await user.selectOptions(nameMode(), "preserve");
    await user.click(screen.getByRole("checkbox", { name: "Remover arquivos repetidos" }));

    expect(lastDraft()).toMatchObject({
      ok: true,
      command: { parameters: { deduplicate: false, group_by: "kind", name_mode: "preserve" } },
    });
  });

  it("prefixo inválido entrega o erro do campo", async () => {
    const { user, lastDraft } = setup();
    await user.selectOptions(nameMode(), "indexed");
    const field = prefix();
    if (field === null) {
      throw new Error("prefixo ausente");
    }

    await user.clear(field);
    await user.type(field, ".oculto");

    expect(lastDraft()).toEqual({
      ok: false,
      issues: [
        {
          fieldId: "downloads-detox-name_prefix",
          label: "Prefixo da numeração",
          message: "O prefixo não pode começar com ponto.",
        },
      ],
    });
  });

  it("mostra o erro recebido no campo certo", () => {
    setup(new Map([["downloads-detox-group_by", "Opção recusada."]]));

    expect(
      screen.getByRole("combobox", { name: "Organização em pastas" }),
    ).toHaveAccessibleDescription(/Erro: Opção recusada\./);
  });

  it("não tem violações do axe", async () => {
    const { user } = setup(new Map([["downloads-detox-name_prefix", "Prefixo recusado."]]));
    await user.selectOptions(nameMode(), "indexed");

    expect(await axeViolations(document.body)).toEqual([]);
  });
});
