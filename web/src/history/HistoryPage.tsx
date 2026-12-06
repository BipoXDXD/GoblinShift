import { useInfiniteQuery, useQueryClient } from "@tanstack/react-query";
import { LoaderCircle, SlidersHorizontal } from "lucide-react";
import {
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type SubmitEvent,
  type ReactElement,
} from "react";
import { flushSync } from "react-dom";
import { Link, useSearchParams } from "react-router";

import { useApiClient } from "../api/ApiClientContext";
import { ApiError } from "../api/response";
import { PATHS, runPath } from "../app/paths";
import { useNow } from "../app/useNow";
import { GoblinIllustration } from "../art/GoblinIllustration";
import { FocusHeading } from "../components/a11y/FocusHeading";
import { ANNOUNCE_DELAY_MS, LiveRegion } from "../components/a11y/LiveRegion";
import { EmptyState } from "../components/feedback/EmptyState";
import type { DisplayableFailure } from "../components/feedback/ProblemAlert";
import { FailureNotice } from "../components/feedback/FailureNotice";
import { Button, buttonClassName } from "../components/ui/Button";
import { RECIPE_LIST } from "../recipes/registry";
import { RUN_STATUSES } from "../runs/api";
import { TEXT } from "../text";
import { listRuns, type RunList, type RunListQuery } from "./api";
import {
  filtersToSearchParams,
  hasActiveFilters,
  parseHistoryFilters,
  PERIODS,
  toRunListQuery,
  type HistoryFilters,
} from "./filters";
import { RunHistoryExtras } from "./RunHistoryExtras";
import { RunList as RunRows } from "./RunList";

const T = TEXT.history;
/** A disponibilidade dos resultados ("até", "expirados") é refeita a cada minuto. */
const AVAILABILITY_TICK_MS = 60_000;

interface HistoryPageProps {
  readonly now: () => number;
}

/**
 * Histórico (2.2): as execuções da conta, das mais novas para as mais antigas, com filtros por
 * receita, estado e período guardados na URL e "Carregar mais" pelo cursor da API (keyset).
 * Aplicar ou limpar os filtros recria o formulário: o foco volta ao título a cada filtro novo da
 * URL (WCAG 2.4.3), e a lista que chega é anunciada (4.1.3).
 */
export function HistoryPage({ now }: HistoryPageProps): ReactElement {
  const [searchParams, setSearchParams] = useSearchParams();
  const filters = parseHistoryFilters(searchParams);
  // O período conta a partir da abertura da tela: o cursor da API vale só para os mesmos filtros,
  // então o início do período não pode andar enquanto a lista está aberta.
  const [anchorMs] = useState(now);
  return (
    <div className="flex flex-col gap-8">
      <FocusHeading focusKey={filtersToSearchParams(filters).toString()}>{T.title}</FocusHeading>
      <HistoryResults
        query={toRunListQuery(filters, anchorMs)}
        now={now}
        filters={filters}
        onApplyFilters={(next) => {
          setSearchParams(filtersToSearchParams(next));
        }}
      />
    </div>
  );
}

interface HistoryResultsProps {
  readonly query: RunListQuery;
  /** Relógio do servidor, para dizer se os resultados ainda valem. */
  readonly now: () => number;
  readonly filters: HistoryFilters;
  readonly onApplyFilters: (filters: HistoryFilters) => void;
}

/** Sem cursor: a primeira página. */
const FIRST_PAGE: string | null = null;

function HistoryResults({
  query,
  now,
  filters,
  onApplyFilters,
}: HistoryResultsProps): ReactElement {
  const client = useApiClient();
  const queryClient = useQueryClient();
  const [announcement, setAnnouncement] = useState<string | null>(null);
  const filterKey = filtersToSearchParams(filters).toString();
  // Os filtros da abertura não são anunciados: o título com foco já diz onde a pessoa está.
  const [announcedKey, setAnnouncedKey] = useState(filterKey);
  const queryKey = ["runs", "history", query] as const;
  const runs = useInfiniteQuery({
    queryKey,
    queryFn: ({ pageParam, signal }) =>
      listRuns(client, pageParam === null ? query : { ...query, cursor: pageParam }, signal),
    initialPageParam: FIRST_PAGE,
    getNextPageParam: (last: RunList) => last.next_cursor,
  });
  // Anda com a tela aberta e se acerta a cada página recebida, cujo `Date` corrige o relógio.
  const nowMs = useNow(now, AVAILABILITY_TICK_MS, runs.dataUpdatedAt);

  const rows = useRef<HTMLDivElement>(null);
  const announceTimer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const mounted = useRef(false);
  useLayoutEffect(() => {
    mounted.current = true;
    const timer = announceTimer;
    return () => {
      mounted.current = false;
      clearTimeout(timer.current);
    };
  }, []);

  const loadMore = async (): Promise<void> => {
    if (runs.isFetchingNextPage) {
      return;
    }
    clearTimeout(announceTimer.current);
    setAnnouncement(T.loadingMore);
    const isMounted = (): boolean => mounted.current;
    const result = await runs.fetchNextPage();
    if (!isMounted()) {
      return;
    }
    if (result.isFetchNextPageError) {
      if (isCursorRejected(result.error)) {
        // O cursor venceu (ou os filtros mudaram por baixo): recomeça do início em vez de travar.
        await queryClient.resetQueries({ queryKey, exact: true });
        if (isMounted()) {
          setAnnouncement(T.restarted);
        }
      } else {
        setAnnouncement(null);
      }
      return;
    }
    const loaded = result.data?.pages.at(-1)?.data ?? [];
    const counted = loaded.length === 0 ? T.noMore : T.loadedMore(loaded.length);
    const message = result.hasNextPage ? counted : `${counted} ${T.endOfList}`;
    // A página nova já está no cache; o flushSync a pinta (e esvazia a região) antes de o foco
    // procurar a linha.
    flushSync(() => {
      setAnnouncement(null);
    });
    // Na última página o "Carregar mais" some com o foco (WCAG 2.4.3): em toda página, o foco
    // segue para a primeira linha nova, ou para a última da lista se nada chegou. Sem achar a
    // linha pelo `href`, ele volta ao título da tela em vez de cair no `<body>`.
    const target = loaded.at(0) ?? result.data?.pages.flatMap((entry) => entry.data).at(-1);
    const row =
      target === undefined
        ? null
        : rows.current?.querySelector<HTMLAnchorElement>(`a[href="${runPath(target.id)}"]`);
    (row ?? rows.current?.closest("main")?.querySelector<HTMLHeadingElement>("h1"))?.focus();
    // A mudança de foco cancela a fala pendente em alguns leitores: o anúncio vem depois dela.
    if (isMounted()) {
      announceTimer.current = setTimeout(() => {
        setAnnouncement(message);
      }, ANNOUNCE_DELAY_MS);
    }
  };

  const active = hasActiveFilters(filters);
  const items = runs.data?.pages.flatMap((entry) => entry.data) ?? [];
  // Ajuste durante o render, não num efeito: a lista dos filtros novos chegou (do servidor ou do
  // cache) e ainda não foi anunciada.
  if (runs.data !== undefined && announcedKey !== filterKey) {
    setAnnouncedKey(filterKey);
    setAnnouncement(T.listed({ count: items.length, filtered: active, more: runs.hasNextPage }));
  }
  // Sem nada para filtrar, os filtros só atrapalham o estado vazio.
  const showFilters = active || items.length > 0;
  return (
    <>
      {showFilters && <FiltersForm key={filterKey} filters={filters} onApply={onApplyFilters} />}
      {runs.data === undefined ? (
        <FirstPagePending error={runs.error} />
      ) : items.length === 0 ? (
        <EmptyResults filtered={active} />
      ) : (
        <div ref={rows} className="flex flex-col gap-6">
          <RunRows
            runs={items}
            renderExtras={(run) => <RunHistoryExtras run={run} nowMs={nowMs} />}
          />
          {runs.isFetchNextPageError && !isCursorRejected(runs.error) && (
            <FailureNotice error={runs.error} />
          )}
          {runs.hasNextPage && (
            <div className="flex flex-col sm:items-start">
              <Button
                type="button"
                variant="secondary"
                aria-disabled={runs.isFetchingNextPage}
                onClick={() => {
                  void loadMore();
                }}
              >
                {T.loadMore}
              </Button>
            </div>
          )}
        </div>
      )}
      <LiveRegion message={announcement} visuallyHidden />
    </>
  );
}

function FirstPagePending({ error }: { readonly error: Error | null }): ReactElement {
  return error === null ? (
    <p className="flex items-center gap-3 rounded-lg bg-surface p-6 text-fg-muted shadow-card">
      <LoaderCircle aria-hidden="true" className="size-4 flex-none" />
      <span>{T.loading}</span>
    </p>
  ) : (
    <FailureNotice error={error} />
  );
}

function EmptyResults({ filtered }: { readonly filtered: boolean }): ReactElement {
  if (filtered) {
    return (
      <EmptyState title={T.noMatches}>
        <p className="max-w-prose">{T.noMatchesHint}</p>
      </EmptyState>
    );
  }
  return (
    <EmptyState
      title={T.empty}
      illustration={<GoblinIllustration state="vazio" rotationKey="historico" />}
    >
      <p className="max-w-prose">{T.emptyHint}</p>
      <Link to={PATHS.home} className="inline-flex min-h-11 items-center font-semibold">
        {T.goToWorkshop}
      </Link>
    </EmptyState>
  );
}

interface FiltersFormProps {
  readonly filters: HistoryFilters;
  readonly onApply: (filters: HistoryFilters) => void;
}

/**
 * Filtros num `<details>`, aberto quando há filtro ativo. O formulário guarda a escolha até
 * "Aplicar"; a URL é a fonte da verdade, e a `key` recria o formulário quando ela muda.
 */
function FiltersForm({ filters, onApply }: FiltersFormProps): ReactElement {
  const [draft, setDraft] = useState(filters);
  const ids = { recipe: useId(), status: useId(), period: useId() };
  const onSubmit = (event: SubmitEvent<HTMLFormElement>): void => {
    event.preventDefault();
    onApply(draft);
  };
  const activeCount = [filters.recipe, filters.status, filters.period].filter(
    (value) => value !== null,
  ).length;
  return (
    <details
      open={hasActiveFilters(filters)}
      className="rounded-lg bg-surface p-4 shadow-card md:px-6"
    >
      <summary className="flex min-h-11 cursor-pointer items-center justify-between gap-3 font-semibold text-fg">
        <span className="inline-flex items-center gap-2">
          <SlidersHorizontal aria-hidden="true" className="size-4 text-fg-muted" />
          <span>{T.filters}</span>
        </span>
        {activeCount > 0 && (
          <span className="rounded-full bg-info-bg px-3 py-0 text-xs font-semibold text-info-fg tabular-nums">
            {activeCount}
          </span>
        )}
      </summary>
      <form onSubmit={onSubmit} className="mt-3 flex flex-col gap-6 border-t border-line-soft pt-4">
        <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
          <FilterSelect
            id={ids.recipe}
            label={T.recipe}
            value={draft.recipe ?? ""}
            options={[
              { value: "", label: T.anyRecipe },
              ...RECIPE_LIST.map((recipe) => ({ value: recipe.id, label: recipe.title })),
            ]}
            onChange={(value) => {
              setDraft({ ...draft, recipe: RECIPE_LIST.find((r) => r.id === value)?.id ?? null });
            }}
          />
          <FilterSelect
            id={ids.status}
            label={T.status}
            value={draft.status ?? ""}
            options={[
              { value: "", label: T.anyStatus },
              ...RUN_STATUSES.map((status) => ({
                value: status,
                label: TEXT.run.statuses[status],
              })),
            ]}
            onChange={(value) => {
              setDraft({ ...draft, status: RUN_STATUSES.find((s) => s === value) ?? null });
            }}
          />
          <FilterSelect
            id={ids.period}
            label={T.period}
            value={draft.period ?? ""}
            options={[
              { value: "", label: T.anyPeriod },
              ...PERIODS.map((period) => ({ value: period, label: T.periods[period] })),
            ]}
            onChange={(value) => {
              setDraft({ ...draft, period: PERIODS.find((p) => p === value) ?? null });
            }}
          />
        </div>
        <div className="flex flex-wrap items-center gap-4">
          <Button type="submit" variant="secondary">
            {T.apply}
          </Button>
          {hasActiveFilters(filters) && (
            <Link to={PATHS.history} className={buttonClassName({ variant: "tertiary" })}>
              {T.clear}
            </Link>
          )}
        </div>
      </form>
    </details>
  );
}

interface FilterSelectProps {
  readonly id: string;
  readonly label: string;
  readonly value: string;
  readonly options: readonly { readonly value: string; readonly label: string }[];
  readonly onChange: (value: string) => void;
}

function FilterSelect({ id, label, value, options, onChange }: FilterSelectProps): ReactElement {
  return (
    <div className="flex flex-col gap-2">
      <label htmlFor={id} className="text-sm font-semibold text-fg">
        {label}
      </label>
      <select
        id={id}
        value={value}
        onChange={(event) => {
          onChange(event.currentTarget.value);
        }}
      >
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
    </div>
  );
}

function failureOf(error: Error | null): DisplayableFailure {
  return error instanceof ApiError ? error.failure : { kind: "internal" };
}

/** 400 na página seguinte: o cursor é inválido, venceu ou foi emitido para outros filtros. */
function isCursorRejected(error: Error | null): boolean {
  const failure = failureOf(error);
  return failure.kind === "problem" && failure.problem.code === "BAD_REQUEST";
}
