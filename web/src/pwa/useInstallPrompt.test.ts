import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { installFakeMatchMedia } from "../test/fakeMatchMedia";
import { useInstallPrompt } from "./useInstallPrompt";

interface FakeDisplayMedia {
  readonly setMinimalUi: (matches: boolean) => void;
  readonly setStandalone: (matches: boolean) => void;
}

function installDisplayMedia(initial?: {
  readonly minimalUi?: boolean;
  readonly standalone?: boolean;
}): FakeDisplayMedia {
  let minimalUi = initial?.minimalUi ?? false;
  let standalone = initial?.standalone ?? false;
  const minimalUiListeners = new Set<() => void>();
  const standaloneListeners = new Set<() => void>();

  vi.stubGlobal("matchMedia", (query: string) => ({
    media: query,
    get matches() {
      if (query === "(display-mode: minimal-ui)") {
        return minimalUi;
      }
      if (query === "(display-mode: standalone)") {
        return standalone;
      }
      return false;
    },
    addEventListener: (_type: string, listener: () => void) => {
      if (query === "(display-mode: minimal-ui)") {
        minimalUiListeners.add(listener);
      } else if (query === "(display-mode: standalone)") {
        standaloneListeners.add(listener);
      }
    },
    removeEventListener: (_type: string, listener: () => void) => {
      minimalUiListeners.delete(listener);
      standaloneListeners.delete(listener);
    },
  }));

  return {
    setMinimalUi: (next) => {
      minimalUi = next;
      for (const listener of minimalUiListeners) {
        listener();
      }
    },
    setStandalone: (next) => {
      standalone = next;
      for (const listener of standaloneListeners) {
        listener();
      }
    },
  };
}

function stubNavigator(overrides: {
  readonly userAgent?: string;
  readonly platform?: string;
  readonly maxTouchPoints?: number;
  readonly standalone?: boolean;
}): void {
  if (overrides.userAgent !== undefined) {
    vi.spyOn(window.navigator, "userAgent", "get").mockReturnValue(overrides.userAgent);
  }
  if (overrides.platform !== undefined) {
    vi.spyOn(window.navigator, "platform", "get").mockReturnValue(overrides.platform);
  }
  if (overrides.maxTouchPoints !== undefined) {
    Object.defineProperty(window.navigator, "maxTouchPoints", {
      value: overrides.maxTouchPoints,
      configurable: true,
    });
  }
  if (overrides.standalone !== undefined) {
    Object.defineProperty(window.navigator, "standalone", {
      value: overrides.standalone,
      configurable: true,
    });
  }
}

function createBeforeInstallPromptEvent(options?: {
  readonly outcome?: "accepted" | "dismissed";
  readonly rejectPrompt?: Error;
}): {
  readonly event: Event;
  readonly promptMock: ReturnType<typeof vi.fn<() => Promise<void>>>;
  readonly resolveChoice: (outcome: "accepted" | "dismissed") => void;
} {
  let resolveUserChoice: ((choice: { readonly outcome: "accepted" | "dismissed" }) => void) | null =
    null;
  const userChoice =
    options?.outcome !== undefined
      ? Promise.resolve({ outcome: options.outcome })
      : new Promise<{ readonly outcome: "accepted" | "dismissed" }>((resolve) => {
          resolveUserChoice = resolve;
        });

  const promptMock = vi.fn<() => Promise<void>>(() =>
    options?.rejectPrompt !== undefined ? Promise.reject(options.rejectPrompt) : Promise.resolve(),
  );

  const event = new Event("beforeinstallprompt", { cancelable: true });
  Object.defineProperties(event, {
    platforms: { value: ["web"], enumerable: true },
    userChoice: { value: userChoice, enumerable: true },
    prompt: { value: promptMock, enumerable: true },
  });

  return {
    event,
    promptMock,
    resolveChoice: (outcome) => {
      resolveUserChoice?.({ outcome });
    },
  };
}

afterEach(() => {
  vi.restoreAllMocks();
  Reflect.deleteProperty(window.navigator, "maxTouchPoints");
  Reflect.deleteProperty(window.navigator, "standalone");
  installFakeMatchMedia(false);
});

describe("useInstallPrompt", () => {
  it("começa em unavailable quando não há prompt nem iOS Safari", () => {
    stubNavigator({
      userAgent: "Mozilla/5.0 (X11; Linux x86_64; rv:130.0) Gecko/20100101 Firefox/130.0",
      platform: "Linux x86_64",
      maxTouchPoints: 0,
    });

    const { result } = renderHook(() => useInstallPrompt());

    expect(result.current.mode).toBe("unavailable");
    expect(result.current.installing).toBe(false);
    expect(result.current.iosDialogOpen).toBe(false);
  });

  it("captura beforeinstallprompt, chama preventDefault e transiciona para mode=prompt", () => {
    const { result } = renderHook(() => useInstallPrompt());
    const { event } = createBeforeInstallPromptEvent({ outcome: "accepted" });

    act(() => {
      window.dispatchEvent(event);
    });

    expect(event.defaultPrevented).toBe(true);
    expect(result.current.mode).toBe("prompt");
  });

  it("triggerInstall chama prompt() uma única vez, protege contra clique concorrente e marca installed ao aceitar", async () => {
    const onInstalled = vi.fn();
    const { result } = renderHook(() => useInstallPrompt({ onInstalled }));
    const { event, promptMock, resolveChoice } = createBeforeInstallPromptEvent();

    act(() => {
      window.dispatchEvent(event);
    });

    let firstCall: Promise<void> | undefined;
    let secondCall: Promise<void> | undefined;
    act(() => {
      firstCall = result.current.triggerInstall();
      secondCall = result.current.triggerInstall();
    });

    expect(result.current.installing).toBe(true);
    expect(promptMock).toHaveBeenCalledTimes(1);

    await act(async () => {
      resolveChoice("accepted");
      await Promise.all([firstCall, secondCall]);
    });

    expect(result.current.installing).toBe(false);
    expect(result.current.mode).toBe("installed");
    expect(onInstalled).toHaveBeenCalledTimes(1);

    // Segundo appinstalled logo após aceitação não dispara onInstalled duas vezes.
    act(() => {
      window.dispatchEvent(new Event("appinstalled"));
    });
    expect(onInstalled).toHaveBeenCalledTimes(1);
  });

  it("quando o usuário recusa (dismissed), limpa a referência do evento e volta a unavailable até novo evento", async () => {
    const onInstalled = vi.fn();
    const { result } = renderHook(() => useInstallPrompt({ onInstalled }));
    const first = createBeforeInstallPromptEvent({ outcome: "dismissed" });

    act(() => {
      window.dispatchEvent(first.event);
    });
    expect(result.current.mode).toBe("prompt");

    await act(async () => {
      await result.current.triggerInstall();
    });

    expect(first.promptMock).toHaveBeenCalledTimes(1);
    expect(result.current.installing).toBe(false);
    expect(result.current.mode).toBe("unavailable");
    expect(onInstalled).not.toHaveBeenCalled();

    // Chamadas subsequentes sem novo evento não rechamam o prompt antigo.
    await act(async () => {
      await result.current.triggerInstall();
    });
    expect(first.promptMock).toHaveBeenCalledTimes(1);

    const second = createBeforeInstallPromptEvent({ outcome: "accepted" });
    act(() => {
      window.dispatchEvent(second.event);
    });
    expect(result.current.mode).toBe("prompt");
  });

  it("não quebra se prompt() rejeitar e limpa a referência no finally", async () => {
    const onInstalled = vi.fn();
    const { result } = renderHook(() => useInstallPrompt({ onInstalled }));
    const { event, promptMock } = createBeforeInstallPromptEvent({
      rejectPrompt: new Error("prompt failed"),
    });

    act(() => {
      window.dispatchEvent(event);
    });

    await act(async () => {
      await result.current.triggerInstall();
    });

    expect(promptMock).toHaveBeenCalledTimes(1);
    expect(result.current.installing).toBe(false);
    expect(result.current.mode).toBe("unavailable");
    expect(onInstalled).not.toHaveBeenCalled();
  });

  it("appinstalled limpa evento pendente, fecha diálogo iOS, marca installed e chama onInstalled", () => {
    const onInstalled = vi.fn();
    stubNavigator({
      userAgent:
        "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1",
      platform: "iPhone",
      maxTouchPoints: 5,
    });
    const { result } = renderHook(() => useInstallPrompt({ onInstalled }));

    act(() => {
      void result.current.triggerInstall();
    });
    expect(result.current.iosDialogOpen).toBe(true);

    act(() => {
      window.dispatchEvent(new Event("appinstalled"));
    });

    expect(result.current.mode).toBe("installed");
    expect(result.current.iosDialogOpen).toBe(false);
    expect(onInstalled).toHaveBeenCalledTimes(1);
  });

  it("detecta display-mode minimal-ui e standalone na carga inicial e por evento change", () => {
    installDisplayMedia({ minimalUi: true });
    const first = renderHook(() => useInstallPrompt());
    expect(first.result.current.mode).toBe("installed");
    first.unmount();

    installDisplayMedia({ standalone: true });
    const second = renderHook(() => useInstallPrompt());
    expect(second.result.current.mode).toBe("installed");
    second.unmount();

    const media = installDisplayMedia({ minimalUi: false, standalone: false });
    const third = renderHook(() => useInstallPrompt());
    expect(third.result.current.mode).toBe("unavailable");

    act(() => {
      media.setMinimalUi(true);
    });
    expect(third.result.current.mode).toBe("installed");

    act(() => {
      media.setMinimalUi(false);
      media.setStandalone(true);
    });
    expect(third.result.current.mode).toBe("installed");
  });

  it("detecta navigator.standalone === true no iOS como installed", () => {
    stubNavigator({
      userAgent:
        "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1",
      platform: "iPhone",
      maxTouchPoints: 5,
      standalone: true,
    });

    const { result } = renderHook(() => useInstallPrompt());
    expect(result.current.mode).toBe("installed");
  });

  it.each([
    [
      "iPhone Safari",
      {
        userAgent:
          "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1",
        platform: "iPhone",
        maxTouchPoints: 5,
      },
      "ios",
    ],
    [
      "iPadOS Safari (MacIntel com touch)",
      {
        userAgent:
          "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15",
        platform: "MacIntel",
        maxTouchPoints: 5,
      },
      "ios",
    ],
    [
      "macOS Safari desktop sem touch",
      {
        userAgent:
          "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15",
        platform: "MacIntel",
        maxTouchPoints: 0,
      },
      "unavailable",
    ],
    [
      "Chrome no iOS (CriOS)",
      {
        userAgent:
          "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/130.0.0.0 Mobile/15E148 Safari/604.1",
        platform: "iPhone",
        maxTouchPoints: 5,
      },
      "unavailable",
    ],
    [
      "Firefox no iOS (FxiOS)",
      {
        userAgent:
          "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) FxiOS/130.0 Mobile/15E148 Safari/605.1.15",
        platform: "iPhone",
        maxTouchPoints: 5,
      },
      "unavailable",
    ],
    [
      "Edge no iOS (EdgiOS)",
      {
        userAgent:
          "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) EdgiOS/130.0 Mobile/15E148 Safari/605.1.15",
        platform: "iPhone",
        maxTouchPoints: 5,
      },
      "unavailable",
    ],
    [
      "Opera no iOS (OPiOS)",
      {
        userAgent:
          "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) OPiOS/16.0 Mobile/15E148 Safari/605.1.15",
        platform: "iPhone",
        maxTouchPoints: 5,
      },
      "unavailable",
    ],
  ] as const)("%s -> mode=%s", (_label, nav, expectedMode) => {
    stubNavigator(nav);

    const { result } = renderHook(() => useInstallPrompt());
    expect(result.current.mode).toBe(expectedMode);
  });

  it("em mode=ios, triggerInstall abre iosDialogOpen e closeIosDialog fecha", async () => {
    stubNavigator({
      userAgent:
        "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1",
      platform: "iPhone",
      maxTouchPoints: 5,
    });

    const { result } = renderHook(() => useInstallPrompt());
    expect(result.current.iosDialogOpen).toBe(false);

    await act(async () => {
      await result.current.triggerInstall();
    });
    expect(result.current.iosDialogOpen).toBe(true);

    act(() => {
      result.current.closeIosDialog();
    });
    expect(result.current.iosDialogOpen).toBe(false);
  });
});
