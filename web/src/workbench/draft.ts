import { z } from "zod";

import type { StoredParameters } from "./parameterSource";

/** Tempo máximo em que o rascunho salvo após 401 continua válido na aba (30 min). */
export const DRAFT_TTL_MS = 30 * 60_000;

export interface WorkbenchDraft {
  readonly recipeId: string;
  readonly recipeVersion: string;
  readonly stored: StoredParameters;
  readonly savedAtMs: number;
}

type DraftStorage = Pick<Storage, "getItem" | "setItem" | "removeItem">;

interface DraftTarget {
  readonly recipeId: string;
  readonly recipeVersion: string;
  readonly nowMs: number;
}

const DRAFT_KEY_PREFIX = "gs-rascunho:";

const storedParametersSchema = z.discriminatedUnion("kind", [
  z.object({ kind: z.literal("kept"), parameters: z.record(z.string(), z.unknown()) }),
  z.object({ kind: z.literal("gone"), notice: z.string() }),
]);

const draftSchema = z.object({
  recipeId: z.string().min(1),
  recipeVersion: z.string().min(1),
  stored: storedParametersSchema,
  savedAtMs: z.number(),
});

function draftKey(recipeId: string): string {
  return `${DRAFT_KEY_PREFIX}${recipeId}`;
}

function readValidDraft(raw: string | null, target: DraftTarget): WorkbenchDraft | null {
  if (raw === null) {
    return null;
  }
  const value: unknown = JSON.parse(raw);
  const parsed = draftSchema.safeParse(value);
  if (!parsed.success) {
    return null;
  }
  const draft = parsed.data;
  if (draft.recipeId !== target.recipeId || draft.recipeVersion !== target.recipeVersion) {
    return null;
  }
  if (target.nowMs - draft.savedAtMs > DRAFT_TTL_MS) {
    return null;
  }
  return draft;
}

/**
 * Grava apenas os parâmetros da receita no `sessionStorage` da aba (sem arquivos nem ids de
 * upload). Erros de armazenamento são ignorados para não impedir o convite de login.
 */
export function saveDraft(storage: () => DraftStorage, draft: WorkbenchDraft): void {
  try {
    const parsed = draftSchema.safeParse(draft);
    if (!parsed.success) {
      return;
    }
    storage().setItem(draftKey(parsed.data.recipeId), JSON.stringify(parsed.data));
  } catch {
    // Armazenamento bloqueado ou cheio: o usuário segue para o login sem rascunho.
  }
}

/**
 * Lê um rascunho válido sem removê-lo, para inicializar o estado antes do efeito de limpeza no
 * `StrictMode`. Retorna `null` se ausente, expirado, de outra receita/versão ou corrompido.
 */
export function peekDraft(storage: () => DraftStorage, target: DraftTarget): WorkbenchDraft | null {
  try {
    return readValidDraft(storage().getItem(draftKey(target.recipeId)), target);
  } catch {
    return null;
  }
}

/**
 * Lê e remove sempre o rascunho salvo da receita. Retorna `null` se expirado (`> DRAFT_TTL_MS`),
 * de outra receita/versão, com JSON inválido ou com o armazenamento bloqueado.
 */
// eslint-disable-next-line @typescript-eslint/max-params -- assinatura definida pelo plano F2 (storage, receita, versão e instante)
export function takeDraft(
  storage: () => DraftStorage,
  recipeId: string,
  recipeVersion: string,
  nowMs: number,
): WorkbenchDraft | null {
  try {
    const store = storage();
    const key = draftKey(recipeId);
    const raw = store.getItem(key);
    store.removeItem(key);
    return readValidDraft(raw, { recipeId, recipeVersion, nowMs });
  } catch {
    return null;
  }
}
