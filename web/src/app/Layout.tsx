import { CircleAlert } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, type ReactElement } from "react";
import { Navigate, NavLink, Outlet, useLocation, useMatches, useSearchParams } from "react-router";

import {
  LOGIN_ERROR_PARAM,
  LOGIN_FAILED,
  LOGIN_REAUTH_STALE,
  loginRefFrom,
  safeReturnTo,
} from "../account/signIn";
import { isSignedOut, useMe } from "../account/useMe";
import { useLocale } from "../i18n/context";
import { LocaleSwitcher } from "../i18n/LocaleSwitcher";
import type { SiteNotice } from "../notice/notice";
import { SiteNoticeBanner } from "../notice/SiteNoticeBanner";
import { InstallAppButton } from "../pwa/InstallAppButton";
import { InstallIosDialog } from "../pwa/InstallIosDialog";
import { useInstallPrompt } from "../pwa/useInstallPrompt";
import { TEXT } from "../text";
import { ThemeSwitcher } from "../theme/ThemeSwitcher";
import { BrandLink } from "./BrandLink";
import { ConnectionNotice } from "./ConnectionNotice";
import { documentTitle, pageTitleOf } from "./pageTitle";
import { acceptTermsPath, PATHS, signInPath, withoutTrailingSlash } from "./paths";

const T = TEXT.layout;
/** Alvo do "Pular para o conteúdo"; o `<main>` é o mesmo em todas as telas. */
const MAIN_ID = "conteudo";
const NAV_LINK =
  "inline-flex min-h-11 items-center font-semibold aria-[current=page]:text-fg aria-[current=page]:no-underline";
/**
 * Telas abertas a quem ainda não aceitou os termos vigentes: ler e aceitar os textos, ler a
 * declaração de acessibilidade, ver o estado do serviço e, como na API (ADR 029), reduzir o próprio
 * acesso pelo Acesso (sair, revogar chaves, excluir a conta).
 */
const TERMS_EXEMPT_PATHS: ReadonlySet<string> = new Set([
  PATHS.acceptTerms,
  PATHS.terms,
  PATHS.privacy,
  PATHS.credits,
  PATHS.accessibility,
  PATHS.status,
  PATHS.access,
  PATHS.signIn,
  PATHS.accountDeleted,
]);

/** Textos legais, acessibilidade, créditos e o estado do serviço, disponíveis em toda tela. */
function footerLinks(): readonly { readonly to: string; readonly label: string }[] {
  return [
    { to: PATHS.terms, label: TEXT.legal.termsTitle },
    { to: PATHS.privacy, label: TEXT.legal.privacyTitle },
    { to: PATHS.accessibility, label: TEXT.legal.accessibilityTitle },
    { to: PATHS.credits, label: T.creditsLink },
    { to: PATHS.status, label: TEXT.status.footerLink },
  ];
}

/** O id do aviso fechado fica no armazenamento do navegador (ADR 031). */
const browserStorage = (): Storage => window.localStorage;

interface LayoutProps {
  /** Relógio em ms das rotas; decide se o aviso global está na janela. */
  readonly now: () => number;
  readonly notice: SiteNotice | null;
}

/**
 * Moldura de todas as telas (D8): faixa de acento em cobre, barra no topo com a marca, o Histórico,
 * o Acesso (ou Entrar, sem sessão) e o seletor de tema, o aviso global, quando há, e o conteúdo
 * centrado. Conta que ainda não aceitou os termos vigentes vai para o aceite antes de qualquer outra
 * tela.
 */
export function Layout({ now, notice }: LayoutProps): ReactElement {
  useLocale();
  useDocumentTitle();
  const headerInstallButtonRef = useRef<HTMLButtonElement>(null);
  const footerInstallButtonRef = useRef<HTMLButtonElement>(null);
  const { mode, installing, iosDialogOpen, triggerInstall, closeIosDialog } = useInstallPrompt({
    onInstalled: () => {
      const active = document.activeElement;
      if (
        active !== null &&
        (active === headerInstallButtonRef.current || active === footerInstallButtonRef.current)
      ) {
        focusScreenTitle();
      }
    },
  });
  const installable = mode === "prompt" || mode === "ios";
  const handleInstallClick = (): void => {
    void triggerInstall();
  };
  const links = footerLinks();
  return (
    <div className="flex min-h-svh flex-col">
      <a
        href={`#${MAIN_ID}`}
        // A altura de 44 px só com foco: oculto, o sr-only mantém a caixa de 1 px.
        className="sr-only items-center rounded-lg bg-surface-raised px-4 py-2 font-semibold shadow-float focus:not-sr-only focus:absolute focus:top-4 focus:left-4 focus:z-(--z-skip) focus:inline-flex focus:min-h-11"
      >
        {T.skipToContent}
      </a>
      <div aria-hidden="true" className="h-1 bg-accent-band" />
      <header className="border-b border-line-soft bg-surface">
        {/* Com Histórico, Acesso e o tema, a barra não cabe em 400 px: a navegação desce para uma
            segunda linha em vez de empurrar a página para o lado (WCAG 1.4.10). */}
        <div className="mx-auto flex min-h-16 w-full max-w-5xl flex-wrap items-center justify-between gap-x-4 gap-y-2 px-4 py-2 md:px-8">
          <BrandLink />
          <nav aria-label={T.navLabel} className="flex items-center gap-4 sm:ml-auto">
            <NavLink to={PATHS.history} className={NAV_LINK}>
              {TEXT.history.navLink}
            </NavLink>
            <AccountLink />
          </nav>
          <div className="flex flex-wrap items-center gap-2">
            {installable && (
              <InstallAppButton
                buttonRef={headerInstallButtonRef}
                placement="header"
                installing={installing}
                onClick={handleInstallClick}
              />
            )}
            <ThemeSwitcher />
            <LocaleSwitcher />
          </div>
        </div>
      </header>
      <ConnectionNotice />
      {/* Vem do bundle, não da rede: sai na primeira pintura, sem empurrar o conteúdo (CLS). */}
      <SiteNoticeBanner
        notice={notice}
        now={now}
        storage={browserStorage}
        onDismissed={focusScreenTitle}
      />
      {/* min-h-svh: o rodapé começa abaixo da primeira dobra, para não pular (CLS) quando a
          tela carrega e cresce. */}
      <main
        id={MAIN_ID}
        className="mx-auto min-h-svh w-full max-w-5xl flex-1 px-4 py-8 md:px-8 md:py-12"
      >
        <LoginProblemAlert />
        <CanonicalPath />
      </main>
      {/* Links públicos para textos legais, créditos e o estado do serviço. */}
      <footer className="border-t border-line-soft">
        <div className="mx-auto flex w-full max-w-5xl flex-wrap items-center justify-between gap-x-6 gap-y-2 px-4 py-4 text-sm text-fg-muted md:px-8">
          <nav aria-label={T.footerNavLabel} className="flex flex-wrap gap-x-6">
            {/* end: no aceite (/termos/aceitar) o link dos Termos não é a página atual. */}
            {links.map(({ to, label }) => (
              <NavLink key={to} to={to} end className={NAV_LINK}>
                {label}
              </NavLink>
            ))}
          </nav>
          {installable && (
            <InstallAppButton
              buttonRef={footerInstallButtonRef}
              placement="footer"
              installing={installing}
              onClick={handleInstallClick}
            />
          )}
        </div>
      </footer>
      {mode === "ios" && <InstallIosDialog open={iosDialogOpen} onClose={closeIosDialog} />}
    </div>
  );
}

/**
 * Foco no título da tela (o `h1` do FocusHeading, focável por script): é o começo do conteúdo,
 * logo depois de onde a faixa fechada estava.
 */
function focusScreenTitle(): void {
  document.getElementById(MAIN_ID)?.querySelector<HTMLElement>("h1")?.focus();
}

/**
 * Acesso, ou Entrar quando o /me diz que não há sessão. Enquanto o /me carrega, fica "Acesso": o
 * lugar do link é o mesmo nos dois casos, para o cabeçalho não pular quando a resposta chega.
 */
function AccountLink(): ReactElement {
  const me = useMe();
  const { pathname, search } = useLocation();
  if (isSignedOut(me.data)) {
    return (
      <NavLink to={signInPath(safeReturnTo(pathname, search))} className={NAV_LINK}>
        {TEXT.account.signIn.navSignIn}
      </NavLink>
    );
  }
  return (
    <NavLink to={PATHS.access} className={NAV_LINK}>
      {TEXT.account.signIn.navAccess}
    </NavLink>
  );
}

/**
 * Título da aba pela rota (`handle.title` em routes.tsx): a SPA serve o mesmo index.html em toda
 * URL, e sem isto toda aba e todo resultado de busca diria só "GoblinShift".
 */
function useDocumentTitle(): void {
  const matches = useMatches();
  const { key } = useLocation();
  const title = matches
    .map((match) => pageTitleOf(match.handle))
    .filter((candidate): candidate is string => candidate !== null)
    .at(-1);
  // Efeito de layout, que roda antes de todos os passivos: a tela de falha (RouteFailure) troca
  // o título num efeito passivo e precisa vencer o título da rota que não abriu. Regrava a cada
  // navegação: voltar à mesma rota depois de uma falha tira o título de erro.
  useLayoutEffect(() => {
    document.title = documentTitle(title);
  }, [title, key]);
}

/**
 * Um endereço por tela: `/termos/` vai para `/termos`, com a mesma query e o mesmo fragmento. Assim
 * o aceite dos termos e os links da tela atual comparam o caminho sem conhecer a barra final.
 */
function CanonicalPath(): ReactElement {
  const { pathname, search, hash } = useLocation();
  const canonical = withoutTrailingSlash(pathname);
  if (canonical !== null) {
    return <Navigate replace to={{ pathname: canonical, search, hash }} />;
  }
  return <TermsGate />;
}

/** A tela da rota, ou o aceite dos termos se a conta ainda não aceitou a versão vigente. */
function TermsGate(): ReactElement {
  const me = useMe();
  const { pathname, search } = useLocation();
  const mustAccept =
    me.data?.terms.acceptance_required === true && !TERMS_EXEMPT_PATHS.has(pathname);
  if (mustAccept) {
    return <Navigate replace to={acceptTermsPath(safeReturnTo(pathname, search))} />;
  }
  return <Outlet />;
}

/**
 * O servidor volta para `/?login_error=failed#ref=<request_id>` em toda recusa, sem dizer o motivo
 * (auth_login.py). O código serve para a pessoa citar no pedido de suporte ou no recurso. A única
 * exceção é a reautenticação que o Google confirmou sem senha (`login_error=reauth_stale`): aí a
 * mensagem diz o que fazer, porque só chega lá quem já tem a sessão daquela conta.
 *
 * O alerta fica antes do `h1` da tela e toma o foco inicial, como o resumo de erros: com o foco no
 * título, a leitura seguiria para baixo sem passar pela mensagem, e a mudança de foco pode cortar o
 * anúncio do `role="alert"`. O `h1` respeita a marca e não o rouba depois.
 */
function LoginProblemAlert(): ReactElement | null {
  const [params] = useSearchParams();
  const error = params.get(LOGIN_ERROR_PARAM);
  if (error === LOGIN_FAILED) {
    return <LoginProblemMessage message={TEXT.account.signIn.failed} />;
  }
  if (error === LOGIN_REAUTH_STALE) {
    return <LoginProblemMessage message={TEXT.account.signIn.reauthStale} />;
  }
  return null;
}

function LoginProblemMessage({ message }: { readonly message: string }): ReactElement {
  const { hash } = useLocation();
  const alert = useRef<HTMLDivElement>(null);
  useEffect(() => {
    alert.current?.focus();
  }, []);
  const ref = loginRefFrom(hash);
  return (
    <div
      ref={alert}
      role="alert"
      tabIndex={-1}
      // HOLDS_INITIAL_FOCUS (components/a11y/initialFocus.ts): o h1 da tela não tira o foco daqui.
      data-holds-initial-focus=""
      className="mb-8 flex gap-3 rounded-lg border-l-4 border-danger-accent bg-danger-bg p-4 text-danger-fg"
    >
      <CircleAlert aria-hidden="true" className="mt-1 size-4 flex-none" />
      <div className="flex max-w-prose flex-col gap-1">
        <p className="font-semibold">{message}</p>
        {ref !== null && <p className="font-mono text-sm">{TEXT.failure.requestId(ref)}</p>}
      </div>
    </div>
  );
}
