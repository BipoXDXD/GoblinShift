import type { TextCatalog } from "../text";

export type Locale = "pt-BR" | "en";

export const LOCALE_STORAGE_KEY = "gs-locale";

const SUPPORTED_LOCALES: readonly Locale[] = ["pt-BR", "en"];

interface LocaleStorage {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
}

const browserStorage = (): LocaleStorage => window.localStorage;

/** Converte entrada externa (`localStorage`) para um idioma suportado, ou `null` se inválido. */
function parseLocale(value: string | null): Locale | null {
  return SUPPORTED_LOCALES.find((candidate) => candidate === value) ?? null;
}

function readNavigatorLanguage(): string {
  if (typeof navigator === "undefined") {
    return "pt-BR";
  }
  // No Vitest (jsdom), navigator.language padrão no protótipo é "en-US", o que mudaria a suíte
  // inteira para inglês antes de montar o app; se um teste definir navigator.language diretamente
  // (own property ou stubGlobal), respeitamos o valor simulado.
  if (
    import.meta.env.MODE === "test" &&
    navigator.userAgent.includes("jsdom") &&
    !Object.hasOwn(navigator, "language")
  ) {
    return "pt-BR";
  }
  return navigator.language;
}

/**
 * Detecta o idioma inicial: primeiro o valor válido salvo em `gs-locale` (com try/catch), senão
 * `navigator.language` iniciando com `"en"` → `"en"`, caso contrário `"pt-BR"`.
 */
export function detectInitialLocale(
  storage: () => LocaleStorage = browserStorage,
  navigatorLanguage?: string,
): Locale {
  try {
    const stored = parseLocale(storage().getItem(LOCALE_STORAGE_KEY));
    if (stored !== null) {
      return stored;
    }
  } catch {
    // Armazenamento bloqueado (modo privado ou política do navegador): segue pela língua do navegador.
  }
  const language = navigatorLanguage ?? readNavigatorLanguage();
  return language.toLowerCase().startsWith("en") ? "en" : "pt-BR";
}

function writeStoredLocale(storage: () => LocaleStorage, locale: Locale): void {
  try {
    storage().setItem(LOCALE_STORAGE_KEY, locale);
  } catch {
    // Sem armazenamento a escolha vale apenas na sessão atual da página.
  }
}

function syncDocumentLang(locale: Locale): void {
  if (typeof document !== "undefined") {
    document.documentElement.lang = locale;
  }
}

type LocaleListener = () => void;

const listeners = new Set<LocaleListener>();
let targetLocale: Locale = detectInitialLocale();
let activeLocale: Locale = "pt-BR";
let enCatalog: TextCatalog | null = null;
let enLoadPromise: Promise<TextCatalog> | null = null;

if (targetLocale === "pt-BR") {
  syncDocumentLang("pt-BR");
}

function notifyListeners(): void {
  for (const listener of listeners) {
    listener();
  }
}

async function loadEnCatalog(): Promise<TextCatalog> {
  if (enCatalog !== null) {
    return enCatalog;
  }
  enLoadPromise ??= import("./en")
    .then((module) => {
      enCatalog = module.EN_TEXT;
      return module.EN_TEXT;
    })
    .finally(() => {
      enLoadPromise = null;
    });
  return enLoadPromise;
}

/** Carrega o catálogo em inglês sob demanda quando o idioma inicial detectado for `"en"`. */
export async function initLocale(): Promise<Locale> {
  const detected = detectInitialLocale();
  targetLocale = detected;
  if (detected === "pt-BR") {
    activeLocale = "pt-BR";
    syncDocumentLang("pt-BR");
    notifyListeners();
    return "pt-BR";
  }
  await loadEnCatalog();
  if (targetLocale === "en") {
    activeLocale = "en";
    syncDocumentLang("en");
    notifyListeners();
  }
  return activeLocale;
}

if (targetLocale === "en") {
  void initLocale();
}

export function getLocale(): Locale {
  return activeLocale;
}

export function getEnCatalog(): TextCatalog | null {
  return enCatalog;
}

export function subscribeLocale(listener: LocaleListener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/**
 * Troca o idioma ativo sem alterar a URL, persistindo em `gs-locale` e sincronizando `<html lang>`.
 * Carrega `en.ts` sob demanda na primeira troca para inglês.
 */
export async function setLocale(
  next: Locale,
  storage: () => LocaleStorage = browserStorage,
): Promise<void> {
  targetLocale = next;
  writeStoredLocale(storage, next);
  if (next === "pt-BR") {
    activeLocale = "pt-BR";
    syncDocumentLang("pt-BR");
    notifyListeners();
    return;
  }
  await loadEnCatalog();
  if (targetLocale === "en") {
    activeLocale = "en";
    syncDocumentLang("en");
    notifyListeners();
  }
}
