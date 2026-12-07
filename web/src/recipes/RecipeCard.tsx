import { ChevronRight } from "lucide-react";
import type { ReactElement } from "react";
import { Link } from "react-router";

import { useLocale } from "../i18n/context";
import { TEXT } from "../text";
import { recipeOf } from "./registry";
import type { RecipeId } from "./types";

/** Cartão de uma receita que abre a Bancada em `to` (Oficina e página do compartilhamento). */
export function RecipeCard({
  recipeId,
  to,
  sampleTo,
}: {
  readonly recipeId: RecipeId;
  readonly to: string;
  readonly sampleTo?: string;
}): ReactElement {
  useLocale();
  const home = TEXT.home;
  const recipe = recipeOf(recipeId);
  return (
    <li className="relative flex flex-col gap-3 rounded-lg bg-surface p-6 shadow-card transition hover:shadow-float">
      <h3 className="font-display text-xl font-semibold text-fg">{recipe.title}</h3>
      <p className="flex-1 text-fg-muted">{home.summaries[recipeId]}</p>
      <div className="flex flex-wrap items-center justify-between gap-2">
        {/* O link cobre o cartão inteiro (card-link, base.css); o foco aparece no cartão. */}
        <Link to={to} className="card-link inline-flex min-h-11 items-center gap-1 font-semibold">
          {home.openWorkbench}
          {/* O espaço fica fora do sr-only: fora do fluxo, o span perde o espaço inicial,
              e o nome acessível juntava as palavras ("Bancadada"). */}{" "}
          <span className="sr-only">{home.openWorkbenchOf(recipe.title)}</span>
          <ChevronRight aria-hidden="true" className="size-4" />
        </Link>
        {sampleTo !== undefined && (
          /* `relative` + ordem no DOM após `.card-link` o mantém clicável acima de `.card-link::after`
             sem precisar de `z-*` (proibido por `classScale.test.ts`). */
          <Link
            to={sampleTo}
            className="relative inline-flex min-h-11 items-center rounded-lg px-2 text-sm font-semibold text-link"
          >
            {home.tryRecipeSample}{" "}
            <span className="sr-only">{home.tryRecipeSampleOf(recipe.title)}</span>
          </Link>
        )}
      </div>
    </li>
  );
}
