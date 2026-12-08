import { useEffect, useId, useRef, type ReactElement } from "react";

import { Button } from "../components/ui/Button";
import { useLocale } from "../i18n/context";
import { TEXT } from "../text";

const INITIAL_FOCUS = "[data-initial-focus]";

export interface InstallIosDialogProps {
  readonly open: boolean;
  readonly onClose: () => void;
}

/**
 * Diálogo modal nativo (`<dialog>`) com os 3 passos para instalar o GoblinShift na Tela de
 * Início pelo Safari no iOS/iPadOS, seguindo o padrão de `ConfirmDialog.tsx`.
 */
export function InstallIosDialog({ open, onClose }: InstallIosDialogProps): ReactElement {
  useLocale();
  const T = TEXT.pwa.iosDialog;
  const dialog = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const bodyId = useId();

  useEffect(() => {
    const element = dialog.current;
    if (element === null) {
      return;
    }
    if (open) {
      if (!element.open) {
        element.showModal();
        element.querySelector<HTMLElement>(INITIAL_FOCUS)?.focus();
      }
      return;
    }
    if (element.open) {
      element.close();
    }
  }, [open]);

  return (
    <dialog
      ref={dialog}
      aria-labelledby={titleId}
      aria-describedby={bodyId}
      onClose={onClose}
      className="m-auto w-full max-w-md rounded-lg border border-line-soft bg-surface p-6 text-fg shadow-dialog"
    >
      <div className="flex flex-col gap-4">
        <h2 id={titleId} className="break-words font-display text-xl font-semibold">
          {T.title}
        </h2>
        <div id={bodyId} className="flex flex-col gap-3 text-fg-muted">
          <p>{T.lead}</p>
          <ol className="list-decimal space-y-2 pl-6 text-fg">
            {T.steps.map((step) => (
              <li key={step}>{step}</li>
            ))}
          </ol>
        </div>
        <div className="flex justify-end">
          <Button type="button" variant="primary" data-initial-focus="" onClick={onClose}>
            {T.close}
          </Button>
        </div>
      </div>
    </dialog>
  );
}
