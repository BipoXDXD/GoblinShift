import { z } from "zod";

import { formIssue, type FormField } from "../../components/a11y/ErrorSummary";
import { TEXT } from "../../text";
import type { RecipeDraft, RecipeInput, RecipeParameters } from "../types";
import { parsePageRanges, type PageRangeText } from "./pageRanges";

// Formulário da variante pdf-press v3 (ADR 070 e ADR 077). Tipos e opções vêm do código gerado
// da spec; defaults e limites, que o tipo não carrega, vêm de GET /catalog em tempo de execução
// (settings.ts). Presets v1/v2 abrem aqui sem o `select`, que cita uploads de outra execução.
type Parameters = RecipeParameters<"pdf-press">;
type Operation = NonNullable<Parameters["operation"]>;
export type Rotation = NonNullable<Parameters["rotation"]>;
export type Compression = NonNullable<Parameters["compression"]>;
type RangeParameters = NonNullable<Parameters["select"]>[number];

export const OPERATIONS = ["merge", "split", "select"] as const satisfies readonly Operation[];
export const SPLIT_MODES = ["pages", "ranges"] as const;
export type SplitMode = (typeof SPLIT_MODES)[number];
export const ROTATIONS = [0, 90, 180, 270] as const satisfies readonly Rotation[];
export const COMPRESSIONS = ["none", "lossless"] as const satisfies readonly Compression[];

/** Um cartão da seleção: o PDF enviado, as páginas como o texto digitado e a rotação delas. */
export interface PageCard {
  /** Identidade estável do cartão na lista, para reordenar sem perder o foco. */
  readonly key: string;
  /** `""` enquanto nenhum PDF pronto foi escolhido. */
  readonly uploadId: string;
  /** Intervalos como `1-3, 7, 10-` (pageRanges.ts). */
  readonly pages: string;
  readonly rotation: Rotation;
}

/** Valores do formulário; números e intervalos ficam como o texto digitado. */
export interface PdfPressFormValues {
  readonly operation: Operation;
  readonly split_mode: SplitMode;
  readonly pages_per_document: string;
  readonly split_ranges: string;
  /** Só vai no comando de merge e split; no select, cada cartão tem a sua. */
  readonly rotation: Rotation;
  readonly compression: Compression;
  readonly strip_metadata: boolean;
  readonly cards: readonly PageCard[];
}

export interface PdfPressLimits {
  /** Maior grupo do split e maior número de página (o teto de páginas de entrada). */
  readonly maxPages: number;
  /** Quantos intervalos o `select` aceita (o `maxItems` do schema). */
  readonly maxRanges: number;
  /** Quantos intervalos o `split_ranges` aceita (o `maxItems` do schema). */
  readonly maxSplitRanges: number;
  /** Teto de páginas de saída: a soma dos intervalos fechados não pode passar dele. */
  readonly maxOutputPages: number;
}

export interface PdfPressSettings {
  readonly defaults: PdfPressFormValues;
  readonly limits: PdfPressLimits;
}

const ERRORS = TEXT.pdfPress.errors;
const INTEGER = /^-?\d+$/;

const integerUpTo = (max: number) =>
  z
    .string()
    .trim()
    .regex(INTEGER, { error: ERRORS.integerBetween(1, max) })
    .transform(Number)
    .pipe(
      z
        .int()
        .min(1, { error: ERRORS.integerBetween(1, max) })
        .max(max, { error: ERRORS.integerBetween(1, max) }),
    );

const pagesUpTo = (max: number) =>
  z.string().transform((text, context): readonly PageRangeText[] => {
    const result = parsePageRanges(text, max);
    if (!result.ok) {
      context.addIssue({ code: "custom", message: result.message });
      return z.NEVER;
    }
    return result.ranges;
  });

/** Páginas que os intervalos fechados somam; o fim de `N-` só o executor conhece. */
function closedPages(select: readonly RangeParameters[]): number {
  return select.reduce(
    (total, range) =>
      total + (range.last_page === null ? 0 : range.last_page - range.first_page + 1),
    0,
  );
}

function parametersSchema(
  { maxPages, maxRanges, maxSplitRanges, maxOutputPages }: PdfPressLimits,
  inputs: readonly RecipeInput[],
): z.ZodType<Parameters> {
  const uploadIds = new Set(inputs.map((input) => input.uploadId));
  const rotation = z.literal(ROTATIONS);
  const card = z.object({
    uploadId: z.string().refine((id) => uploadIds.has(id), { error: ERRORS.chooseFile }),
    pages: pagesUpTo(maxPages),
    rotation,
  });
  const commonShape = { compression: z.enum(COMPRESSIONS), strip_metadata: z.boolean() };
  // Só o split leva pages_per_document ou split_ranges (mutuamente exclusivos, ADR 077), só
  // merge e split levam a rotação global e só o select leva a lista: a API recusa o resto.
  return z.discriminatedUnion("operation", [
    z.object({ operation: z.literal("merge"), rotation, ...commonShape }).transform((parsed) => ({
      operation: "merge" as const,
      rotation: parsed.rotation,
      ...common(parsed),
    })),
    z
      .object({
        operation: z.literal("split"),
        split_mode: z.enum(SPLIT_MODES, { error: TEXT.recipeFields.invalidOption }),
        pages_per_document: z.string(),
        split_ranges: z.string(),
        rotation,
        ...commonShape,
      })
      .transform((parsed, context): Parameters => {
        if (parsed.split_mode === "pages") {
          const count = integerUpTo(maxPages).safeParse(parsed.pages_per_document);
          if (!count.success) {
            for (const issue of count.error.issues) {
              context.addIssue({
                code: "custom",
                path: ["pages_per_document"],
                message: issue.message,
              });
            }
            return z.NEVER;
          }
          return {
            operation: "split",
            pages_per_document: count.data,
            rotation: parsed.rotation,
            ...common(parsed),
          };
        }
        const ranges = pagesUpTo(maxPages)
          .refine((items) => items.length <= maxSplitRanges, {
            error: ERRORS.tooManyRanges(maxSplitRanges),
          })
          .safeParse(parsed.split_ranges);
        if (!ranges.success) {
          for (const issue of ranges.error.issues) {
            context.addIssue({ code: "custom", path: ["split_ranges"], message: issue.message });
          }
          return z.NEVER;
        }
        return {
          operation: "split",
          split_ranges: ranges.data.map((range) => ({
            first_page: range.first,
            last_page: range.last,
          })),
          rotation: parsed.rotation,
          ...common(parsed),
        };
      }),
    z
      .object({
        operation: z.literal("select"),
        cards: z.array(card).min(1, { error: ERRORS.noPages }),
        ...commonShape,
      })
      .transform((parsed) => ({
        operation: "select" as const,
        // Um cartão vira um intervalo por parte do campo Páginas, todos com a rotação dele.
        select: parsed.cards.flatMap((chosen) =>
          chosen.pages.map((range) => ({
            upload_id: chosen.uploadId,
            first_page: range.first,
            last_page: range.last,
            rotation: chosen.rotation,
          })),
        ),
        ...common(parsed),
      }))
      .superRefine(({ select }, context) => {
        if (select.length > maxRanges) {
          context.addIssue({
            code: "custom",
            path: ["cards"],
            message: ERRORS.tooManyRanges(maxRanges),
          });
        } else if (closedPages(select) > maxOutputPages) {
          context.addIssue({
            code: "custom",
            path: ["cards"],
            message: ERRORS.tooManyPages(maxOutputPages),
          });
        }
      }),
  ]);
}

/**
 * Valida o formulário contra os PDFs prontos e monta o comando, ou devolve os erros já apontando
 * o id de cada campo.
 */
export function parsePdfPress(
  values: PdfPressFormValues,
  { limits }: PdfPressSettings,
  inputs: readonly RecipeInput[],
): RecipeDraft<"pdf-press"> {
  const result = parametersSchema(limits, inputs).safeParse(values);
  if (!result.success) {
    return {
      ok: false,
      issues: result.error.issues.map((issue) =>
        formIssue(pdfPressField(issue.path.map(String)), issue.message),
      ),
    };
  }
  return {
    ok: true,
    command: { recipe_id: "pdf-press", recipe_version: 3, parameters: result.data },
  };
}

const ID_PREFIX = "pdf-press";
const T = TEXT.pdfPress;
type CardPart = "upload_id" | "pages" | "rotation";
const CARD_PARTS: Readonly<Record<string, CardPart>> = {
  uploadId: "upload_id",
  pages: "pages",
  rotation: "rotation",
};
// Os mesmos rótulos do cartão (PdfPressFields), contados a partir de 1 e resolvidos em chamada.
function cardLabel(part: CardPart, position: number): string {
  switch (part) {
    case "upload_id":
      return T.cardFile(position);
    case "pages":
      return T.cardPages(position);
    case "rotation":
      return T.cardRotation(position);
  }
}
type SingleField =
  | "operation"
  | "split_mode"
  | "pages_per_document"
  | "split_ranges"
  | "rotation"
  | "compression"
  | "strip_metadata";
function singleLabels(): Readonly<Record<SingleField, string>> {
  return {
    operation: T.operation,
    split_mode: T.splitMode,
    pages_per_document: T.pagesPerDocument,
    split_ranges: T.splitRanges,
    rotation: T.rotation,
    compression: T.compression,
    strip_metadata: T.stripMetadata,
  };
}

/**
 * Controle para um caminho de erro relativo a `parameters`. Do formulário, `cards.n.*` aponta o
 * campo do cartão; do servidor, `select.n.*` aponta o grupo e `split_ranges.n.*` aponta o campo
 * de intervalos, porque um cartão gera vários intervalos e o índice do servidor é o do intervalo.
 * `null` fora do formulário.
 */
export function pdfPressField(path: readonly (string | number)[]): FormField | null {
  const [field, index, part] = path.map(String);
  const singles = singleLabels();
  if (field === "split_ranges") {
    return { fieldId: fieldId("split_ranges"), label: singles.split_ranges };
  }
  if (isSingleField(field, singles) && index === undefined) {
    return { fieldId: fieldId(field), label: singles[field] };
  }
  if (field === "select") {
    return { fieldId: addCardButtonId(), label: T.select };
  }
  if (field !== "cards") {
    return null;
  }
  if (index === undefined) {
    return { fieldId: addCardButtonId(), label: T.select };
  }
  const cardPart =
    part !== undefined && Object.hasOwn(CARD_PARTS, part) ? CARD_PARTS[part] : undefined;
  if (cardPart === undefined || !/^\d+$/.test(index)) {
    return null;
  }
  const position = Number(index);
  return { fieldId: cardFieldId(position, cardPart), label: cardLabel(cardPart, position + 1) };
}

function isSingleField(
  field: string | undefined,
  singles: Readonly<Record<SingleField, string>>,
): field is SingleField {
  return field !== undefined && Object.hasOwn(singles, field);
}

export function fieldId(field: SingleField): string {
  return `${ID_PREFIX}-${field}`;
}

export function cardFieldId(index: number, part: CardPart): string {
  return `${ID_PREFIX}-select-${String(index)}-${part}`;
}

export function addCardButtonId(): string {
  return `${ID_PREFIX}-select-adicionar`;
}

/** Um documento de saída como a prévia o descreve: o nome e o que entra nele, na ordem. */
export interface PreviewDocument {
  readonly name: string;
  readonly entries: readonly string[];
}

const PREVIEW = TEXT.pdfPress.preview;

/**
 * Mapa de páginas previsto, sem abrir nenhum PDF (2.2): o navegador não sabe quantas páginas cada
 * arquivo tem, então merge e split falam de "todas as páginas" e o select lista os intervalos.
 */
export function pageMapPreview(
  values: PdfPressFormValues,
  inputs: readonly RecipeInput[],
  maxPage: number,
): readonly PreviewDocument[] {
  const turned = PREVIEW.rotatedMany(values.rotation);
  switch (values.operation) {
    case "merge":
      return inputs.length === 0
        ? []
        : [
            {
              name: "merged.pdf",
              entries: inputs.map((input) => PREVIEW.allPages(input.name) + turned),
            },
          ];
    case "split": {
      if (values.split_mode === "ranges") {
        const parsed = parsePageRanges(values.split_ranges, maxPage);
        if (!parsed.ok) {
          const text = values.split_ranges.trim();
          return text === ""
            ? []
            : inputs.map((input) => ({
                name: input.name,
                entries: [PREVIEW.page(input.name, text) + turned],
              }));
        }
        return inputs.map((input) => ({
          name: input.name,
          entries: parsed.ranges.map(
            (range) =>
              rangeEntry(input.name, range) +
              (range.first === range.last ? PREVIEW.rotated(values.rotation) : turned),
          ),
        }));
      }
      const size = withoutLeadingZeros(values.pages_per_document.trim());
      const pages = PREVIEW.pages[size === "1" ? 0 : 1];
      return inputs.map((input) => ({
        name: input.name,
        entries: [PREVIEW.groups(size, pages) + turned],
      }));
    }
    case "select": {
      const names = new Map(inputs.map((input) => [input.uploadId, input.name]));
      const entries = values.cards.flatMap((card) =>
        cardEntries(names.get(card.uploadId) ?? PREVIEW.noFile, card, maxPage),
      );
      return entries.length === 0 ? [] : [{ name: "selection.pdf", entries }];
    }
  }
}

// A prévia roda antes da validação: intervalos que ainda não leem aparecem como foram digitados.
function cardEntries(name: string, card: PageCard, maxPage: number): readonly string[] {
  const parsed = parsePageRanges(card.pages, maxPage);
  if (!parsed.ok) {
    return [PREVIEW.page(name, card.pages.trim()) + PREVIEW.rotated(card.rotation)];
  }
  return parsed.ranges.map(
    (range) =>
      rangeEntry(name, range) +
      (range.first === range.last
        ? PREVIEW.rotated(card.rotation)
        : PREVIEW.rotatedMany(card.rotation)),
  );
}

function rangeEntry(name: string, { first, last }: PageRangeText): string {
  if (last === null) {
    return PREVIEW.toEnd(name, first);
  }
  return first === last ? PREVIEW.page(name, String(first)) : PREVIEW.range(name, first, last);
}

// Só os dígitos viram número; o resto aparece como foi digitado.
function withoutLeadingZeros(size: string): string {
  return /^\d+$/.test(size) ? String(Number(size)) : size;
}

interface CommonParameters {
  readonly compression: Compression;
  readonly strip_metadata: boolean;
}

/** As opções que as três operações enviam igual. */
function common(parsed: CommonParameters): CommonParameters {
  return { compression: parsed.compression, strip_metadata: parsed.strip_metadata };
}
