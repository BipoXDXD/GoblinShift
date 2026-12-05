import { QueryClient } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import { StrictMode, type ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import { ME_QUERY_KEY } from "../account/api";
import {
  announceSignedOut,
  openSessionChannel,
  watchSignedOutElsewhere,
} from "../account/sessionSignal";
import { meBody } from "../test/account";
import { fakeChannelNetwork } from "../test/fakeBroadcastChannel";
import {
  ClientTelemetryProvider,
  isTelemetryPlaceholder,
  useClientTelemetry,
} from "./TelemetryContext";
import type { ClientTelemetryEvent } from "./contract";

const event: ClientTelemetryEvent = {
  stage: "upload",
  outcome: "success",
  duration_ms: 1,
  observation: "complete",
};

describe("gerações da sessão da telemetria", () => {
  it("primeira identidade só confirma o reporter inicial quando o CSRF permanece igual", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity } } });
    const csrf = (): string => "A";
    const fetcher = vi.fn<typeof fetch>().mockResolvedValue(new Response(null, { status: 204 }));
    const view = renderHook(useClientTelemetry, {
      wrapper: ({ children }: { children: ReactNode }) => (
        <ClientTelemetryProvider queryClient={client} csrfToken={csrf} fetcher={fetcher}>
          {children}
        </ClientTelemetryProvider>
      ),
    });
    const initial = view.result.current;
    await act(async () => {
      client.setQueryData(ME_QUERY_KEY, meBody());
      await Promise.resolve();
    });
    expect(view.result.current).toBe(initial);
    await act(async () => {
      client.setQueryData(ME_QUERY_KEY, meBody({ id: "00000000-0000-4000-8000-000000000001" }));
      await Promise.resolve();
    });
    expect(view.result.current).not.toBe(initial);
    // Confirmar a primeira identidade não deve tornar mudanças posteriores uma confirmação.
    initial.record(event);
    initial.flush();
    expect(fetcher).not.toHaveBeenCalled();
    view.unmount();
    client.clear();
  });
  it("cookie trocado antes do primeiro /me não confirma nem recupera fila anterior", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity } } });
    let token = "A";
    const csrf = (): string => token;
    const fetcher = vi.fn<typeof fetch>().mockResolvedValue(new Response(null, { status: 204 }));
    const view = renderHook(useClientTelemetry, {
      wrapper: ({ children }: { children: ReactNode }) => (
        <ClientTelemetryProvider queryClient={client} csrfToken={csrf} fetcher={fetcher}>
          {children}
        </ClientTelemetryProvider>
      ),
    });
    const old = view.result.current;
    old.record(event);
    await act(async () => {
      token = "B";
      client.setQueryData(ME_QUERY_KEY, meBody());
      await Promise.resolve();
    });
    expect(view.result.current).not.toBe(old);
    old.flush();
    expect(fetcher).not.toHaveBeenCalled();
    view.unmount();
    client.clear();
  });
  it("recria no Strict Mode, descarta A e permite somente eventos B", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity } } });
    client.setQueryData(ME_QUERY_KEY, meBody());
    let token = "A";
    const csrf = (): string => token;
    const fetcher = vi.fn<typeof fetch>().mockResolvedValue(new Response(null, { status: 204 }));
    const view = renderHook(useClientTelemetry, {
      wrapper: ({ children }: { children: ReactNode }) => (
        <StrictMode>
          <ClientTelemetryProvider queryClient={client} csrfToken={csrf} fetcher={fetcher}>
            {children}
          </ClientTelemetryProvider>
        </StrictMode>
      ),
    });
    const old = view.result.current;
    expect(isTelemetryPlaceholder(old)).toBe(false);
    old.record(event);
    await act(async () => {
      token = "B";
      client.setQueryData(ME_QUERY_KEY, null);
      await Promise.resolve();
    });
    old.record(event);
    old.flush();
    expect(fetcher).not.toHaveBeenCalled();
    await act(async () => {
      view.result.current.record(event);
      view.result.current.flush();
      await Promise.resolve();
    });
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(fetcher.mock.calls[0]?.[1]?.headers).toMatchObject({ "X-CSRF-Token": "B" });
    view.unmount();
    client.clear();
  });
  it("logout em outra aba invalida callbacks e cookie novo sem canal não os recupera", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity } } });
    client.setQueryData(ME_QUERY_KEY, meBody());
    let token: string | null = "A";
    const csrf = (): string | null => token;
    const fetcher = vi.fn<typeof fetch>().mockResolvedValue(new Response(null, { status: 204 }));
    const network = fakeChannelNetwork();
    const here = openSessionChannel(network);
    const other = openSessionChannel(network);
    const unwatch = watchSignedOutElsewhere(client, here);
    const view = renderHook(useClientTelemetry, {
      wrapper: ({ children }: { children: ReactNode }) => (
        <ClientTelemetryProvider queryClient={client} csrfToken={csrf} fetcher={fetcher}>
          {children}
        </ClientTelemetryProvider>
      ),
    });
    const old = view.result.current;
    old.record(event);
    await act(async () => {
      token = null;
      announceSignedOut(other);
      await Promise.resolve();
    });
    old.flush();
    expect(fetcher).not.toHaveBeenCalled();
    const signedOut = view.result.current;
    await act(async () => {
      token = "B";
      signedOut.record(event);
      await Promise.resolve();
    });
    signedOut.flush();
    old.record(event);
    old.flush();
    expect(fetcher).not.toHaveBeenCalled();
    await act(async () => {
      view.result.current.record(event);
      view.result.current.flush();
      await Promise.resolve();
    });
    expect(fetcher).toHaveBeenCalledTimes(1);
    expect(fetcher.mock.calls[0]?.[1]?.headers).toMatchObject({ "X-CSRF-Token": "B" });
    view.unmount();
    unwatch();
    here?.close();
    other?.close();
    client.clear();
  });
  it("fora do provider é no-op seguro", () => {
    const view = renderHook(useClientTelemetry);
    expect(isTelemetryPlaceholder(view.result.current)).toBe(true);
    expect(() => {
      view.result.current.record(event);
      view.result.current.flush();
      view.result.current.dispose();
    }).not.toThrow();
  });
});
