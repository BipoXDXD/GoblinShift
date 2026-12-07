import { z } from "zod";

import type { CatalogVersion } from "../../catalog/api";
import { formatPageRanges } from "./pageRanges";
import { COMPRESSIONS, OPERATIONS, ROTATIONS, type PdfPressSettings } from "./schema";

const splitRangeSchema = z.object({
  first_page: z.int().positive(),
  last_page: z.int().positive().nullable(),
});

const defaultsSchema = z.object({
  operation: z.enum(OPERATIONS),
  pages_per_document: z.int().positive(),
  select: z.null(),
  split_ranges: z.array(splitRangeSchema).nullable(),
  rotation: z.literal(ROTATIONS),
  compression: z.enum(COMPRESSIONS),
  strip_metadata: z.boolean(),
});

const maxItemsInAnyOf = z
  .object({ anyOf: z.array(z.unknown()) })
  .transform((field) => {
    for (const candidate of field.anyOf) {
      const parsed = z.object({ maxItems: z.int().positive() }).safeParse(candidate);
      if (parsed.success) {
        return parsed.data.maxItems;
      }
    }
    return null;
  })
  .refine((max): max is number => max !== null);

const schemaBounds = z.object({
  properties: z.object({
    pages_per_document: z.object({ maximum: z.int().positive() }),
    select: maxItemsInAnyOf,
    split_ranges: maxItemsInAnyOf,
  }),
});

const limitsSchema = z.object({ max_output_pages: z.int().positive() });

/** `null` quando o catálogo não traz a versão no formato que este formulário conhece. */
export function pdfPressSettings(
  version: Pick<CatalogVersion, "defaults" | "parameters_schema" | "limits">,
): PdfPressSettings | null {
  const defaults = defaultsSchema.safeParse(version.defaults);
  const bounds = schemaBounds.safeParse(version.parameters_schema);
  const limits = limitsSchema.safeParse(version.limits);
  if (!defaults.success || !bounds.success || !limits.success) {
    return null;
  }
  const { pages_per_document: group, select, split_ranges: splitRanges } = bounds.data.properties;
  const hasSplitRanges =
    defaults.data.split_ranges !== null && defaults.data.split_ranges.length > 0;
  return {
    defaults: {
      operation: defaults.data.operation,
      split_mode: hasSplitRanges ? "ranges" : "pages",
      pages_per_document: String(defaults.data.pages_per_document),
      split_ranges:
        defaults.data.split_ranges === null ? "" : formatPageRanges(defaults.data.split_ranges),
      rotation: defaults.data.rotation,
      compression: defaults.data.compression,
      strip_metadata: defaults.data.strip_metadata,
      cards: [],
    },
    limits: {
      maxPages: group.maximum,
      maxRanges: select,
      maxSplitRanges: splitRanges,
      maxOutputPages: limits.data.max_output_pages,
    },
  };
}
