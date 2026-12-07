import { useId, useState, type ReactElement } from "react";

import { Button } from "../components/ui/Button";
import { useLocale } from "../i18n/context";
import { TEXT } from "../text";

const DISMISSED_STORAGE_KEY = "gs-onboarding-dismissed";
const DISMISSED_VALUE = "1";

function readDismissed(): boolean {
  try {
    return window.localStorage.getItem(DISMISSED_STORAGE_KEY) === DISMISSED_VALUE;
  } catch {
    return false;
  }
}

function writeDismissed(): void {
  try {
    window.localStorage.setItem(DISMISSED_STORAGE_KEY, DISMISSED_VALUE);
  } catch {
    // Modo privado ou armazenamento bloqueado: oculta apenas na sessão atual.
  }
}

interface QuickStartStripProps {
  /**
   * Leva o foco a um destino previsível depois de ocultar o guia: sem isto, desmontar o botão
   * derrubaria o foco no `<body>` (WCAG 2.4.3).
   */
  readonly onDismissed?: () => void;
}

/**
 * Faixa horizontal compacta e dispensável de onboarding inicial na Oficina, inspirada em
 * WorkOS/Vercel sem modais nem bloqueio do palco 3D.
 */
export function QuickStartStrip({ onDismissed }: QuickStartStripProps = {}): ReactElement | null {
  useLocale();
  const headingId = useId();
  const [dismissed, setDismissed] = useState<boolean>(readDismissed);

  if (dismissed) {
    return null;
  }

  const { heading, dismiss, steps } = TEXT.home.quickStart;

  const handleDismiss = (): void => {
    writeDismissed();
    setDismissed(true);
    onDismissed?.();
  };

  return (
    <section
      aria-labelledby={headingId}
      className="flex flex-col gap-4 rounded-lg border border-line-soft bg-surface p-4 shadow-card md:p-6"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line-soft pb-3">
        <h2 id={headingId} className="font-display text-lg font-semibold text-fg">
          {heading}
        </h2>
        <Button type="button" variant="tertiary" onClick={handleDismiss}>
          {dismiss}
        </Button>
      </div>
      <ol className="grid grid-cols-1 gap-4 md:grid-cols-3">
        {steps.map((step, index) => (
          <li
            key={index}
            className="flex flex-col gap-2 rounded-lg border border-line-soft bg-surface-sunken p-4"
          >
            <div className="flex items-center gap-2">
              <span
                aria-hidden="true"
                className="inline-flex size-6 flex-none items-center justify-center rounded-full bg-info-bg font-mono text-xs font-semibold text-info-fg"
              >
                {index + 1}
              </span>
              <h3 className="text-base font-semibold text-fg">{step.title}</h3>
            </div>
            <p className="text-sm leading-relaxed text-fg-muted">{step.description}</p>
          </li>
        ))}
      </ol>
    </section>
  );
}
