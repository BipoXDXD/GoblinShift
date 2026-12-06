import { useQuery, type UseQueryResult } from "@tanstack/react-query";
import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type ReactElement,
  type ReactNode,
} from "react";
import { useSearchParams } from "react-router";
import { z } from "zod";

import { useApiClient } from "../api/ApiClientContext";
import { SAMPLE_PARAM, SHARED_PARAM } from "../app/paths";
import {
  CATALOG_QUERY_KEY,
  findCatalogVersion,
  getCatalog,
  type Catalog,
  type CatalogVersion,
} from "../catalog/api";
import { ANNOUNCE_DELAY_MS, LiveRegion } from "../components/a11y/LiveRegion";
import { DangerAlert } from "../components/feedback/DangerAlert";
import { FailureNotice } from "../components/feedback/FailureNotice";
import type { Preset } from "../presets/api";
import {
  acceptsSource,
  recipeOf,
  withoutUploadBoundParameters,
  type RecipeForm,
  type RecipeModule,
} from "../recipes/registry";
import type { RecipeId } from "../recipes/types";
import { TEXT } from "../text";
import { getUpload, type UploadDetails } from "../upload/api";
import type { UploadServices } from "../upload/useUploadBatch";
import { peekDraft, takeDraft, type WorkbenchDraft } from "./draft";
import {
  draftSource,
  sourceFromSearch,
  useParameterSource,
  type ParameterSource,
  type SourceRef,
} from "./parameterSource";
import { Workbench, WorkbenchHeader } from "./Workbench";

interface WorkbenchPageProps {
  readonly recipeId: RecipeId;
  readonly uploadServices: UploadServices;
}

const UPLOAD_PARAM = "upload";
const uploadIdSchema = z.uuid();

function uploadIdFromSearch(search: URLSearchParams): string | null {
  const parsed = uploadIdSchema.safeParse(search.get(UPLOAD_PARAM));
  return parsed.success ? parsed.data : null;
}

/** Rota da Bancada de uma receita do registro (routes.tsx tem uma por receita). */
export function WorkbenchPage({ recipeId, uploadServices }: WorkbenchPageProps): ReactElement {
  const recipe = recipeOf(recipeId);
  const [search, setSearch] = useSearchParams();
  const source = sourceFromSearch(search);
  const uploadId = uploadIdFromSearch(search);
  const sampleRequested = search.get(SAMPLE_PARAM) === "1";
  // Tira o `?exemplo=1` com replace depois que a Bancada pede a amostra: recarregar ou voltar não
  // a carrega de novo. O parâmetro não entra na key, então a Bancada não remonta.
  const clearSampleRequest = useCallback(() => {
    setSearch(
      (current) => {
        const next = new URLSearchParams(current);
        next.delete(SAMPLE_PARAM);
        return next;
      },
      { replace: true },
    );
  }, [setSearch]);
  // A key recria a Bancada ao trocar de origem (preset, execução, upload) e também de receita:
  // cada receita tem a sua rota, mas o React Router não dá key às rotas e reaproveitaria esta
  // página. Assim nada herda arquivos nem parâmetros.
  return (
    <CatalogGate
      key={`${recipe.id}:${source?.kind ?? ""}:${source?.id ?? ""}:${uploadId ?? ""}`}
      recipe={recipe}
      source={source}
      uploadId={uploadId}
      sharedId={search.get(SHARED_PARAM)}
      uploadServices={uploadServices}
      sampleRequested={sampleRequested}
      onSampleRequested={clearSampleRequest}
    />
  );
}

interface CatalogGateProps {
  readonly recipe: RecipeModule;
  /** Preset (`?preset=`) ou execução (`?execucao=`) que pré-preenche os parâmetros. */
  readonly source: SourceRef | null;
  /** Upload pré-carregado (`?upload=<uuid>`) vindo do reuso de artefato. */
  readonly uploadId: string | null;
  /** Compartilhamento (`?compartilhado=`) cujos arquivos a Bancada recebe ao abrir (ADR 064). */
  readonly sharedId: string | null;
  readonly uploadServices: UploadServices;
  /** A URL pediu o arquivo de exemplo (`?exemplo=1`). */
  readonly sampleRequested: boolean;
  readonly onSampleRequested: () => void;
}

/**
 * Defaults e limites da receita vêm de GET /catalog (2.2): a Bancada só abre com a versão do
 * formulário presente no catálogo e no formato que ele conhece.
 *
 * O título fica aqui, acima do que muda entre o "carregando", a falha e a Bancada: se cada etapa
 * tivesse o seu, o `h1` remontaria quando o catálogo chega e o FocusHeading tomaria o foco de quem
 * já estivesse usando a página (o seletor de tema, por exemplo).
 */
function sessionDraftStorage(): Storage {
  return window.sessionStorage;
}

function CatalogGate({
  recipe,
  source,
  uploadId,
  sharedId,
  uploadServices,
  sampleRequested,
  onSampleRequested,
}: CatalogGateProps): ReactElement {
  const client = useApiClient();
  const loaded = useParameterSource(source);
  const uploadQuery = useQuery({
    queryKey: ["uploads", uploadId, "preload"] as const,
    queryFn: ({ signal }) => {
      if (uploadId === null) {
        throw new Error("upload ausente: a consulta só roda com um");
      }
      return getUpload(client, uploadId, signal);
    },
    enabled: uploadId !== null,
    retry: false,
    gcTime: 0,
  });
  const [restoredDraft] = useState<WorkbenchDraft | null>(() =>
    source === null
      ? peekDraft(sessionDraftStorage, {
          recipeId: recipe.id,
          recipeVersion: String(recipe.version),
          nowMs: Date.now(),
        })
      : null,
  );
  useEffect(() => {
    // Apaga sempre qualquer rascunho ao entrar (com ou sem ?preset=/?execucao=), fora do render
    // para que o StrictMode não descarte o rascunho antes da montagem.
    takeDraft(sessionDraftStorage, recipe.id, String(recipe.version), Date.now());
  }, [recipe.id, recipe.version]);
  const catalog = useQuery({
    queryKey: CATALOG_QUERY_KEY,
    queryFn: ({ signal }) => getCatalog(client, signal),
    // Muda só com um deploy; o navegador revalida pelo ETag a cada carga da página.
    staleTime: Infinity,
  });
  const preload = resolvePreloadedUpload(uploadId, uploadQuery);
  const effectiveUploadServices = useMemo<UploadServices>(
    () =>
      preload.upload === undefined
        ? uploadServices
        : { ...uploadServices, preloadedUpload: preload.upload },
    [uploadServices, preload.upload],
  );
  const effectiveSource: SourceRef | null =
    source ?? (restoredDraft === null ? null : { kind: "draft", id: recipe.id });
  const { announcement, body } = gateBody({
    recipe,
    source,
    uploadId,
    sharedId,
    uploadServices: effectiveUploadServices,
    sampleRequested,
    onSampleRequested,
    catalog,
    loaded,
    uploadPending: uploadId !== null && uploadQuery.isPending,
    preload,
    restoredDraft,
  });
  return (
    <SourceAnnouncer
      hasRegion={effectiveSource !== null || uploadId !== null}
      message={announcement}
    >
      <div className="flex flex-col gap-8">
        <WorkbenchHeader title={TEXT.workbench.title(recipe.title)} />
        {body}
      </div>
    </SourceAnnouncer>
  );
}

interface PreloadedUploadResolution {
  readonly upload: UploadDetails | undefined;
  readonly notice: ReactNode;
  readonly announcement: string | null;
}

interface GateBodyInput extends CatalogGateProps {
  readonly catalog: UseQueryResult<Catalog>;
  readonly loaded: UseQueryResult<ParameterSource>;
  readonly uploadPending: boolean;
  readonly preload: PreloadedUploadResolution;
  readonly restoredDraft: WorkbenchDraft | null;
}

/** O que vai abaixo do título: carregando, falha da receita ou a Bancada, e o aviso a anunciar. */
function gateBody({
  recipe,
  source,
  sharedId,
  uploadServices,
  sampleRequested,
  onSampleRequested,
  catalog,
  loaded,
  uploadPending,
  preload,
  restoredDraft,
}: GateBodyInput): {
  readonly announcement: string | null;
  readonly body: ReactNode;
} {
  const sourcePending = source !== null && loaded.isPending;
  if (catalog.data === undefined || sourcePending || uploadPending) {
    return {
      announcement: null,
      body:
        catalog.data === undefined ? (
          <CatalogPending error={catalog.error} />
        ) : (
          <p className="text-fg-muted">
            {sourcePending
              ? source.kind === "run"
                ? TEXT.history.loadingRun
                : TEXT.presets.loadingPreset
              : TEXT.run.results.reuse.uploadPreload.loading}
          </p>
        ),
    };
  }
  const version = findCatalogVersion(catalog.data, recipe.id, recipe.version);
  const form = version === null ? null : recipe.formFor(version);
  if (form === null) {
    return {
      announcement: null,
      body: (
        <p
          role="alert"
          className="rounded-lg border-l-4 border-danger-accent bg-danger-bg p-4 font-semibold text-danger-fg"
        >
          {TEXT.workbench.recipeUnavailable}
        </p>
      ),
    };
  }
  const hasOrigin = source !== null || restoredDraft !== null;
  const activeSource =
    source !== null
      ? (loaded.data ?? null)
      : restoredDraft === null
        ? null
        : draftSource(restoredDraft);
  const prefilled =
    !hasOrigin || version === null
      ? { form, notice: null, announcement: null, preset: null }
      : prefilledForm({
          recipe,
          version,
          fallback: form,
          source: activeSource,
          error: source === null ? null : loaded.error,
        });
  const combinedNotice = combineNotices(prefilled.notice, preload.notice);
  const combinedAnnouncement =
    [prefilled.announcement, preload.announcement].filter((part) => part !== null).join(" ") ||
    null;
  return {
    announcement: combinedAnnouncement,
    body: (
      <Workbench
        recipe={recipe}
        form={prefilled.form}
        systemPresets={version?.system_presets ?? []}
        formWith={(defaults) =>
          version === null
            ? null
            : recipe.formFor({ ...version, defaults: { ...version.defaults, ...defaults } })
        }
        notice={combinedNotice}
        sourcePreset={prefilled.preset}
        sharedId={sharedId}
        uploadServices={uploadServices}
        sampleRequested={sampleRequested}
        onSampleRequested={onSampleRequested}
      />
    ),
  };
}

interface SourceAnnouncerProps {
  readonly hasRegion: boolean;
  /** O aviso de origem a anunciar; `null` enquanto ele não existe. */
  readonly message: string | null;
  readonly children: ReactNode;
}

/**
 * Anuncia o aviso de origem (WCAG 4.1.3). O leitor de tela só lê a mudança numa região viva que já
 * conhecia, e o parágrafo do aviso nasce junto com a Bancada: a região fica aqui, no mesmo lugar em
 * todas as etapas, montada vazia desde o "Carregando". O texto entra `ANNOUNCE_DELAY_MS` depois de
 * mudar, para que também a Bancada que abre direto do cache tenha a região vazia antes do aviso.
 */
function SourceAnnouncer({ hasRegion, message, children }: SourceAnnouncerProps): ReactElement {
  const [announced, setAnnounced] = useState<string | null>(null);
  useEffect(() => {
    const timer = setTimeout(() => {
      setAnnounced(message);
    }, ANNOUNCE_DELAY_MS);
    return () => {
      clearTimeout(timer);
    };
  }, [message]);
  return (
    <>
      {children}
      {hasRegion && <LiveRegion message={announced} visuallyHidden />}
    </>
  );
}

interface PrefillSources {
  readonly recipe: RecipeModule;
  readonly version: CatalogVersion;
  /** O formulário com os defaults do catálogo, para quando a origem não abre. */
  readonly fallback: RecipeForm;
  readonly source: ParameterSource | null;
  readonly error: Error | null;
}

/**
 * O formulário com os parâmetros da origem no lugar dos defaults do catálogo, e o aviso de onde
 * vieram. Origem que não abre (falha, outra receita, parâmetros apagados pela retenção, formato
 * desconhecido) deixa os padrões, com o motivo.
 */
function prefilledForm({ recipe, version, fallback, source, error }: PrefillSources): {
  readonly form: RecipeForm;
  readonly notice: ReactNode;
  /** O texto do aviso de origem, para a região viva; a falha já sai num `alert`. */
  readonly announcement: string | null;
  /** O preset da origem, só quando os parâmetros dele foram aplicados ao formulário. */
  readonly preset: Preset | null;
} {
  if (source === null) {
    return {
      form: fallback,
      notice: error === null ? null : <FailureNotice error={error} />,
      announcement: null,
      preset: null,
    };
  }
  const olderVersion = source.recipeVersion !== recipe.version;
  const sameRecipe = acceptsSource(recipe, source);
  if (!sameRecipe) {
    return source.wrongRecipeNotice === ""
      ? { form: fallback, notice: null, announcement: null, preset: null }
      : withNotice(fallback, source.wrongRecipeNotice);
  }
  if (source.stored.kind === "gone") {
    return withNotice(fallback, source.stored.notice);
  }
  const reusable = withoutUploadBoundParameters(recipe, source.stored.parameters);
  const form = recipe.formFor({
    ...version,
    defaults: { ...version.defaults, ...reusable.parameters },
  });
  if (form === null) {
    return source.wrongRecipeNotice === ""
      ? { form: fallback, notice: null, announcement: null, preset: null }
      : withNotice(fallback, source.wrongRecipeNotice);
  }
  const notices = [
    source.loadedNotice,
    ...(olderVersion ? [TEXT.workbench.olderVersionLoaded(source.recipeVersion)] : []),
    ...(reusable.dropped ? [TEXT.workbench.uploadBoundDropped] : []),
  ];
  return withNotice(form, notices.join(" "), source.preset);
}

function withNotice(
  form: RecipeForm,
  text: string,
  preset: Preset | null = null,
): {
  readonly form: RecipeForm;
  readonly notice: ReactNode;
  readonly announcement: string;
  readonly preset: Preset | null;
} {
  return { form, notice: <SourceNotice>{text}</SourceNotice>, announcement: text, preset };
}

/**
 * O aviso visível de onde vieram os parâmetros, no lugar do "carregando". Não é região viva: quem
 * o anuncia é o SourceAnnouncer, que já existia antes de ele aparecer.
 */
function SourceNotice({ children }: { readonly children: ReactNode }): ReactElement {
  return <p className="max-w-prose rounded-lg bg-info-bg p-4 text-info-fg">{children}</p>;
}

/** Enquanto não há catálogo: carregando, sem login (aviso, não erro) ou a falha em texto. */
function CatalogPending({ error }: { readonly error: Error | null }): ReactElement {
  return error === null ? (
    <p className="text-fg-muted">{TEXT.workbench.loadingCatalog}</p>
  ) : (
    <FailureNotice error={error} />
  );
}

function resolvePreloadedUpload(
  uploadId: string | null,
  uploadQuery: UseQueryResult<UploadDetails>,
): PreloadedUploadResolution {
  if (uploadId === null || uploadQuery.isPending) {
    return { upload: undefined, notice: null, announcement: null };
  }
  if (uploadQuery.error !== null) {
    return {
      upload: undefined,
      notice: (
        <FailureNotice
          error={uploadQuery.error}
          messages={{
            NOT_FOUND: TEXT.run.results.reuse.uploadPreload.unavailable,
            GONE: TEXT.run.results.reuse.uploadPreload.unavailable,
            STATE_CONFLICT: TEXT.run.results.reuse.uploadPreload.unavailable,
          }}
        />
      ),
      announcement: null,
    };
  }
  const upload = uploadQuery.data;
  if (upload.availability !== "available" || upload.state === "failed") {
    return {
      upload: undefined,
      notice: (
        <DangerAlert>
          <p className="font-semibold">{TEXT.run.results.reuse.uploadPreload.unavailable}</p>
        </DangerAlert>
      ),
      announcement: null,
    };
  }
  if (upload.state !== "ready") {
    return {
      upload: undefined,
      notice: (
        <DangerAlert>
          <p className="font-semibold">{TEXT.run.results.reuse.uploadPreload.notReady}</p>
        </DangerAlert>
      ),
      announcement: null,
    };
  }
  const text = TEXT.run.results.reuse.uploadPreload.notice(upload.name ?? upload.id);
  return {
    upload,
    notice: <SourceNotice>{text}</SourceNotice>,
    announcement: text,
  };
}

function combineNotices(first: ReactNode, second: ReactNode): ReactNode {
  if (first !== null && second !== null) {
    return (
      <div className="flex flex-col gap-4">
        {first}
        {second}
      </div>
    );
  }
  return first ?? second;
}
