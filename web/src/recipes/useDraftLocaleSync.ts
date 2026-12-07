import { useEffect, useRef } from "react";

import { useLocale } from "../i18n/context";

/**
 * Recalcula o rascunho de validação quando o idioma muda (`pt-BR` <-> `en`), evitando que
 * mensagens de erro em memória permaneçam no idioma anterior sem alterar o comportamento inicial.
 */
export function useDraftLocaleSync(sync: () => void): void {
  const { locale } = useLocale();
  const previousLocale = useRef(locale);
  const syncRef = useRef(sync);

  useEffect(() => {
    syncRef.current = sync;
  });

  useEffect(() => {
    if (previousLocale.current !== locale) {
      previousLocale.current = locale;
      syncRef.current();
    }
  }, [locale]);
}
