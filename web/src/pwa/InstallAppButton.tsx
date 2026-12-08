import { Download } from "lucide-react";
import type { ReactElement, Ref } from "react";

import { Button } from "../components/ui/Button";
import { useLocale } from "../i18n/context";
import { TEXT } from "../text";

export interface InstallAppButtonProps {
  readonly placement: "header" | "footer";
  readonly installing: boolean;
  readonly onClick: () => void;
  readonly buttonRef?: Ref<HTMLButtonElement>;
}

const FOOTER_BUTTON_CLASS =
  "inline-flex min-h-11 cursor-pointer items-center gap-2 font-semibold text-link underline underline-offset-4 hover:decoration-2 aria-disabled:cursor-not-allowed aria-disabled:text-fg-subtle";

/**
 * Botão discreto para instalar o app PWA no cabeçalho (`Button` secundário) ou no rodapé (mesmo
 * visual de link dos itens do rodapé), respeitando o alvo mínimo de 44 px e `aria-disabled`.
 */
export function InstallAppButton({
  placement,
  installing,
  onClick,
  buttonRef,
}: InstallAppButtonProps): ReactElement {
  useLocale();
  const T = TEXT.pwa;
  const label = installing ? T.installing : T.installAction;

  if (placement === "footer") {
    return (
      <button
        ref={buttonRef}
        type="button"
        aria-disabled={installing}
        onClick={() => {
          if (installing) {
            return;
          }
          onClick();
        }}
        className={FOOTER_BUTTON_CLASS}
      >
        <Download aria-hidden="true" className="size-4 flex-none" />
        <span>{label}</span>
      </button>
    );
  }

  return (
    <Button
      ref={buttonRef}
      type="button"
      variant="secondary"
      size="md"
      aria-disabled={installing}
      onClick={onClick}
    >
      <Download aria-hidden="true" className="size-4 flex-none" />
      <span>{label}</span>
    </Button>
  );
}
