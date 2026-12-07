import { useId, type ReactElement } from "react";

import type { SystemPreset } from "../catalog/api";
import { Button } from "../components/ui/Button";
import { TEXT } from "../text";

const PRESET_NAME_KEYS: ReadonlyMap<string, keyof typeof TEXT.workbench.systemPresets.names> =
  new Map([
    ["podcast-mp3-mono", "podcast-mp3-mono"],
    ["storyboard-3x3-webp", "storyboard-3x3-webp"],
    ["clip-webm-720p", "clip-webm-720p"],
    ["audio-lossless-flac", "audio-lossless-flac"],
  ]);

/** Nome exibido do ajuste pronto: traduzido por chave quando conhecido, senão o do catálogo. */
export function systemPresetName(preset: Pick<SystemPreset, "key" | "name">): string {
  const key = PRESET_NAME_KEYS.get(preset.key);
  return key === undefined ? preset.name : TEXT.workbench.systemPresets.names[key];
}

interface SystemPresetsProps {
  readonly presets: readonly SystemPreset[];
  readonly onApply: (preset: SystemPreset) => void;
}

/**
 * Os ajustes prontos da versão (D3), numa linha de botões acima do formulário. Aplicar só preenche
 * o formulário: não grava nada e não cria preset. Sem ajustes, não ocupa espaço.
 */
export function SystemPresets({ presets, onApply }: SystemPresetsProps): ReactElement | null {
  const titleId = useId();
  const hintId = useId();
  if (presets.length === 0) {
    return null;
  }
  return (
    <div
      role="group"
      aria-labelledby={titleId}
      aria-describedby={hintId}
      className="flex flex-col gap-2"
    >
      <h3 id={titleId} className="text-base font-semibold text-fg">
        {TEXT.workbench.systemPresets.title}
      </h3>
      <p id={hintId} className="max-w-prose text-sm leading-relaxed text-fg-muted">
        {TEXT.workbench.systemPresets.hint}
      </p>
      <div className="flex flex-wrap gap-2">
        {presets.map((preset) => (
          <Button
            key={preset.key}
            type="button"
            variant="secondary"
            onClick={() => {
              onApply(preset);
            }}
          >
            {systemPresetName(preset)}
          </Button>
        ))}
      </div>
    </div>
  );
}
