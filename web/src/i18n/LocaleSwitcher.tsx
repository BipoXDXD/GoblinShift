import type { ReactElement } from "react";

import { TEXT } from "../text";
import { useLocale } from "./context";
import type { Locale } from "./locale";

interface LocaleOption {
  readonly id: Locale;
  readonly labelKey: "pt" | "en";
}

const OPTIONS: readonly LocaleOption[] = [
  { id: "pt-BR", labelKey: "pt" },
  { id: "en", labelKey: "en" },
];

const BASE_BUTTON =
  "inline-flex min-h-11 min-w-11 cursor-pointer items-center justify-center rounded-lg px-3 text-sm font-semibold transition";
const ACTIVE_BUTTON = `${BASE_BUTTON} bg-surface-raised text-fg shadow-card`;
const INACTIVE_BUTTON = `${BASE_BUTTON} text-fg-muted hover:text-fg`;

/**
 * Seletor segmentado `PT | EN` no cabeçalho, ao lado do seletor de tema. Troca o idioma sem
 * alterar a URL e mantém alvo mínimo de 44×44 px e contraste WCAG AA nos dois temas.
 */
export function LocaleSwitcher(): ReactElement {
  const { locale, setLocale } = useLocale();
  const T = TEXT.i18n;
  return (
    <div
      role="group"
      aria-label={T.label}
      className="inline-flex items-center gap-1 rounded-lg border border-line-soft bg-surface-sunken p-1"
    >
      {OPTIONS.map(({ id, labelKey }) => {
        const active = locale === id;
        const copy = T[labelKey];
        return (
          <button
            key={id}
            type="button"
            lang={id}
            aria-pressed={active}
            className={active ? ACTIVE_BUTTON : INACTIVE_BUTTON}
            onClick={() => {
              void setLocale(id);
            }}
          >
            <span>{copy.short}</span>
            <span className="sr-only">{` — ${copy.name}`}</span>
          </button>
        );
      })}
    </div>
  );
}
