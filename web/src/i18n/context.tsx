import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useSyncExternalStore,
  type ReactElement,
  type ReactNode,
} from "react";

import { getLocale, initLocale, setLocale, subscribeLocale, type Locale } from "./locale";

export interface LocaleContextValue {
  readonly locale: Locale;
  readonly setLocale: (next: Locale) => Promise<void>;
}

const I18nContext = createContext<LocaleContextValue | null>(null);

/**
 * Provê o idioma ativo e dispara o carregamento sob demanda de `en.ts` caso o navegador ou
 * `localStorage["gs-locale"]` peça inglês na carga inicial.
 */
export function I18nProvider({ children }: { readonly children: ReactNode }): ReactElement {
  const locale = useSyncExternalStore(subscribeLocale, getLocale);
  useEffect(() => {
    void initLocale();
  }, []);
  const value = useMemo<LocaleContextValue>(() => ({ locale, setLocale }), [locale]);
  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

/**
 * Assina mudanças do idioma ativo (`pt-BR` <-> `en`). Funciona dentro de `I18nProvider` e também
 * isolado (como em testes de rotas sem `App`), via `useSyncExternalStore` na store de `locale.ts`.
 */
export function useLocale(): LocaleContextValue {
  const fromContext = useContext(I18nContext);
  const storeLocale = useSyncExternalStore(subscribeLocale, getLocale);
  if (fromContext !== null) {
    return fromContext;
  }
  return { locale: storeLocale, setLocale };
}
