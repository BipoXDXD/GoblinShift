import type { ReactElement, ReactNode } from "react";
import { Link } from "react-router";

import { runPath } from "../app/paths";
import { StatusBadge } from "../components/ui/StatusBadge";
import { formatCount, formatDateTime } from "../format";
import { findRecipe } from "../recipes/registry";
import type { Run } from "../runs/api";
import { TEXT } from "../text";

const T = TEXT.history;
const INPUT_NOUNS = TEXT.run.items.nouns.inputs;

/**
 * Execuções em linhas, das mais novas para as mais antigas: receita, quando foi criada e o estado
 * (texto, ícone e cor). O link cobre a linha inteira (card-link) e leva à tela da execução.
 */
export function RunList({
  runs,
  renderExtras,
}: {
  readonly runs: readonly Run[];
  /** O que a tela acrescenta a cada linha, abaixo do estado (o Histórico, por exemplo). */
  readonly renderExtras?: (run: Run) => ReactNode;
}): ReactElement {
  return (
    <ul aria-label={T.listLabel} className="flex flex-col gap-3">
      {runs.map((run) => (
        <RunRow key={run.id} run={run} extras={renderExtras?.(run) ?? null} />
      ))}
    </ul>
  );
}

function RunRow({ run, extras }: { readonly run: Run; readonly extras: ReactNode }): ReactElement {
  const createdAt = formatDateTime(run.created_at);
  // Receita que saiu do registro da interface ainda aparece, pelo id que a API devolve.
  const title = findRecipe(run.recipe_id)?.title ?? run.recipe_id;
  const itemCount = itemCountLabel(run);
  return (
    <li className="relative flex flex-col gap-3 rounded-lg bg-surface p-4 shadow-card transition hover:bg-surface-raised hover:shadow-float md:px-6 md:py-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex min-w-0 flex-col gap-1">
          <Link to={runPath(run.id)} className="card-link self-start font-semibold">
            {title}
            <span className="sr-only">{T.linkDetail(createdAt)}</span>
          </Link>
          <p className="flex flex-wrap items-center gap-x-2 text-sm text-fg-muted tabular-nums">
            <span>{T.createdAt(createdAt)}</span>
            {itemCount !== null && (
              <>
                <span aria-hidden="true">·</span>
                <span>{itemCount}</span>
              </>
            )}
          </p>
        </div>
        <div className="flex shrink-0 items-center">
          <StatusBadge status={run.status} />
        </div>
      </div>
      {extras !== null && (
        <div className="w-full border-t border-line-soft pt-3 empty:hidden">{extras}</div>
      )}
    </li>
  );
}

function itemCountLabel(run: Run): string | null {
  const { total } = run.progress;
  if (total <= 0) {
    return null;
  }
  const noun = total === 1 ? INPUT_NOUNS[0] : INPUT_NOUNS[1];
  return `${formatCount(total)} ${noun}`;
}
