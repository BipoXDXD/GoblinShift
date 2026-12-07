import { Info } from "lucide-react";
import { useEffect, useMemo, type ReactElement } from "react";
import { useLocation } from "react-router";

import { FocusHeading } from "../components/a11y/FocusHeading";
import { useLocale } from "../i18n/context";
import { TEXT } from "../text";
import { LegalDocument, sectionsOf } from "./LegalDocument";
import { parseMarkdown, type Block } from "./markdown";

interface LegalPageProps {
  /** Título da tela quando o texto não começa por um `#`. */
  readonly fallbackTitle: string;
  /** Conteúdo do arquivo de docs/legal/, importado no build (`?raw`). */
  readonly markdown: string;
}

/**
 * Termos de Uso e Aviso de Privacidade, lidos de docs/legal/: o repositório é a fonte única, e o
 * texto que a pessoa aceita é o mesmo que está versionado.
 */
export function LegalPage({ fallbackTitle, markdown }: LegalPageProps): ReactElement {
  const { locale } = useLocale();
  const { title, blocks } = useMemo(() => splitTitle(parseMarkdown(markdown)), [markdown]);
  const sections = useMemo(() => sectionsOf(blocks), [blocks]);
  const { hash } = useLocation();
  // Link de fora para uma seção (#secao-...): o foco e a rolagem vão ao h2 dela, não ao título da
  // tela. A rota é lazy, então a rolagem nativa do navegador chega antes do texto existir.
  // Âncora que não existe mais cai no h1, como uma entrada sem âncora.
  const target = sections.find((section) => `#${section.anchor}` === hash)?.anchor;
  useEffect(() => {
    if (target !== undefined) {
      document.getElementById(target)?.focus();
    }
  }, [target]);
  const ptAttr = locale === "en" ? { lang: "pt-BR" as const } : {};
  return (
    <article className="mx-auto flex w-full max-w-3xl flex-col gap-6">
      <FocusHeading {...ptAttr} takesFocus={target === undefined}>
        {title ?? fallbackTitle}
      </FocusHeading>
      {locale === "en" && (
        <div
          role="note"
          className="flex gap-3 rounded-lg border-l-4 border-warning-accent bg-warning-bg p-4 text-warning-fg"
        >
          <Info aria-hidden="true" className="mt-1 size-4 flex-none" />
          <p className="max-w-prose text-sm">{TEXT.legal.portugueseBindingNotice}</p>
        </div>
      )}
      <LegalDocument {...ptAttr} blocks={blocks} sections={sections} />
    </article>
  );
}

/** O primeiro `#` vira o `h1` da tela; o resto segue como no arquivo. */
function splitTitle(blocks: readonly Block[]): { title: string | null; blocks: readonly Block[] } {
  const [first, ...rest] = blocks;
  if (first?.kind !== "heading" || first.level !== 1) {
    return { title: null, blocks };
  }
  const title = first.inlines.map((inline) => (inline.kind === "text" ? inline.text : "")).join("");
  return { title, blocks: rest };
}
