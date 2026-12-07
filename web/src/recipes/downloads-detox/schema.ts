import { z } from "zod";

import { formIssue, type FormField } from "../../components/a11y/ErrorSummary";
import { TEXT } from "../../text";
import type { RecipeDraft, RecipeParameters } from "../types";

// Formulário da variante downloads-detox v3 (ADR 077): adiciona `name_case` e `name_template`.
// Tipos e opções vêm do código gerado da spec; defaults e limites, que o tipo não carrega, vêm de
// GET /catalog em tempo de execução (settings.ts).
type Parameters = RecipeParameters<"downloads-detox">;
type GroupBy = NonNullable<Parameters["group_by"]>;
type NameMode = NonNullable<Parameters["name_mode"]>;
type NameCase = NonNullable<Parameters["name_case"]>;

export const GROUP_BY_OPTIONS = ["kind", "none"] as const satisfies readonly GroupBy[];
export const NAME_MODES = ["preserve", "indexed"] as const satisfies readonly NameMode[];
export const NAME_CASES = ["preserve", "slug"] as const satisfies readonly NameCase[];

export interface DownloadsDetoxFormValues {
  readonly deduplicate: boolean;
  readonly group_by: GroupBy;
  readonly name_mode: NameMode;
  /** Usado só com `name_mode: indexed`. */
  readonly name_prefix: string;
  readonly name_case: NameCase;
  /** Usado só com `name_mode: preserve`; vazio envia `null`. */
  readonly name_template: string;
}

export interface DownloadsDetoxLimits {
  /** Em caracteres (pontos de código), como a API conta. */
  readonly maxPrefixChars: number;
  readonly maxTemplateChars: number;
}

export interface DownloadsDetoxSettings {
  readonly defaults: DownloadsDetoxFormValues;
  readonly limits: DownloadsDetoxLimits;
}

const ERRORS = TEXT.downloadsDetox.errors;
// Mesmas regras de `processing.downloads_detox.params` (1.4 / ADR 077): prefixo e modelo viram
// partes de um nome de arquivo, então nada de separador, controle, formato invisível nem arquivo oculto.
const SEPARATOR = /[/\\]/;
const INVISIBLE = /[\p{Cc}\p{Cf}]/u;
const PLACEHOLDER_PATTERN = /\{([^{}]*)\}/g;
const ALLOWED_PLACEHOLDERS = new Set(["index", "name", "kind"]);

const namePrefix = (maxChars: number) =>
  z
    .string()
    .refine((prefix) => prefix !== "", { error: ERRORS.prefixRequired, abort: true })
    .refine((prefix) => Array.from(prefix).length <= maxChars, {
      error: ERRORS.prefixTooLong(maxChars),
      abort: true,
    })
    .refine((prefix) => !SEPARATOR.test(prefix), { error: ERRORS.prefixSeparator, abort: true })
    .refine((prefix) => !INVISIBLE.test(prefix), { error: ERRORS.prefixInvisible, abort: true })
    .refine((prefix) => !prefix.startsWith("."), { error: ERRORS.prefixDot, abort: true });

const nameTemplate = (maxChars: number) =>
  z
    .string()
    .refine((template) => template === "" || Array.from(template).length <= maxChars, {
      error: ERRORS.templateTooLong(maxChars),
      abort: true,
    })
    .refine((template) => template === "" || !SEPARATOR.test(template), {
      error: ERRORS.templateSeparator,
      abort: true,
    })
    .refine((template) => template === "" || !template.includes(".."), {
      error: ERRORS.templateParentRef,
      abort: true,
    })
    .refine((template) => template === "" || !INVISIBLE.test(template), {
      error: ERRORS.templateInvisible,
      abort: true,
    })
    .refine((template) => template === "" || !template.startsWith("."), {
      error: ERRORS.templateDot,
      abort: true,
    })
    .refine(
      (template) => {
        if (template === "") {
          return true;
        }
        for (const match of template.matchAll(PLACEHOLDER_PATTERN)) {
          if (!ALLOWED_PLACEHOLDERS.has(match[1] ?? "")) {
            return false;
          }
        }
        return true;
      },
      { error: ERRORS.templateUnknownPlaceholder, abort: true },
    )
    .refine(
      (template) => {
        if (template === "") {
          return true;
        }
        const remainder = template.replace(PLACEHOLDER_PATTERN, "");
        return !remainder.includes("{") && !remainder.includes("}");
      },
      { error: ERRORS.templateInvalidBraces, abort: true },
    )
    .transform((template): string | null => (template === "" ? null : template));

function parametersSchema({
  maxPrefixChars,
  maxTemplateChars,
}: DownloadsDetoxLimits): z.ZodType<Parameters> {
  const option = { error: TEXT.recipeFields.invalidOption };
  const common = {
    deduplicate: z.boolean(),
    group_by: z.enum(GROUP_BY_OPTIONS, option),
    name_case: z.enum(NAME_CASES, option),
  };
  // A API recusa `name_prefix` com `preserve` (A13) e `name_template` com `indexed` (ADR 077).
  return z.discriminatedUnion("name_mode", [
    z
      .object({
        ...common,
        name_mode: z.literal("preserve"),
        name_prefix: z.string(),
        name_template: nameTemplate(maxTemplateChars),
      })
      .transform(({ deduplicate, group_by, name_mode, name_case, name_template }) => ({
        deduplicate,
        group_by,
        name_mode,
        name_case,
        name_template,
      })),
    z
      .object({
        ...common,
        name_mode: z.literal("indexed"),
        name_prefix: namePrefix(maxPrefixChars),
        name_template: z.string(),
      })
      .transform(({ deduplicate, group_by, name_mode, name_prefix, name_case }) => ({
        deduplicate,
        group_by,
        name_mode,
        name_prefix,
        name_case,
        name_template: null,
      })),
  ]);
}

/**
 * Valida o formulário e monta o comando com os parâmetros explícitos, ou devolve os erros já
 * apontando o id de cada campo.
 */
export function parseDownloadsDetox(
  values: DownloadsDetoxFormValues,
  { limits }: DownloadsDetoxSettings,
): RecipeDraft<"downloads-detox"> {
  const result = parametersSchema(limits).safeParse(values);
  if (!result.success) {
    return {
      ok: false,
      issues: result.error.issues.map((issue) =>
        formIssue(downloadsDetoxField(issue.path.map(String)), issue.message),
      ),
    };
  }
  return {
    ok: true,
    command: { recipe_id: "downloads-detox", recipe_version: 3, parameters: result.data },
  };
}

const ID_PREFIX = "downloads-detox";
// Os mesmos rótulos do formulário (DownloadsDetoxFields): resolvidos em tempo de chamada para seguir troca de idioma.
function labels(): Readonly<Record<keyof DownloadsDetoxFormValues, string>> {
  const t = TEXT.downloadsDetox;
  return {
    deduplicate: t.deduplicate,
    group_by: t.groupBy,
    name_mode: t.nameMode,
    name_prefix: t.namePrefix,
    name_case: t.nameCase,
    name_template: t.nameTemplate,
  };
}

/** Controle para um caminho de erro relativo a `parameters`; `null` fora do formulário. */
export function downloadsDetoxField(path: readonly (string | number)[]): FormField | null {
  const [field] = path.map(String);
  const current = labels();
  return field !== undefined && isFormField(field, current)
    ? { fieldId: fieldId(field), label: current[field] }
    : null;
}

function isFormField(
  field: string,
  current: Readonly<Record<keyof DownloadsDetoxFormValues, string>>,
): field is keyof DownloadsDetoxFormValues {
  return Object.hasOwn(current, field);
}

export function fieldId(field: string): string {
  return `${ID_PREFIX}-${field}`;
}
