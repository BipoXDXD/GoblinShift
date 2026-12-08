import { useCallback, useEffect, useRef, useState } from "react";

export type InstallMode = "prompt" | "ios" | "installed" | "unavailable";

export interface BeforeInstallPromptOutcome {
  readonly outcome: "accepted" | "dismissed";
}

export interface BeforeInstallPromptEvent extends Event {
  readonly platforms: readonly string[];
  readonly userChoice: Promise<BeforeInstallPromptOutcome>;
  prompt(): Promise<void>;
}

export interface UseInstallPromptOptions {
  readonly onInstalled?: () => void;
}

export interface InstallPromptState {
  readonly mode: InstallMode;
  readonly installing: boolean;
  readonly iosDialogOpen: boolean;
  readonly triggerInstall: () => Promise<void>;
  readonly closeIosDialog: () => void;
}

const DISPLAY_MODE_QUERIES = ["(display-mode: minimal-ui)", "(display-mode: standalone)"] as const;

function matchesDisplayMode(win: Window, query: string): boolean {
  if (typeof win.matchMedia !== "function") {
    return false;
  }
  return win.matchMedia(query).matches;
}

function isInstalledMode(win: Window): boolean {
  if (DISPLAY_MODE_QUERIES.some((query) => matchesDisplayMode(win, query))) {
    return true;
  }
  return "standalone" in win.navigator && win.navigator.standalone === true;
}

function isIosSafari(nav: Navigator): boolean {
  const ua = nav.userAgent;
  const isIosDevice =
    /iPhone|iPad|iPod/.test(ua) || (nav.platform === "MacIntel" && nav.maxTouchPoints > 1);
  const isNonSafariIos = /CriOS|FxiOS|EdgiOS|OPiOS/.test(ua);
  return isIosDevice && !isNonSafariIos;
}

function isBeforeInstallPromptEvent(event: Event): event is BeforeInstallPromptEvent {
  return "prompt" in event && typeof event.prompt === "function" && "userChoice" in event;
}

/**
 * Gerencia a descoberta e instalação PWA via `beforeinstallprompt` (Chromium/Android), detecção
 * de modo já instalado (`minimal-ui` / `standalone` / `navigator.standalone`) e instruções no
 * Safari iOS/iPadOS.
 */
export function useInstallPrompt(options?: UseInstallPromptOptions): InstallPromptState {
  const [installedByMedia, setInstalledByMedia] = useState<boolean>(() => isInstalledMode(window));
  const [installedByEvent, setInstalledByEvent] = useState<boolean>(false);
  const [deferredPrompt, setDeferredPrompt] = useState<BeforeInstallPromptEvent | null>(null);
  const [installing, setInstalling] = useState<boolean>(false);
  const [iosDialogOpen, setIosDialogOpen] = useState<boolean>(false);

  const deferredPromptRef = useRef<BeforeInstallPromptEvent | null>(null);
  const installingRef = useRef<boolean>(false);
  const installedNotifiedRef = useRef<boolean>(false);
  const onInstalledRef = useRef<(() => void) | undefined>(options?.onInstalled);

  useEffect(() => {
    onInstalledRef.current = options?.onInstalled;
  });

  useEffect(() => {
    const syncDisplayMode = (): void => {
      setInstalledByMedia(isInstalledMode(window));
    };
    syncDisplayMode();

    const mediaQueries: MediaQueryList[] =
      typeof window.matchMedia === "function"
        ? DISPLAY_MODE_QUERIES.map((query) => window.matchMedia(query))
        : [];
    for (const mql of mediaQueries) {
      mql.addEventListener("change", syncDisplayMode);
    }

    const handleBeforeInstallPrompt = (event: Event): void => {
      if (!isBeforeInstallPromptEvent(event)) {
        return;
      }
      event.preventDefault();
      deferredPromptRef.current = event;
      setDeferredPrompt(event);
    };

    const handleAppInstalled = (): void => {
      deferredPromptRef.current = null;
      setDeferredPrompt(null);
      setIosDialogOpen(false);
      setInstalledByEvent(true);
      if (!installedNotifiedRef.current) {
        installedNotifiedRef.current = true;
        onInstalledRef.current?.();
      }
    };

    window.addEventListener("beforeinstallprompt", handleBeforeInstallPrompt);
    window.addEventListener("appinstalled", handleAppInstalled);

    return () => {
      for (const mql of mediaQueries) {
        mql.removeEventListener("change", syncDisplayMode);
      }
      window.removeEventListener("beforeinstallprompt", handleBeforeInstallPrompt);
      window.removeEventListener("appinstalled", handleAppInstalled);
    };
  }, []);

  const installed = installedByMedia || installedByEvent;
  const iosSafari = isIosSafari(window.navigator);
  const mode: InstallMode = installed
    ? "installed"
    : deferredPrompt !== null
      ? "prompt"
      : iosSafari
        ? "ios"
        : "unavailable";

  const triggerInstall = useCallback(async (): Promise<void> => {
    if (mode === "ios") {
      setIosDialogOpen(true);
      return;
    }
    const promptEvent = deferredPromptRef.current;
    if (mode !== "prompt" || promptEvent === null || installingRef.current) {
      return;
    }
    installingRef.current = true;
    setInstalling(true);
    try {
      await promptEvent.prompt();
      const choice = await promptEvent.userChoice;
      if (choice.outcome === "accepted") {
        setInstalledByEvent(true);
        if (!installedNotifiedRef.current) {
          installedNotifiedRef.current = true;
          onInstalledRef.current?.();
        }
      }
    } catch {
      // O navegador cancelou ou rejeitou o prompt; a referência é limpa no finally.
    } finally {
      deferredPromptRef.current = null;
      setDeferredPrompt(null);
      installingRef.current = false;
      setInstalling(false);
    }
  }, [mode]);

  const closeIosDialog = useCallback((): void => {
    setIosDialogOpen(false);
  }, []);

  return {
    mode,
    installing,
    iosDialogOpen,
    triggerInstall,
    closeIosDialog,
  };
}
