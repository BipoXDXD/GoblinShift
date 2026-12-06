import { useMutation } from "@tanstack/react-query";
import { ChevronDown, Repeat } from "lucide-react";
import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactElement } from "react";
import { useNavigate } from "react-router";

import { useApiClient } from "../api/ApiClientContext";
import { useIdempotencyKey } from "../api/idempotency";
import { workbenchPath } from "../app/paths";
import { FailureNotice } from "../components/feedback/FailureNotice";
import { Button } from "../components/ui/Button";
import { recipesAccepting } from "../recipes/registry";
import { RECIPE_TITLES } from "../recipes/titles";
import type { RecipeId } from "../recipes/types";
import { TEXT } from "../text";
import { reuseArtifact } from "../upload/api";
import type { ResultReference } from "./commands";

interface ReuseArtifactMenuProps {
  readonly artifact: ResultReference;
  /** Receita da execução atual, para priorizar as demais no menu. */
  readonly currentRecipeId?: string;
}

/**
 * Menu "Usar em outra receita…" para artefatos `output` disponíveis (ADR 007): cria um upload
 * `ready` sem copiar bytes via `POST /api/v1/artifacts/{id}/reuse` e abre a Bancada destino com
 * `?upload=<id>`.
 */
export function ReuseArtifactMenu({
  artifact,
  currentRecipeId,
}: ReuseArtifactMenuProps): ReactElement | null {
  const compatible = compatibleRecipesFor(artifact.file_name, currentRecipeId);
  const client = useApiClient();
  const navigate = useNavigate();
  const idempotency = useIdempotencyKey(artifact.artifact_id);
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const menuId = useId();

  const mutation = useMutation({
    mutationFn: async (targetRecipe: RecipeId) => {
      idempotency.markSent(artifact.artifact_id);
      const upload = await reuseArtifact(client, artifact.artifact_id, {
        idempotencyKey: idempotency.key,
      });
      return { targetRecipe, upload };
    },
    onSuccess: ({ targetRecipe, upload }) => {
      idempotency.rotate();
      setOpen(false);
      void navigate(`${workbenchPath(targetRecipe)}?upload=${encodeURIComponent(upload.id)}`);
    },
    onError: () => {
      setOpen(false);
    },
  });

  useEffect(() => {
    if (!open) {
      return undefined;
    }
    const element = containerRef.current;
    if (element === null) {
      return undefined;
    }
    menuRef.current?.querySelector<HTMLButtonElement>('[role="menuitem"]')?.focus();
    const closeOnOutsidePointer = (event: Event): void => {
      if (event.target instanceof Node && !element.contains(event.target)) {
        setOpen(false);
      }
    };
    const closeOnFocusLeave = (event: FocusEvent): void => {
      const next = event.relatedTarget;
      if (next instanceof Node && !element.contains(next)) {
        setOpen(false);
      }
    };
    const page = element.ownerDocument;
    element.addEventListener("focusout", closeOnFocusLeave);
    page.addEventListener("pointerdown", closeOnOutsidePointer);
    return () => {
      element.removeEventListener("focusout", closeOnFocusLeave);
      page.removeEventListener("pointerdown", closeOnOutsidePointer);
    };
  }, [open]);

  if (compatible.length === 0) {
    return null;
  }

  const toggleMenu = (): void => {
    if (mutation.isPending) {
      return;
    }
    setOpen((current) => !current);
  };

  const onTriggerKeyDown = (event: KeyboardEvent<HTMLButtonElement>): void => {
    if (event.key === "ArrowDown" && !open && !mutation.isPending) {
      event.preventDefault();
      setOpen(true);
    } else if (event.key === "Escape" && open) {
      event.preventDefault();
      setOpen(false);
    }
  };

  const onMenuKeyDown = (event: KeyboardEvent<HTMLDivElement>): void => {
    const items = menuItems(menuRef.current);
    if (items.length === 0) {
      return;
    }
    const currentIndex = items.findIndex((item) => item === event.target);
    switch (event.key) {
      case "Escape":
        event.preventDefault();
        setOpen(false);
        triggerRef.current?.focus();
        break;
      case "ArrowDown":
        event.preventDefault();
        items[(currentIndex + 1) % items.length]?.focus();
        break;
      case "ArrowUp":
        event.preventDefault();
        items[(currentIndex - 1 + items.length) % items.length]?.focus();
        break;
      case "Home":
        event.preventDefault();
        items[0]?.focus();
        break;
      case "End":
        event.preventDefault();
        items.at(-1)?.focus();
        break;
      default:
        break;
    }
  };

  const chooseRecipe = (recipeId: RecipeId): void => {
    if (mutation.isPending) {
      return;
    }
    mutation.mutate(recipeId);
  };

  return (
    <div className="flex flex-col items-start gap-2">
      <div ref={containerRef} className="relative">
        <Button
          ref={triggerRef}
          type="button"
          variant="secondary"
          aria-expanded={open}
          aria-haspopup="menu"
          aria-controls={open ? menuId : undefined}
          aria-disabled={mutation.isPending}
          onKeyDown={onTriggerKeyDown}
          onClick={toggleMenu}
        >
          <Repeat aria-hidden="true" className="size-4" />
          {mutation.isPending ? TEXT.run.results.reuse.loading : TEXT.run.results.reuse.trigger}
          <ChevronDown aria-hidden="true" className="size-4" />
        </Button>
        {open && (
          <div
            ref={menuRef}
            id={menuId}
            role="menu"
            tabIndex={-1}
            aria-label={TEXT.run.results.reuse.menuLabel(artifact.file_name)}
            onKeyDown={onMenuKeyDown}
            className="absolute left-0 z-(--z-menu) mt-2 w-64 max-w-72 rounded-lg border border-line-soft bg-surface-raised p-2 shadow-float sm:right-0 sm:left-auto"
          >
            {compatible.map((recipeId) => (
              <button
                key={recipeId}
                type="button"
                role="menuitem"
                onClick={() => {
                  chooseRecipe(recipeId);
                }}
                className="flex min-h-11 w-full cursor-pointer items-center justify-between gap-2 rounded-lg px-3 py-2 text-left text-sm font-semibold text-fg hover:bg-surface-sunken"
              >
                <span>{RECIPE_TITLES[recipeId]}</span>
              </button>
            ))}
          </div>
        )}
      </div>
      {mutation.error !== null && <FailureNotice error={mutation.error} headingLevel={3} />}
    </div>
  );
}

/** Receitas compatíveis pela extensão do arquivo, priorizando as diferentes da execução atual. */
function compatibleRecipesFor(fileName: string, currentRecipeId?: string): readonly RecipeId[] {
  const compatible = recipesAccepting([fileName]);
  if (currentRecipeId === undefined) {
    return compatible;
  }
  const others = compatible.filter((recipeId) => recipeId !== currentRecipeId);
  const same = compatible.filter((recipeId) => recipeId === currentRecipeId);
  return [...others, ...same];
}

function menuItems(menu: HTMLDivElement | null): readonly HTMLButtonElement[] {
  if (menu === null) {
    return [];
  }
  return [...menu.querySelectorAll<HTMLButtonElement>('[role="menuitem"]')];
}
