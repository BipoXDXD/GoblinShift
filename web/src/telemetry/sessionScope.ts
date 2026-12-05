import type { QueryClient } from "@tanstack/react-query";

import { ME_QUERY_KEY, type Me } from "../account/api";

/** Subscrição independente: não muda o cache nem lê/envia dados pessoais para analytics. */
export function watchTelemetrySession(
  queryClient: QueryClient,
  onChange: (initialConfirmation: boolean) => void,
): () => void {
  const readIdentity = (): string | null | undefined => {
    const me = queryClient.getQueryData<Me | null>(ME_QUERY_KEY);
    return me === null ? null : me?.id;
  };
  let previous = readIdentity();
  let awaitingInitialIdentity = previous === undefined;
  return queryClient.getQueryCache().subscribe(() => {
    const next = readIdentity();
    if (previous !== next) {
      const confirmation =
        awaitingInitialIdentity && previous === undefined && next !== null && next !== undefined;
      awaitingInitialIdentity = false;
      previous = next;
      onChange(confirmation);
    }
  });
}
