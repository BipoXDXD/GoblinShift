import type { QueryClient } from "@tanstack/react-query";

import { ME_QUERY_KEY, type Me } from "../account/api";

/** Subscrição independente: não muda o cache nem lê/envia dados pessoais para analytics. */
export function watchTelemetrySession(queryClient: QueryClient, onChange: () => void): () => void {
  const readIdentity = (): string | null | undefined =>
    queryClient.getQueryData<Me | null>(ME_QUERY_KEY)?.id;
  let previous = readIdentity();
  return queryClient.getQueryCache().subscribe(() => {
    const next = readIdentity();
    if (previous !== next) {
      previous = next;
      onChange();
    }
  });
}
