import { ArrowDown, ArrowUp } from "lucide-react";
import type { ReactElement } from "react";

import { formatBytes, formatCount } from "../format";
import { TEXT } from "../text";
import type { RunItem } from "./api";

const T = TEXT.run.items.comparison;
const PERCENT = 100;

type Comparison = NonNullable<RunItem["comparison"]>;

interface SizeDelta {
  readonly direction: "smaller" | "larger";
  readonly percent: number;
}

interface Line {
  readonly label: string;
  readonly before: string;
  readonly after: string;
  readonly delta: SizeDelta | null;
}

/**
 * Antes e depois de uma entrada, uma linha por grandeza. A seta é só visual; o leitor de tela
 * ouve "para". O `role="group"` dá nome à lista: `aria-label` direto no `<dl>` é proibido.
 * Sem nenhuma linha (mídia sem miniatura e sem áudio), não há bloco.
 */
export function ItemComparison({
  comparison,
}: {
  readonly comparison: Comparison;
}): ReactElement | null {
  const lines = linesOf(comparison);
  if (lines.length === 0) return null;
  return (
    <div role="group" aria-label={T.label} className="border-t border-line-soft pt-2">
      <dl className="flex flex-col gap-2 text-sm text-fg-muted tabular-nums">
        {lines.map(({ label, before, after, delta }) => (
          <div key={label} className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
            <dt className="font-semibold text-fg">{label}</dt>
            <dd>
              {before} <span aria-hidden="true">→</span> <span className="sr-only">{T.to}</span>{" "}
              <span className="font-semibold text-fg">{after}</span>
            </dd>
            {delta !== null && (
              <dd className="ml-auto">
                <SizeDeltaBadge delta={delta} />
              </dd>
            )}
          </div>
        ))}
      </dl>
    </div>
  );
}

function SizeDeltaBadge({ delta }: { readonly delta: SizeDelta }): ReactElement {
  const isSmaller = delta.direction === "smaller";
  const Icon = isSmaller ? ArrowDown : ArrowUp;
  const tone = isSmaller ? "bg-success-bg text-success-fg" : "bg-warning-bg text-warning-fg";
  const percent = formatCount(delta.percent);
  const label = isSmaller ? T.sizeSmaller(percent) : T.sizeLarger(percent);
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full px-2 py-0 text-xs font-semibold tabular-nums ${tone}`}
    >
      <Icon aria-hidden="true" className="size-3 flex-none" />
      {label}
    </span>
  );
}

function linesOf(comparison: Comparison): readonly Line[] {
  switch (comparison.kind) {
    case "image":
      return [
        line(
          T.dimensions,
          dimensions(comparison.width_before, comparison.height_before),
          dimensions(comparison.width_after, comparison.height_after),
        ),
        line(T.format, T.formats[comparison.format_before], T.formats[comparison.format_after]),
        ...(comparison.bytes_after === null
          ? []
          : [
              {
                ...line(
                  T.size,
                  formatBytes(comparison.bytes_before),
                  formatBytes(comparison.bytes_after),
                ),
                delta: sizeDeltaOf(comparison.bytes_before, comparison.bytes_after),
              },
            ]),
      ];
    case "media":
      return [
        ...(comparison.width_after === null || comparison.height_after === null
          ? []
          : [
              line(
                T.dimensions,
                dimensions(comparison.width_before, comparison.height_before),
                dimensions(comparison.width_after, comparison.height_after),
              ),
            ]),
        ...(comparison.audio_before === null || comparison.audio_after === null
          ? []
          : [line(T.audio, T.codecs[comparison.audio_before], T.codecs[comparison.audio_after])]),
      ];
    case "table":
      return [
        line(
          T.records,
          formatCount(comparison.records_before),
          formatCount(comparison.records_after),
        ),
      ];
    case "pdf":
      return [
        line(T.pages, formatCount(comparison.pages_before), formatCount(comparison.pages_after)),
        ...pdfSize(comparison.bytes_before ?? null, comparison.bytes_after ?? null),
      ];
  }
}

/** A linha de tamanho do PDF só com o par inteiro: sem compressão, nenhum dos dois vem. */
function pdfSize(before: number | null, after: number | null): readonly Line[] {
  return before === null || after === null
    ? []
    : [
        {
          ...line(T.pdfSize, formatBytes(before), formatBytes(after)),
          delta: sizeDeltaOf(before, after),
        },
      ];
}

function sizeDeltaOf(before: number, after: number): SizeDelta | null {
  if (before <= 0 || after === before) {
    return null;
  }
  const diff = Math.abs(before - after);
  const percent = Math.round((diff / before) * PERCENT);
  if (percent <= 0) {
    return null;
  }
  return { direction: after < before ? "smaller" : "larger", percent };
}

function line(label: string, before: string, after: string): Line {
  return { label, before, after, delta: null };
}

function dimensions(width: number, height: number): string {
  return `${formatCount(width)} × ${formatCount(height)}`;
}
