import { MoveHorizontal } from "lucide-react";
import { useState, type KeyboardEvent, type PointerEvent, type ReactElement } from "react";

import { ApiError } from "../../api/response";
import { TEXT } from "../../text";
import { useClientTelemetry } from "../../telemetry/TelemetryContext";
import { useStageObservation } from "../../telemetry/useStageObservation";
import type { ResultReference } from "../commands";
import { artifactPreviewPath, artifactSourcePreviewPath } from "./api";
import "./BeforeAfterCompare.css";

const PREVIEW_BOX_PX = 512;
const INITIAL_SPLIT = 50;
const MIN_SPLIT = 0;
const MAX_SPLIT = 100;
const KEY_STEP = 5;
const FINE_KEY_STEP = 1;
const PAGE_KEY_STEP = 10;

type CompareMode = "split" | "side-by-side";
type ImageState = "loading" | "loaded" | "failed";

interface BeforeAfterCompareProps {
  /** Saída processada; as rotas `/preview` e `/source-preview` recebem o id dela. */
  readonly source: ResultReference;
}

/**
 * Comparador visual antes/depois (D18 + ADR 037): dois `<img>` diretos na origem da API, sem
 * Blob nem estilo inline. A posição da divisória passa por `data-split="0..100"` no CSS.
 */
export function BeforeAfterCompare({ source }: BeforeAfterCompareProps): ReactElement {
  const [mode, setMode] = useState<CompareMode>("split");
  const [split, setSplit] = useState<number>(INITIAL_SPLIT);
  const [dragging, setDragging] = useState(false);
  const [beforeState, setBeforeState] = useState<ImageState>("loading");
  const [afterState, setAfterState] = useState<ImageState>("loading");

  useStageObservation({
    telemetry: useClientTelemetry(),
    stage: "result",
    result: afterState === "loaded" ? { outcome: "success" } : null,
    error: afterState === "failed" ? new ApiError({ kind: "network" }) : null,
    recovered: afterState === "loaded",
  });

  if (afterState === "failed") {
    return <p className="text-sm text-fg-muted">{TEXT.run.results.preview.failed}</p>;
  }

  const afterSrc = artifactPreviewPath(source.artifact_id);
  const beforeSrc = artifactSourcePreviewPath(source.artifact_id);

  // Se o source_preview falhar por algum motivo, cai para a prévia simples sem <img> quebrado.
  if (beforeState === "failed") {
    return (
      <img
        src={afterSrc}
        alt={TEXT.run.results.preview.imageAlt(source.file_name)}
        width={PREVIEW_BOX_PX}
        height={PREVIEW_BOX_PX}
        loading="lazy"
        decoding="async"
        className="size-40 rounded-lg bg-surface-sunken object-contain shadow-sunken"
        onLoad={() => {
          setAfterState("loaded");
        }}
        onError={() => {
          setAfterState("failed");
        }}
      />
    );
  }

  const loading = beforeState === "loading" || afterState === "loading";

  const updateFromPointer = (element: HTMLDivElement, clientX: number): void => {
    const rect = element.getBoundingClientRect();
    if (rect.width <= 0) {
      return;
    }
    const ratio = (clientX - rect.left) / rect.width;
    setSplit(clampSplit(Math.round(ratio * MAX_SPLIT)));
  };

  const onPointerDown = (event: PointerEvent<HTMLDivElement>): void => {
    if (event.button !== 0) {
      return;
    }
    setDragging(true);
    try {
      event.currentTarget.setPointerCapture(event.pointerId);
    } catch {
      /* Ignora pointerId sintético em testes sem captura nativa. */
    }
    updateFromPointer(event.currentTarget, event.clientX);
  };

  const onPointerMove = (event: PointerEvent<HTMLDivElement>): void => {
    if (!dragging) {
      return;
    }
    updateFromPointer(event.currentTarget, event.clientX);
  };

  const stopDragging = (): void => {
    setDragging(false);
  };

  const onSliderKeyDown = (event: KeyboardEvent<HTMLDivElement>): void => {
    const step = event.shiftKey ? FINE_KEY_STEP : KEY_STEP;
    let next: number;
    switch (event.key) {
      case "ArrowLeft":
      case "ArrowDown":
        next = split - step;
        break;
      case "ArrowRight":
      case "ArrowUp":
        next = split + step;
        break;
      case "PageDown":
        next = split - PAGE_KEY_STEP;
        break;
      case "PageUp":
        next = split + PAGE_KEY_STEP;
        break;
      case "Home":
        next = MIN_SPLIT;
        break;
      case "End":
        next = MAX_SPLIT;
        break;
      default:
        return;
    }
    event.preventDefault();
    setSplit(clampSplit(next));
  };

  return (
    <div
      role="region"
      aria-label={TEXT.run.results.preview.compare.comparisonLabel(source.file_name)}
      className="flex flex-col gap-3"
    >
      <div
        role="group"
        aria-label={TEXT.run.results.preview.compare.modeLabel}
        className="inline-flex self-start rounded-lg border border-line-soft bg-surface-sunken p-1"
      >
        <ModeButton
          active={mode === "split"}
          onClick={() => {
            setMode("split");
          }}
        >
          {TEXT.run.results.preview.compare.modes.split}
        </ModeButton>
        <ModeButton
          active={mode === "side-by-side"}
          onClick={() => {
            setMode("side-by-side");
          }}
        >
          {TEXT.run.results.preview.compare.modes.sideBySide}
        </ModeButton>
      </div>

      {mode === "split" ? (
        <div
          data-split={String(split)}
          data-dragging={dragging ? "true" : "false"}
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={stopDragging}
          onPointerCancel={stopDragging}
          className="gs-compare-stage relative aspect-square w-full max-w-md overflow-hidden rounded-lg border border-line-soft bg-surface-sunken shadow-sunken"
        >
          <img
            src={afterSrc}
            alt={TEXT.run.results.preview.compare.afterAlt(source.file_name)}
            width={PREVIEW_BOX_PX}
            height={PREVIEW_BOX_PX}
            loading="lazy"
            decoding="async"
            draggable={false}
            className="size-full object-contain"
            onLoad={() => {
              setAfterState("loaded");
            }}
            onError={() => {
              setAfterState("failed");
            }}
          />
          <div className="gs-compare-before">
            <img
              src={beforeSrc}
              alt={TEXT.run.results.preview.compare.beforeAlt(source.file_name)}
              width={PREVIEW_BOX_PX}
              height={PREVIEW_BOX_PX}
              loading="lazy"
              decoding="async"
              draggable={false}
              className="size-full object-contain"
              onLoad={() => {
                setBeforeState("loaded");
              }}
              onError={() => {
                setBeforeState("failed");
              }}
            />
          </div>
          <span className="pointer-events-none absolute top-3 left-3 rounded-full border border-line-soft bg-surface px-3 py-1 text-xs font-semibold text-fg shadow-card">
            {TEXT.run.results.preview.compare.beforeBadge}
          </span>
          <span className="pointer-events-none absolute top-3 right-3 rounded-full border border-line-soft bg-surface px-3 py-1 text-xs font-semibold text-fg shadow-card">
            {TEXT.run.results.preview.compare.afterBadge}
          </span>
          <div aria-hidden="true" className="gs-compare-divider" />
          <div
            role="slider"
            tabIndex={0}
            aria-label={TEXT.run.results.preview.compare.sliderLabel(source.file_name)}
            aria-valuemin={MIN_SPLIT}
            aria-valuemax={MAX_SPLIT}
            aria-valuenow={split}
            aria-valuetext={TEXT.run.results.preview.compare.sliderValueText(split)}
            onKeyDown={onSliderKeyDown}
            className="gs-compare-handle flex size-11 cursor-ew-resize items-center justify-center rounded-full border-2 border-line bg-surface-raised text-fg shadow-float hover:bg-surface-sunken"
          >
            <MoveHorizontal aria-hidden="true" className="size-4" />
          </div>
        </div>
      ) : (
        <div className="grid max-w-2xl gap-4 sm:grid-cols-2">
          <figure className="flex flex-col gap-2 rounded-lg border border-line-soft bg-surface-sunken p-3 shadow-sunken">
            <figcaption className="self-start rounded-full border border-line-soft bg-surface px-3 py-1 text-xs font-semibold text-fg shadow-card">
              {TEXT.run.results.preview.compare.beforeBadge}
            </figcaption>
            <img
              src={beforeSrc}
              alt={TEXT.run.results.preview.compare.beforeAlt(source.file_name)}
              width={PREVIEW_BOX_PX}
              height={PREVIEW_BOX_PX}
              loading="lazy"
              decoding="async"
              className="aspect-square w-full rounded-lg bg-surface object-contain"
              onLoad={() => {
                setBeforeState("loaded");
              }}
              onError={() => {
                setBeforeState("failed");
              }}
            />
          </figure>
          <figure className="flex flex-col gap-2 rounded-lg border border-line-soft bg-surface-sunken p-3 shadow-sunken">
            <figcaption className="self-start rounded-full border border-line-soft bg-surface px-3 py-1 text-xs font-semibold text-fg shadow-card">
              {TEXT.run.results.preview.compare.afterBadge}
            </figcaption>
            <img
              src={afterSrc}
              alt={TEXT.run.results.preview.compare.afterAlt(source.file_name)}
              width={PREVIEW_BOX_PX}
              height={PREVIEW_BOX_PX}
              loading="lazy"
              decoding="async"
              className="aspect-square w-full rounded-lg bg-surface object-contain"
              onLoad={() => {
                setAfterState("loaded");
              }}
              onError={() => {
                setAfterState("failed");
              }}
            />
          </figure>
        </div>
      )}

      {loading && <p className="text-sm text-fg-muted">{TEXT.run.results.preview.loading}</p>}
    </div>
  );
}

interface ModeButtonProps {
  readonly active: boolean;
  readonly onClick: () => void;
  readonly children: string;
}

function ModeButton({ active, onClick, children }: ModeButtonProps): ReactElement {
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={onClick}
      className={
        active
          ? "min-h-11 cursor-pointer rounded-lg bg-primary px-3 py-1 text-sm font-semibold text-on-primary shadow-card transition"
          : "min-h-11 cursor-pointer rounded-lg px-3 py-1 text-sm font-semibold text-fg-muted transition hover:text-fg"
      }
    >
      {children}
    </button>
  );
}

function clampSplit(value: number): number {
  return Math.min(MAX_SPLIT, Math.max(MIN_SPLIT, value));
}
