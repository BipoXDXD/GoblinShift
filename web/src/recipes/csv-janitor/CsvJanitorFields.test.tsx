import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { TEXT } from "../../text";
import { axeViolations } from "../../test/axe";
import type { RecipeDraft } from "../types";
import { CsvJanitorFields } from "./CsvJanitorFields";
import type { CsvJanitorSettings } from "./settings";

const MAX_FILTERS = 3;

const SETTINGS: CsvJanitorSettings = {
  defaults: {
    input_delimiter: ";",
    input_encoding: "utf-8",
    output_delimiter: ",",
    output_bom: false,
    trim_columns: "",
    collapse_whitespace_columns: "",
    case_rules: [],
    filters: [],
    deduplicate_by: "",
    deduplicate_normalized: false,
    output_columns: "",
    formula_guard: "none",
    sort_by: [],
    rename_columns: [],
    drop_empty_columns: false,
    fill_short_rows: false,
  },
  limits: { maxColumns: 100, maxFilters: MAX_FILTERS, maxSortKeys: 3 },
};

function setup(errors: ReadonlyMap<string, string> = new Map()) {
  const onDraftChange = vi.fn<(draft: RecipeDraft<"csv-janitor">) => void>();
  const user = userEvent.setup();
  render(
    <CsvJanitorFields
      settings={SETTINGS}
      errors={errors}
      onDraftChange={onDraftChange}
      inputs={[]}
    />,
  );
  const lastDraft = (): RecipeDraft<"csv-janitor"> => {
    const draft = onDraftChange.mock.lastCall?.[0];
    if (draft === undefined) {
      throw new Error("onDraftChange não foi chamado");
    }
    return draft;
  };
  return { user, onDraftChange, lastDraft };
}

function parametersOf(draft: RecipeDraft<"csv-janitor">) {
  if (!draft.ok) {
    throw new Error("rascunho inválido");
  }
  return draft.command.parameters;
}

describe("CsvJanitorFields", () => {
  it("mostra os defaults do catálogo", () => {
    setup();

    expect(
      screen.getByRole("combobox", { name: "Delimitador dos arquivos de entrada" }),
    ).toHaveValue(";");
    expect(
      screen.getByRole("combobox", { name: "Células que parecem fórmulas de planilha" }),
    ).toHaveValue("none");
  });

  it("cada mudança entrega o comando atualizado", async () => {
    const { user, lastDraft } = setup();

    await user.selectOptions(
      screen.getByRole("combobox", { name: "Delimitador dos arquivos de saída" }),
      ";",
    );
    await user.type(screen.getByRole("textbox", { name: "Colunas finais, na ordem" }), "b{Enter}a");

    const parameters = parametersOf(lastDraft());
    expect(parameters.output_delimiter).toBe(";");
    expect(parameters.output_columns).toEqual(["b", "a"]);
  });

  it("o select de codificação tem as três opções com rótulo e a dica", () => {
    setup();

    const select = screen.getByRole("combobox", { name: TEXT.csvJanitor.inputEncoding });
    expect(select).toHaveAccessibleDescription(TEXT.csvJanitor.inputEncodingHint);
    expect(Array.from(select.querySelectorAll("option"), (option) => option.textContent)).toEqual([
      "UTF-8 (padrão)",
      "Windows-1252 (Excel no Windows)",
      "Latin-1 (ISO-8859-1)",
    ]);
  });

  it("codificação, BOM e colapso vão para o comando", async () => {
    const { user, lastDraft } = setup();

    await user.selectOptions(
      screen.getByRole("combobox", { name: TEXT.csvJanitor.inputEncoding }),
      "latin-1",
    );
    await user.click(screen.getByRole("checkbox", { name: TEXT.csvJanitor.outputBom }));
    await user.type(
      screen.getByRole("textbox", { name: TEXT.csvJanitor.collapseColumns }),
      "nome{Enter}obs",
    );

    const parameters = parametersOf(lastDraft());
    expect(parameters.input_encoding).toBe("latin-1");
    expect(parameters.output_bom).toBe(true);
    expect(parameters.collapse_whitespace_columns).toEqual(["nome", "obs"]);
  });

  it("os campos novos ficam ao lado dos que completam (D7)", () => {
    setup();

    const labels = Array.from(document.querySelectorAll("label"), (label) => label.textContent);
    const position = (label: string) => labels.indexOf(label);
    expect(position(TEXT.csvJanitor.inputEncoding)).toBe(
      position(TEXT.csvJanitor.inputDelimiter) + 1,
    );
    expect(position(TEXT.csvJanitor.outputBom)).toBe(position(TEXT.csvJanitor.outputDelimiter) + 1);
    expect(position(TEXT.csvJanitor.collapseColumns)).toBe(
      position(TEXT.csvJanitor.trimColumns) + 1,
    );
  });

  it("adicionar regra leva o foco à coluna da linha nova", async () => {
    const { user, lastDraft } = setup();

    await user.click(screen.getByRole("button", { name: "Adicionar regra de caixa" }));

    expect(screen.getByRole("textbox", { name: "Coluna (linha 1)" })).toHaveFocus();
    expect(lastDraft().ok).toBe(false);
  });

  it("monta a regra de caixa pelo teclado", async () => {
    const { user, lastDraft } = setup();
    await user.click(screen.getByRole("button", { name: "Adicionar regra de caixa" }));

    await user.keyboard("nome");
    await user.tab();
    await user.selectOptions(screen.getByRole("combobox", { name: "Modo (linha 1)" }), "upper");

    expect(parametersOf(lastDraft()).case_rules).toEqual([{ column: "nome", mode: "upper" }]);
  });

  it("remover a linha devolve o foco ao botão de adicionar", async () => {
    const { user, lastDraft } = setup();
    await user.click(screen.getByRole("button", { name: "Adicionar filtro" }));

    await user.click(screen.getByRole("button", { name: /^Remover linha 1/ }));

    expect(screen.queryByRole("textbox", { name: "Coluna (linha 1)" })).toBeNull();
    expect(screen.getByRole("button", { name: "Adicionar filtro" })).toHaveFocus();
    expect(parametersOf(lastDraft()).filters).toEqual([]);
  });

  it("filtro 'está vazio' não pede valor", async () => {
    const { user, lastDraft } = setup();
    await user.click(screen.getByRole("button", { name: "Adicionar filtro" }));
    await user.keyboard("status");

    await user.selectOptions(
      screen.getByRole("combobox", { name: "Condição (linha 1)" }),
      "is_empty",
    );

    expect(screen.queryByRole("textbox", { name: "Valor (linha 1)" })).toBeNull();
    expect(parametersOf(lastDraft()).filters).toEqual([
      { column: "status", op: "is_empty", value: null },
    ]);
  });

  it(`não passa do máximo de filtros do catálogo (${String(MAX_FILTERS)})`, async () => {
    const { user } = setup();
    const add = screen.getByRole("button", { name: "Adicionar filtro" });
    for (let index = 0; index < MAX_FILTERS + 1; index += 1) {
      await user.click(add);
    }

    expect(screen.getAllByRole("textbox", { name: /^Coluna \(linha/ })).toHaveLength(MAX_FILTERS);
    expect(add).toHaveAttribute("aria-disabled", "true");
  });

  it("mostra o erro recebido no campo certo", () => {
    setup(new Map([["csv-janitor-output_columns", "Coluna inexistente."]]));

    expect(
      screen.getByRole("textbox", { name: "Colunas finais, na ordem" }),
    ).toHaveAccessibleDescription(/Erro: Coluna inexistente\./);
  });

  it("mostra o erro de uma lista inteira no grupo", () => {
    setup(new Map([["csv-janitor-case_rules-adicionar", "Regras conflitantes."]]));

    expect(screen.getByRole("group", { name: "Regras de caixa" })).toHaveAccessibleDescription(
      /Erro: Regras conflitantes\./,
    );
  });

  it("não tem violações do axe", async () => {
    const { user } = setup();
    await user.click(screen.getByRole("button", { name: "Adicionar regra de caixa" }));
    await user.click(screen.getByRole("button", { name: "Adicionar filtro" }));
    await user.click(screen.getByRole("button", { name: "Adicionar ordenação" }));
    await user.click(screen.getByRole("button", { name: "Adicionar renomeação" }));

    expect(await axeViolations(document.body)).toEqual([]);
  });

  it("opções v3: deduplicação normalizada habilita com coluna, sort_by até o teto e renomeação", async () => {
    const { user, lastDraft } = setup();
    const dedupNorm = screen.getByRole("checkbox", {
      name: TEXT.csvJanitor.deduplicateNormalized,
    });
    expect(dedupNorm).toBeDisabled();

    await user.type(screen.getByRole("textbox", { name: TEXT.csvJanitor.deduplicateBy }), "email");
    expect(dedupNorm).toBeEnabled();
    await user.click(dedupNorm);
    await user.click(screen.getByRole("checkbox", { name: TEXT.csvJanitor.dropEmptyColumns }));
    await user.click(screen.getByRole("checkbox", { name: TEXT.csvJanitor.fillShortRows }));

    const addSort = screen.getByRole("button", { name: TEXT.csvJanitor.addSortKey });
    await user.click(addSort);
    await user.keyboard("valor");
    await user.selectOptions(screen.getByRole("combobox", { name: "Ordem (linha 1)" }), "desc");
    await user.click(screen.getByRole("checkbox", { name: "Ordenar como número (linha 1)" }));
    await user.click(addSort);
    await user.keyboard("nome");
    await user.click(addSort);
    await user.keyboard("id");
    expect(addSort).toHaveAttribute("aria-disabled", "true");

    await user.click(screen.getByRole("button", { name: TEXT.csvJanitor.addRenameColumn }));
    await user.keyboard("nome");
    await user.type(screen.getByRole("textbox", { name: "Novo nome (linha 1)" }), "nome_completo");

    expect(parametersOf(lastDraft())).toMatchObject({
      deduplicate_by: ["email"],
      deduplicate_normalized: true,
      drop_empty_columns: true,
      fill_short_rows: true,
      sort_by: [
        { column: "valor", direction: "desc", numeric: true },
        { column: "nome", direction: "asc", numeric: false },
        { column: "id", direction: "asc", numeric: false },
      ],
      rename_columns: { nome: "nome_completo" },
    });
  });
});
