import { describe, expect, it } from "vitest";

import { DRAFT_TTL_MS, peekDraft, saveDraft, takeDraft, type WorkbenchDraft } from "./draft";

function memoryStorage(initial: Readonly<Record<string, string>> = {}): {
  readonly storage: () => Pick<Storage, "getItem" | "setItem" | "removeItem">;
  readonly entries: Map<string, string>;
} {
  const entries = new Map<string, string>(Object.entries(initial));
  const store: Pick<Storage, "getItem" | "setItem" | "removeItem"> = {
    getItem: (key) => entries.get(key) ?? null,
    setItem: (key, value) => {
      entries.set(key, value);
    },
    removeItem: (key) => {
      entries.delete(key);
    },
  };
  return {
    storage: () => store,
    entries,
  };
}

function sampleDraft(overrides: Partial<WorkbenchDraft> = {}): WorkbenchDraft {
  return {
    recipeId: "csv-janitor",
    recipeVersion: "2",
    stored: {
      kind: "kept",
      parameters: {
        input_delimiter: ",",
        output_delimiter: ";",
        trim_columns: ["email"],
      },
    },
    savedAtMs: 1_000_000,
    ...overrides,
  };
}

describe("draft", () => {
  it("salvo e lido uma vez: a segunda chamada a takeDraft dá null", () => {
    const { storage, entries } = memoryStorage();
    const draft = sampleDraft();

    saveDraft(storage, draft);

    expect(entries.has("gs-rascunho:csv-janitor")).toBe(true);
    expect(takeDraft(storage, "csv-janitor", "2", 1_000_000 + 5_000)).toEqual(draft);
    expect(entries.has("gs-rascunho:csv-janitor")).toBe(false);
    expect(takeDraft(storage, "csv-janitor", "2", 1_000_000 + 5_000)).toBeNull();
  });

  it("peekDraft lê sem apagar o rascunho salvo", () => {
    const { storage, entries } = memoryStorage();
    const draft = sampleDraft();
    saveDraft(storage, draft);

    expect(
      peekDraft(storage, {
        recipeId: "csv-janitor",
        recipeVersion: "2",
        nowMs: 1_000_000 + 5_000,
      }),
    ).toEqual(draft);
    expect(entries.has("gs-rascunho:csv-janitor")).toBe(true);
  });

  it("outra versão da receita dá null e apaga", () => {
    const { storage, entries } = memoryStorage();
    saveDraft(storage, sampleDraft({ recipeVersion: "1" }));

    expect(takeDraft(storage, "csv-janitor", "2", 1_000_000 + 1_000)).toBeNull();
    expect(entries.has("gs-rascunho:csv-janitor")).toBe(false);
  });

  it("outra receita na chave dá null e apaga", () => {
    const { storage, entries } = memoryStorage({
      "gs-rascunho:csv-janitor": JSON.stringify(sampleDraft({ recipeId: "image-forge" })),
    });

    expect(takeDraft(storage, "csv-janitor", "2", 1_000_000 + 1_000)).toBeNull();
    expect(entries.has("gs-rascunho:csv-janitor")).toBe(false);
  });

  it("exatamente em DRAFT_TTL_MS ainda vale; mais velho que 30 min dá null e apaga", () => {
    const { storage, entries } = memoryStorage();
    const draft = sampleDraft({ savedAtMs: 1_000_000 });
    saveDraft(storage, draft);

    expect(
      peekDraft(storage, {
        recipeId: "csv-janitor",
        recipeVersion: "2",
        nowMs: 1_000_000 + DRAFT_TTL_MS,
      }),
    ).toEqual(draft);

    expect(takeDraft(storage, "csv-janitor", "2", 1_000_000 + DRAFT_TTL_MS + 1)).toBeNull();
    expect(entries.has("gs-rascunho:csv-janitor")).toBe(false);
  });

  it("JSON inválido ou formato fora do schema dá null e apaga", () => {
    const broken = memoryStorage({ "gs-rascunho:csv-janitor": "{invalido" });
    expect(takeDraft(broken.storage, "csv-janitor", "2", 1_000_000)).toBeNull();
    expect(broken.entries.has("gs-rascunho:csv-janitor")).toBe(false);

    const wrongShape = memoryStorage({
      "gs-rascunho:csv-janitor": JSON.stringify({ recipeId: "csv-janitor", stored: "ruim" }),
    });
    expect(takeDraft(wrongShape.storage, "csv-janitor", "2", 1_000_000)).toBeNull();
    expect(wrongShape.entries.has("gs-rascunho:csv-janitor")).toBe(false);
  });

  it("storage que lança não quebra saveDraft, peekDraft nem takeDraft", () => {
    const throwing = () => {
      throw new Error("storage bloqueado");
    };

    expect(() => {
      saveDraft(throwing, sampleDraft());
    }).not.toThrow();
    expect(
      peekDraft(throwing, { recipeId: "csv-janitor", recipeVersion: "2", nowMs: 1_000_000 }),
    ).toBeNull();
    expect(takeDraft(throwing, "csv-janitor", "2", 1_000_000)).toBeNull();
  });

  it("não guarda nomes nem ids de upload", () => {
    const { storage, entries } = memoryStorage();
    const polluted = {
      ...sampleDraft(),
      localId: "local-upload-1",
      fileName: "clientes-secretos.csv",
      input_upload_ids: ["0b9f6c1e-3a2d-4e5f-8a7b-6c5d4e3f2a1b"],
      files: [{ localId: "local-upload-1", name: "clientes-secretos.csv" }],
    };

    saveDraft(storage, polluted);

    const saved = entries.get("gs-rascunho:csv-janitor") ?? "";
    expect(saved).not.toContain("local-upload-1");
    expect(saved).not.toContain("clientes-secretos.csv");
    expect(saved).not.toContain("0b9f6c1e-3a2d-4e5f-8a7b-6c5d4e3f2a1b");
  });
});
