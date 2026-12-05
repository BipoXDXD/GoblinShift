import type { QueryClient } from "@tanstack/react-query";
import {
  createContext,
  useContext,
  useEffect,
  useState,
  type ReactElement,
  type ReactNode,
} from "react";

import { readCsrfCookie, type CsrfTokenSource } from "../api/csrf";
import { createClientTelemetry, type ClientTelemetry } from "./reporter";
import { watchTelemetrySession } from "./sessionScope";
import { createTelemetryTransport } from "./transport";

const noop: ClientTelemetry = {
  record: () => undefined,
  flush: () => undefined,
  dispose: () => undefined,
};
const TelemetryContext = createContext<ClientTelemetry>(noop);
const browserFetch: typeof fetch = (input, init) => window.fetch(input, init);
const monotonicNow = (): number => performance.now();

interface ProviderProps {
  readonly queryClient: QueryClient;
  readonly children: ReactNode;
  readonly fetcher?: typeof fetch;
  readonly csrfToken?: CsrfTokenSource;
}

export function ClientTelemetryProvider({
  queryClient,
  children,
  fetcher = browserFetch,
  csrfToken = readCsrfCookie,
}: ProviderProps): ReactElement {
  const [telemetry, setTelemetry] = useState<ClientTelemetry>(noop);
  useEffect(() => {
    let current: ClientTelemetry = noop;
    const replace = (): void => {
      current.dispose();
      current = createClientTelemetry({
        transport: createTelemetryTransport({ fetch: fetcher, csrfToken }),
        sessionKey: csrfToken,
        monotonicNow,
        onSessionMismatch: replace,
      });
      setTelemetry(current);
    };
    replace();
    const unsubscribe = watchTelemetrySession(queryClient, replace);
    return () => {
      unsubscribe();
      current.dispose();
    };
  }, [queryClient, fetcher, csrfToken]);
  return <TelemetryContext value={telemetry}>{children}</TelemetryContext>;
}

export function useClientTelemetry(): ClientTelemetry {
  return useContext(TelemetryContext);
}

/** Efeitos de mount podem aguardar a criação do reporter sem consumir um evento no no-op. */
export function isTelemetryPlaceholder(telemetry: ClientTelemetry): boolean {
  return telemetry === noop;
}
