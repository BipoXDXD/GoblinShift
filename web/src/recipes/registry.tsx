import type { ReactElement } from "react";

import type { CatalogVersion } from "../catalog/api";
import type { FormField } from "../components/a11y/ErrorSummary";
import { inputLimitsOf, type InputLimits } from "../catalog/inputLimits";
import { CsvJanitorFields } from "./csv-janitor/CsvJanitorFields";
import { csvJanitorField, parseCsvJanitor } from "./csv-janitor/schema";
import { csvJanitorSettings } from "./csv-janitor/settings";
import { DownloadsDetoxFields } from "./downloads-detox/DownloadsDetoxFields";
import { downloadsDetoxField, parseDownloadsDetox } from "./downloads-detox/schema";
import { downloadsDetoxSettings } from "./downloads-detox/settings";
import { ImageForgeFields } from "./image-forge/ImageForgeFields";
import { PdfPressFields } from "./pdf-press/PdfPressFields";
import { parsePdfPress, pdfPressField } from "./pdf-press/schema";
import { pdfPressSettings } from "./pdf-press/settings";
import { imageForgeField, parseImageForge } from "./image-forge/schema";
import { imageForgeSettings } from "./image-forge/settings";
import { MediaMillFields } from "./media-mill/MediaMillFields";
import { mediaMillField, parseMediaMill } from "./media-mill/schema";
import { mediaMillSettings } from "./media-mill/settings";
import { RECIPE_TITLES } from "./titles";
import type {
  RecipeDraft,
  RecipeFieldsProps,
  RecipeFormProps,
  RecipeFormVersion,
  RecipeId,
} from "./types";

/** Formulário de uma receita já ligado aos defaults e limites da versão no catálogo. */
export interface RecipeForm {
  readonly initialDraft: RecipeDraft<RecipeId>;
  readonly inputLimits: InputLimits;
  readonly renderFields: (props: RecipeFormProps<RecipeId>) => ReactElement;
}

/** O que a Bancada precisa de cada receita: o formulário escrito à mão e como apontar seus erros. */
export interface RecipeModule<K extends RecipeId = RecipeId> {
  readonly id: K;
  readonly version: RecipeFormVersion<K>;
  readonly title: string;
  /** Atributo `accept` do input de arquivos; `null` aceita qualquer tipo. */
  readonly accept: string | null;
  /** A ordem das entradas muda o resultado (merge do PDF Press): a lista mostra a posição. */
  readonly numberedInputs?: true;
  /** `null` quando o catálogo não traz a versão num formato que o formulário conheça. */
  readonly formFor: (version: CatalogVersion) => RecipeForm | null;
  /** Controle (id e rótulo) de um caminho relativo a `parameters`; `null` se não for um campo. */
  readonly fieldFor: (path: readonly string[]) => FormField | null;
  /**
   * Parâmetros que citam uploads da execução (o `select` do PDF Press): só valem com aqueles
   * arquivos, então um preset ou uma execução reusada abre sem eles, no default.
   */
  readonly uploadBoundParameters?: readonly string[];
  /** Versões anteriores cujos parâmetros este formulário aceita como estão, sobre os defaults da
   * versão atual (a atual é superconjunto delas): um preset ou execução da v1 abre na Bancada da v2. */
  readonly reusableVersions?: readonly number[];
}

interface FormParts<K extends RecipeId, S> {
  readonly settingsOf: (version: CatalogVersion) => S | null;
  readonly initialDraft: (settings: S) => RecipeDraft<K>;
  readonly Fields: (props: RecipeFieldsProps<K, S>) => ReactElement;
}

function catalogForm<K extends RecipeId, S>({
  settingsOf,
  initialDraft,
  Fields,
}: FormParts<K, S>): (version: CatalogVersion) => RecipeForm | null {
  return (version) => {
    const settings = settingsOf(version);
    const inputLimits = inputLimitsOf(version);
    if (settings === null || inputLimits === null) {
      return null;
    }
    return {
      initialDraft: initialDraft(settings),
      inputLimits,
      renderFields: ({ errors, onDraftChange, inputs }) => (
        <Fields settings={settings} errors={errors} onDraftChange={onDraftChange} inputs={inputs} />
      ),
    };
  };
}

// Um formulário por recipe_id da spec: uma receita nova na API quebra o build aqui até ganhar o
// dela.
const RECIPES: { readonly [K in RecipeId]: RecipeModule<K> } = {
  "csv-janitor": {
    id: "csv-janitor",
    version: 3,
    reusableVersions: [1, 2],
    title: RECIPE_TITLES["csv-janitor"],
    accept: ".csv,text/csv",
    formFor: catalogForm({
      settingsOf: csvJanitorSettings,
      initialDraft: (settings) => parseCsvJanitor(settings.defaults, settings.limits),
      Fields: CsvJanitorFields,
    }),
    fieldFor: csvJanitorField,
  },
  "image-forge": {
    id: "image-forge",
    version: 3,
    title: RECIPE_TITLES["image-forge"],
    // MPO (fotos de celular) costuma vir com extensão .jpg; .mpo cobre o resto (1.2). WebP e GIF
    // estáticos entram na v2+; a animação é recusada no executor.
    accept: ".jpg,.jpeg,.png,.mpo,.webp,.gif,image/jpeg,image/png,image/webp,image/gif",
    // A v3 é superconjunto de v1 e v2 (catalog/image_forge_v3.py): mesmos campos base e defaults.
    reusableVersions: [1, 2],
    formFor: catalogForm({
      settingsOf: imageForgeSettings,
      initialDraft: (settings) => parseImageForge(settings.defaults, settings),
      Fields: ImageForgeFields,
    }),
    fieldFor: imageForgeField,
  },
  "downloads-detox": {
    id: "downloads-detox",
    version: 3,
    reusableVersions: [1, 2],
    title: RECIPE_TITLES["downloads-detox"],
    // Aceita tipos variados e classifica pelo conteúdo (1.4); recusa o que não reconhece.
    accept: null,
    formFor: catalogForm({
      settingsOf: downloadsDetoxSettings,
      initialDraft: (settings) => parseDownloadsDetox(settings.defaults, settings),
      Fields: DownloadsDetoxFields,
    }),
    fieldFor: downloadsDetoxField,
  },
  "pdf-press": {
    id: "pdf-press",
    version: 3,
    reusableVersions: [1, 2],
    title: RECIPE_TITLES["pdf-press"],
    // A assinatura %PDF- é conferida no executor; aqui é só o filtro da janela de arquivos.
    accept: ".pdf,application/pdf",
    numberedInputs: true,
    formFor: catalogForm({
      settingsOf: pdfPressSettings,
      initialDraft: (settings) => parsePdfPress(settings.defaults, settings, []),
      Fields: PdfPressFields,
    }),
    fieldFor: pdfPressField,
    uploadBoundParameters: ["select"],
  },
  "media-mill": {
    id: "media-mill",
    version: 3,
    title: RECIPE_TITLES["media-mill"],
    // Só os contêineres da allowlist (1.5); o conteúdo é conferido pelo ffprobe no executor.
    accept: ".mp4,.mov,.webm,video/mp4,video/quicktime,video/webm",
    // A v3 é superconjunto de v1 e v2 (catalog/media_mill_v3.py): mesmos campos base e defaults.
    reusableVersions: [1, 2],
    formFor: catalogForm({
      settingsOf: mediaMillSettings,
      initialDraft: (settings) => parseMediaMill(settings.defaults, settings),
      Fields: MediaMillFields,
    }),
    fieldFor: mediaMillField,
  },
};

/**
 * Os parâmetros sem os que citam uploads, e se algum foi descartado (só conta o que tinha valor:
 * `null` já é o default).
 */
export function withoutUploadBoundParameters(
  recipe: RecipeModule,
  parameters: Readonly<Record<string, unknown>>,
): { readonly parameters: Record<string, unknown>; readonly dropped: boolean } {
  const bound = new Set(recipe.uploadBoundParameters ?? []);
  const kept = Object.entries(parameters).filter(([key]) => !bound.has(key));
  const dropped = Object.entries(parameters).some(
    ([key, value]) => bound.has(key) && value !== null,
  );
  return { parameters: Object.fromEntries(kept), dropped };
}

/** O que basta de uma receita para decidir se ela abre uma origem (preset ou execução). */
interface SourceTarget {
  readonly id: string;
  readonly version: number;
  readonly reusableVersions?: readonly number[];
}

/**
 * A origem abre no formulário da receita: mesmo id, e versão igual à atual ou uma das anteriores
 * que a receita declara reaproveitar.
 */
export function acceptsSource(
  recipe: SourceTarget,
  source: { readonly recipeId: string; readonly recipeVersion: number },
): boolean {
  if (source.recipeId !== recipe.id) {
    return false;
  }
  return (
    source.recipeVersion === recipe.version ||
    (recipe.reusableVersions ?? []).includes(source.recipeVersion)
  );
}

/** Receitas na ordem de exibição. */
export const RECIPE_LIST: readonly RecipeModule[] = Object.values(RECIPES);

const BY_ID: ReadonlyMap<string, RecipeModule> = new Map(
  RECIPE_LIST.map((recipe) => [recipe.id, recipe]),
);

export function findRecipe(id: string): RecipeModule | null {
  return BY_ID.get(id) ?? null;
}

/**
 * As receitas cujo `accept` cobre todos os nomes, pela extensão (o compartilhamento só tem os
 * nomes antes de abrir a Bancada). `accept: null` (Downloads Detox) aceita qualquer arquivo.
 */
export function recipesAccepting(names: readonly string[]): RecipeId[] {
  return RECIPE_LIST.filter((recipe) => {
    if (recipe.accept === null) {
      return true;
    }
    const extensions = new Set(recipe.accept.split(",").filter((entry) => entry.startsWith(".")));
    return names.every((name) => extensions.has(extensionOf(name)));
  }).map((recipe) => recipe.id);
}

function extensionOf(name: string): string {
  const dot = name.lastIndexOf(".");
  return dot <= 0 ? "" : name.slice(dot).toLowerCase();
}

/** A receita de um id já conferido (a rota da Bancada de cada receita). */
export function recipeOf(id: RecipeId): RecipeModule {
  return RECIPES[id];
}
