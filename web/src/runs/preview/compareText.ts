/**
 * Textos do comparador visual antes/depois e do reuso de artefatos na Bancada.
 * Mantidos isolados aqui para unificação posterior em `text.ts` / `en.ts`.
 */
export const COMPARE_TEXT = {
  modeLabel: "Modo de comparação",
  modes: {
    split: "Divisória",
    sideBySide: "Lado a lado",
  },
  beforeBadge: "Antes",
  afterBadge: "Depois",
  beforeAlt: (fileName: string): string => `Original de ${fileName}`,
  afterAlt: (fileName: string): string => `Processado de ${fileName}`,
  sliderLabel: (fileName: string): string => `Divisória entre antes e depois de ${fileName}`,
  sliderValueText: (percent: number): string => `${String(percent)}% antes`,
  comparisonLabel: (fileName: string): string => `Comparação antes e depois de ${fileName}`,
} as const;

export const REUSE_TEXT = {
  trigger: "Usar em outra receita…",
  menuLabel: (fileName: string): string => `Escolher receita para reutilizar ${fileName}`,
  loading: "Preparando arquivo para reuso…",
  uploadPreload: {
    loading: "Carregando arquivo reutilizado.",
    unavailable:
      "Este arquivo reutilizado não está mais disponível ou já expirou. Escolha outro arquivo na Bancada.",
    notReady: "Este arquivo ainda não terminou de ser preparado. Tente novamente em instantes.",
    notice: (fileName: string): string => `Arquivo pronto para uso: ${fileName}.`,
  },
} as const;
