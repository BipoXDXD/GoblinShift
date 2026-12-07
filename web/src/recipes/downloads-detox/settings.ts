import { z } from "zod";

import type { CatalogVersion } from "../../catalog/api";
import { GROUP_BY_OPTIONS, NAME_CASES, NAME_MODES, type DownloadsDetoxSettings } from "./schema";

const defaultsSchema = z.object({
  deduplicate: z.boolean(),
  group_by: z.enum(GROUP_BY_OPTIONS),
  name_mode: z.enum(NAME_MODES),
  name_prefix: z.string(),
  name_case: z.enum(NAME_CASES),
  name_template: z.string().nullable(),
});

const nullableStringMaxLength = z
  .object({ anyOf: z.array(z.unknown()) })
  .transform((field) => {
    for (const candidate of field.anyOf) {
      const parsed = z
        .object({ type: z.literal("string"), maxLength: z.int().positive() })
        .safeParse(candidate);
      if (parsed.success) {
        return parsed.data.maxLength;
      }
    }
    return null;
  })
  .refine((max): max is number => max !== null);

const schemaBounds = z.object({
  properties: z.object({
    name_prefix: z.object({ maxLength: z.int().positive() }),
    name_template: nullableStringMaxLength,
  }),
});

/** `null` quando o catálogo não traz a versão no formato que este formulário conhece. */
export function downloadsDetoxSettings(
  version: Pick<CatalogVersion, "defaults" | "parameters_schema">,
): DownloadsDetoxSettings | null {
  const defaults = defaultsSchema.safeParse(version.defaults);
  const bounds = schemaBounds.safeParse(version.parameters_schema);
  if (!defaults.success || !bounds.success) {
    return null;
  }
  return {
    defaults: {
      deduplicate: defaults.data.deduplicate,
      group_by: defaults.data.group_by,
      name_mode: defaults.data.name_mode,
      name_prefix: defaults.data.name_prefix,
      name_case: defaults.data.name_case,
      name_template: defaults.data.name_template ?? "",
    },
    limits: {
      maxPrefixChars: bounds.data.properties.name_prefix.maxLength,
      maxTemplateChars: bounds.data.properties.name_template,
    },
  };
}
