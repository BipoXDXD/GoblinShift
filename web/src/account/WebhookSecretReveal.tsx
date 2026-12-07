import { Check, Copy, TriangleAlert } from "lucide-react";
import { useEffect, useId, useRef, type ReactElement } from "react";

import { LiveRegion } from "../components/a11y/LiveRegion";
import { Button } from "../components/ui/Button";
import { TEXT } from "../text";
import { useCopyToClipboard } from "./useCopyToClipboard";

const T = TEXT.account.webhooks;

export interface RevealedWebhookSecret {
  readonly mode: "created" | "rotated";
  readonly url: string;
  readonly secretPrefix: string;
  readonly signingSecret: string;
}

interface WebhookSecretRevealProps {
  readonly revealed: RevealedWebhookSecret;
  readonly onDone: () => void;
}

/**
 * Segredo de assinatura HMAC (`whsec_…`) mostrado uma única vez: vive só no estado da seção
 * (nunca em storage, cache, URL ou log) e some ao clicar em "Já copiei" ou ao sair da tela.
 */
export function WebhookSecretReveal({ revealed, onDone }: WebhookSecretRevealProps): ReactElement {
  const headingId = useId();
  const fieldId = useId();
  const warningId = useId();
  const heading = useRef<HTMLHeadingElement>(null);
  const { state: copy, copy: copyText } = useCopyToClipboard();
  useEffect(() => {
    heading.current?.focus();
  }, []);

  const title = revealed.mode === "created" ? T.secretCreatedHeading : T.secretRotatedHeading;

  return (
    <section
      aria-labelledby={headingId}
      className="flex flex-col gap-4 rounded-lg border-l-4 border-success-fg bg-success-bg p-6 text-success-fg"
    >
      <h3 id={headingId} ref={heading} tabIndex={-1} className="break-all font-semibold">
        {title}: <span className="font-mono">{revealed.url}</span>
      </h3>
      <p id={warningId} className="flex items-start gap-2 font-semibold">
        <TriangleAlert aria-hidden="true" className="mt-1 size-4 flex-none" />
        {T.secretWarning}
      </p>
      <div className="flex flex-col gap-2">
        <label htmlFor={fieldId} className="text-sm font-semibold">
          {T.secretLabel}
        </label>
        <input
          id={fieldId}
          readOnly
          value={revealed.signingSecret}
          aria-describedby={warningId}
          autoComplete="off"
          spellCheck={false}
          className="font-mono"
          onFocus={(event) => {
            event.currentTarget.select();
          }}
        />
      </div>
      <div className="flex flex-col gap-3 sm:flex-row">
        <Button
          type="button"
          variant="secondary"
          onClick={() => void copyText(revealed.signingSecret)}
        >
          {copy === "copied" ? (
            <Check aria-hidden="true" className="size-4" />
          ) : (
            <Copy aria-hidden="true" className="size-4" />
          )}
          {T.copySecret}
        </Button>
        <Button type="button" variant="tertiary" onClick={onDone}>
          {T.secretDone}
        </Button>
      </div>
      <LiveRegion message={copy === "copied" ? T.secretCopied : null} />
      <LiveRegion message={copy === "failed" ? T.secretCopyFailed : null} politeness="assertive" />
    </section>
  );
}
