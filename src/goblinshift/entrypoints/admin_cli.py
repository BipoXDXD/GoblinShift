"""CLI do administrador: contas e chaves de API (docs/GoblinShiftPlan.md, 1.8 e 3.9).

Sem painel web na v1: criar, bloquear, liberar e listar contas é por aqui. Usa as mesmas
variáveis GS_* da API para chegar ao banco e ao armazenamento.

    gs-admin create-user --display-name "Ana"
    gs-admin issue-key --user <id> --scopes files:read,files:write,runs:read,runs:write --days 30
    gs-admin revoke-key --key <public_id>
    gs-admin block --user <id> [--yes | --dry-run]
    gs-admin unblock --user <id>
    gs-admin approve --user <id>
    gs-admin request-deletion --user <id> [--yes | --dry-run]
    gs-admin list-users [--pending]
    gs-admin find-user --user-hash <hash>
    printf '%s' "$user_hash" | gs-admin find-user --user-hash -
    gs-admin set-limits --user <id> [--runs-per-24h N|default] [--input-bytes-per-24h N|default]
                        [--storage-bytes N|default]
    gs-admin usage --user <id>
    gs-admin orphan-files [--min-age-hours H] [--limit N] [--delete-orphans --yes]

`issue-key` imprime o segredo uma única vez na saída padrão, e só ele, para que
`> arquivo` o capture sem metadados; o identificador público e a expiração vão para stderr. Emite
pelo mesmo caminho travado da sessão web: só para conta ativa, sem exclusão pedida, e dentro dos
tetos de chaves ativas e guardadas.
`block` bloqueia, revoga sessões e chaves e cancela a execução ativa; repetir completa o que
faltou. Só age com `--yes`: sem ele, imprime em stderr o estado da conta, as chaves e sessões que
ainda valem e a execução ativa, e sai com 2 sem gravar nada; `--dry-run` imprime o mesmo e sai
com 0. `unblock` desfaz o bloqueio por abuso, e `approve` libera a conta pendente do cadastro
fechado (ADR 023): um não faz o papel do outro, e o `unblock` de uma pendente sai com 1 e sugere
o `approve`. `request-deletion` pede a exclusão da conta pelo mesmo caminho do `DELETE /me`, também
para conta bloqueada, que não consegue entrar: marca o pedido, revoga, audita e cancela a execução
ativa, e a manutenção purga em até 24 h; repetir mantém o primeiro pedido e completa o que faltou.
Como o `block`, só age com `--yes`: sem ele, mostra o resumo da conta e sai com 2, e `--dry-run`
mostra o mesmo e sai com 0, sem gravar nada.
`list-users` imprime id, emissor, estado e criação separados por tab, sem o sujeito da
identidade externa; `--pending` mostra só as contas à espera de liberação (ADR 023).
`find-user` traduz o `user.hash` dos eventos da telemetria no id da conta (roteiro de abuso);
com `--user-hash -` lê o hash da entrada padrão, para ele não ficar no log do sudo.
`set-limits` sobrepõe, para uma conta, as cotas diárias das settings (`GS_QUOTA_*`) e o teto de
armazenamento do livro-razão (1.7); `default` volta o item ao padrão, e o que não for citado
fica como está. Cada item tem teto, e acima dele a saída é 2 sem gravar nada: execuções até
2^31 - 1, bytes de entrada até 2^50 e armazenamento até o pool global (20 GiB). Cada mudança
grava `ACCOUNT_LIMITS_CHANGED` na auditoria, com os valores antigos e novos dos itens citados.
`usage` imprime, separados por tab, o consumo das últimas 24 h
(execuções, bytes de entrada e tempo de executor), o armazenamento reservado e cada limite com a
origem (`conta` ou `padrão`).
`orphan-files` é, por padrão, um relatório só de leitura: nada é apagado nem alterado. Percorre o
disco do storage e lista, uma linha por arquivo e separados por tab (chave, bytes, modificação em
UTC e categoria), o que nenhuma linha viva de `stored_object` referencia: `sem-linha` (órfão puro,
com nome num formato da aplicação), `desconhecido` (sem linha e com nome fora desses formatos, como
um `dump.sql` na raiz; nunca apagado) e `marcado-removido-mas-presente` (linha `deleted` ou
`missing` cujo arquivo ainda existe; em `missing` talvez convenha restaurar a linha em vez de
apagar o arquivo). Arquivo modificado há menos de `--min-age-hours` (padrão 6, aceita decimal)
fica de fora, porque pode ser gravação em curso; a lista vai até `--limit` linhas (padrão 200) e
os totais por categoria, em stderr, contam tudo. Sem a sentinela de montagem o storage não é
verificado e a saída é 4. Sai com 0 mesmo com órfãos: decidir o que fazer com eles é do
administrador. Com `--delete-orphans --yes` apaga até `--limit` arquivos `sem-linha` (nunca
`desconhecido` nem `marcado-removido-mas-presente`), conferindo de novo a linha e o `mtime` logo
antes de cada remoção; cada arquivo apagado sai na hora numa linha (categoria `apagado`), e o que
sumiu, estava adulterado ou falhou ao apagar sai na hora em stderr, com os totais no fim. Falha
ao apagar um arquivo não para os outros, mas a saída é 4. `--delete-orphans` sem `--yes` (ou
`--yes` sozinho) sai com 2 sem apagar nada: rode antes sem a flag e confira a lista.
`create-user`, `issue-key`, `revoke-key`, `find-user` (quando acha a conta) e os comandos que mudam
a conta gravam a auditoria com `actor = admin` e sem IP, na mesma transação da ação.
Sai com 0 em sucesso, 1 se a conta ou a chave não existir (no `issue-key`, também conta que não
está ativa), 2 em erro de uso ou com o teto de chaves da conta cheio e 3 se faltar um
segredo obrigatório, com uma linha em stderr que nomeia a variável; Ctrl-C sai com 130 e a linha
`gs-admin: interrompido`. Qualquer outra falha sai com 4
e uma linha em stderr só com o tipo do erro e, se vier do PostgreSQL, o SQLSTATE: sem stack trace
nem mensagem, que pode trazer SQL, host ou valores do usuário (3.7). O que já foi gravado antes
da falha fica gravado; `block` e `request-deletion` completam o que faltou se repetidos.
"""

import argparse
import functools
import logging
import math
import re
import sys
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy.orm import Session, sessionmaker

from goblinshift import capacity
from goblinshift.entrypoints.bootstrap import run_finished_reporter
from goblinshift.files.orphans import (
    DeletionOutcome,
    OrphanDeletion,
    OrphanFile,
    OrphanReport,
    StorageNotMountedError,
    delete_orphan_files,
    find_orphan_files,
)
from goblinshift.files.storage import FileStorage
from goblinshift.identity import (
    DEFAULT_KEY_DAYS,
    MAX_KEY_DAYS,
    AccountImpact,
    ActiveKeyLimitError,
    AuditActor,
    AuditEventType,
    AuditOutcome,
    InvalidDisplayNameError,
    InvalidKeyLifetimeError,
    InvalidScopesError,
    StoredKeyLimitError,
    UnknownAccountError,
    account_impact,
    approve_account,
    block_account,
    create_admin_user,
    find_account,
    issue_key_for_admin,
    parse_scopes,
    record_audit_event,
    request_account_deletion,
    revoke_key,
    unblock_account,
)
from goblinshift.identity.accounts import (
    AccountListing,
    find_account_by_user_hash,
    list_accounts,
    list_pending_accounts,
)
from goblinshift.platform.db import (
    ADMIN_POOL,
    make_engine,
    make_session_factory,
    transaction_now,
    unit_of_work,
)
from goblinshift.platform.settings import MissingSecretError, Settings
from goblinshift.platform.telemetry import (
    UserHasher,
    database_sqlstate,
    is_database_error,
    omit_exception_detail,
)
from goblinshift.runs.cancellation import CancelResult
from goblinshift.runs.finished import RunFinishedReporter
from goblinshift.runs.limits import (
    INPUT_BYTES_PER_24H,
    LIMIT_ITEMS,
    MAX_LIMITS,
    RUNS_PER_24H,
    STORAGE_BYTES,
    change_account_limits,
)
from goblinshift.runs.purge import cancel_active_run
from goblinshift.runs.quotas import (
    QuotaLimits,
    active_run_id,
    daily_usage,
    executor_time_ms,
    quota_override,
)

# Nome do serviço nos eventos que a CLI emite (`OTEL_SERVICE_NAME` tem precedência).
_SERVICE_NAME = "goblinshift-admin"
EXIT_OK = 0
EXIT_NOT_FOUND = 1
EXIT_USAGE = 2
EXIT_MISSING_SECRET = 3
EXIT_FAILURE = 4
EXIT_INTERRUPTED = 130
# HMAC-SHA256 em hexadecimal, como o `UserHasher` escreve nos eventos.
_USER_HASH = re.compile(r"[0-9a-f]{64}")
_FROM_STDIN = "-"
# Um hash com folga para espaços e quebras de linha; o que passar disso é malformado.
_MAX_STDIN_CHARS = 256
# Valor de `set-limits` que volta o item ao padrão; ausente do argparse, o item não muda.
_DEFAULT_WORD = "default"
_UNCHANGED = object()
DEFAULT_MIN_AGE_HOURS = 6
DEFAULT_LIST_LIMIT = 200
_SECONDS_PER_HOUR = 3600


@dataclass(frozen=True)
class _Context:
    factory: sessionmaker[Session]
    settings: Settings
    clock: Callable[[], float]
    now: Callable[[], datetime]


type Command = Callable[[argparse.Namespace, _Context], int]


def _utc_now() -> datetime:
    return datetime.now(UTC)


def main(
    argv: Sequence[str] | None = None,
    *,
    clock: Callable[[], float] = time.time,
    now: Callable[[], datetime] = _utc_now,
) -> int:
    args = _argument_parser().parse_args(argv)
    with _stderr_logging():
        try:
            return _run_command(args, clock, now)
        except MissingSecretError as error:
            return _fail(EXIT_MISSING_SECRET, str(error))
        except KeyboardInterrupt:
            # A cadeia pode trazer um erro de banco ainda propagando, com SQL e parâmetros.
            return _fail(EXIT_INTERRUPTED, "interrompido")
        except Exception as error:
            return _fail(EXIT_FAILURE, _describe_failure(error))


@contextmanager
def _stderr_logging() -> Iterator[None]:
    """Logs de aviso para cima (o pool do SQLAlchemy, por exemplo) em uma linha no stderr.

    Sem handler, o `logging.lastResort` escreveria o traceback e a mensagem crua do psycopg, com
    o repr da conexão. O filtro da telemetria tira o repr; o formatador, a exceção. Não usa o
    JSON de `configure_logging`, que leva os frames e misturaria JSON às linhas do stderr.
    """
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(_OneLineFormatter())
    handler.addFilter(omit_exception_detail)
    root = logging.getLogger()
    root.addHandler(handler)
    try:
        yield
    finally:
        root.removeHandler(handler)


class _OneLineFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line = f"gs-admin: {record.levelname.lower()} em {record.name}: {record.getMessage()}"
        exception = record.exc_info[1] if record.exc_info else None
        if exception is None:
            return line
        return f"{line} ({_type_and_sqlstate(exception)})"


def _run_command(
    args: argparse.Namespace, clock: Callable[[], float], now: Callable[[], datetime]
) -> int:
    command: Command = args.command
    settings = Settings()
    engine = make_engine(settings, pool=ADMIN_POOL)
    try:
        return command(args, _Context(make_session_factory(engine), settings, clock, now))
    finally:
        engine.dispose()


def _argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gs-admin", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(required=True, metavar="comando")

    create_user = commands.add_parser("create-user", help="cria uma conta e imprime o id")
    create_user.add_argument("--display-name", required=True, help="nome exibido da conta")
    create_user.set_defaults(command=_create_user)

    issue = commands.add_parser("issue-key", help="emite uma chave e imprime o segredo")
    issue.add_argument("--user", type=UUID, required=True, help="id da conta")
    issue.add_argument("--scopes", required=True, help="escopos separados por vírgula")
    issue.add_argument(
        "--days",
        type=int,
        default=DEFAULT_KEY_DAYS,
        help=f"validade em dias, até {MAX_KEY_DAYS} (padrão: {DEFAULT_KEY_DAYS})",
    )
    issue.set_defaults(command=_issue_key)

    revoke = commands.add_parser("revoke-key", help="revoga uma chave pelo identificador")
    revoke.add_argument("--key", required=True, help="identificador público da chave")
    revoke.set_defaults(command=_revoke_key)

    block = commands.add_parser(
        "block", help="bloqueia a conta, revoga sessões e chaves e cancela a execução ativa"
    )
    block.add_argument("--user", type=UUID, required=True, help="id da conta")
    _add_confirmation(block)
    block.set_defaults(command=_block)

    unblock = commands.add_parser("unblock", help="desfaz o bloqueio por abuso")
    unblock.add_argument("--user", type=UUID, required=True, help="id da conta")
    unblock.set_defaults(command=_unblock)

    approve = commands.add_parser(
        "approve", help="libera a conta pendente do cadastro fechado (ADR 023)"
    )
    approve.add_argument("--user", type=UUID, required=True, help="id da conta")
    approve.set_defaults(command=_approve)

    deletion = commands.add_parser(
        "request-deletion",
        help="pede a exclusão da conta, mesmo bloqueada; a manutenção purga em até 24 h",
    )
    deletion.add_argument("--user", type=UUID, required=True, help="id da conta")
    _add_confirmation(deletion)
    deletion.set_defaults(command=_request_deletion)

    list_users = commands.add_parser("list-users", help="lista as contas, das mais novas primeiro")
    list_users.add_argument(
        "--pending", action="store_true", help="só as bloqueadas que nunca tiveram sessão"
    )
    list_users.set_defaults(command=_list_users)

    find_user = commands.add_parser(
        "find-user", help="imprime o id da conta de um user.hash da telemetria"
    )
    find_user.add_argument(
        "--user-hash", required=True, help="o user.hash de um evento, ou - para ler da entrada"
    )
    find_user.set_defaults(command=_find_user)

    set_limits = commands.add_parser(
        "set-limits", help="sobrepõe as cotas e o teto de armazenamento de uma conta"
    )
    set_limits.add_argument("--user", type=UUID, required=True, help="id da conta")
    for flag, item, what in (
        ("--runs-per-24h", RUNS_PER_24H, "execuções em 24 h"),
        ("--input-bytes-per-24h", INPUT_BYTES_PER_24H, "bytes de entrada em 24 h"),
        ("--storage-bytes", STORAGE_BYTES, "teto de armazenamento, em bytes"),
    ):
        maximum = MAX_LIMITS[item]
        set_limits.add_argument(
            flag,
            type=functools.partial(_limit_value, maximum=maximum),
            default=_UNCHANGED,
            help=f"{what}, até {maximum}, ou {_DEFAULT_WORD}",
        )
    set_limits.set_defaults(command=_set_limits)

    usage = commands.add_parser("usage", help="consumo e limites de uma conta")
    usage.add_argument("--user", type=UUID, required=True, help="id da conta")
    usage.set_defaults(command=_usage)

    orphans = commands.add_parser(
        "orphan-files",
        help="lista arquivos do storage sem linha viva (só leitura, salvo --delete-orphans --yes)",
    )
    orphans.add_argument(
        "--min-age-hours",
        type=_positive_hours,
        default=DEFAULT_MIN_AGE_HOURS,
        help=f"ignora arquivo com menos de H horas, decimal (padrão {DEFAULT_MIN_AGE_HOURS})",
    )
    orphans.add_argument(
        "--limit",
        type=_positive_int,
        default=DEFAULT_LIST_LIMIT,
        help=f"máximo de linhas listadas (ou de arquivos apagados); padrão {DEFAULT_LIST_LIMIT}",
    )
    orphans.add_argument(
        "--delete-orphans",
        action="store_true",
        help="apaga os órfãos sem linha (nunca os marcados como removidos); exige --yes",
    )
    orphans.add_argument(
        "--yes", action="store_true", help="confirma --delete-orphans depois de conferir a lista"
    )
    orphans.set_defaults(command=_orphan_files)
    return parser


def _create_user(args: argparse.Namespace, context: _Context) -> int:
    try:
        with unit_of_work(context.factory) as session:
            user_id = create_admin_user(session, args.display_name)
            _audit(session, AuditEventType.ACCOUNT_CREATED, user_id, context.now())
    except InvalidDisplayNameError as error:
        return _fail(EXIT_USAGE, str(error))
    print(user_id)
    return EXIT_OK


def _issue_key(args: argparse.Namespace, context: _Context) -> int:
    now = context.now()
    try:
        scopes = parse_scopes(args.scopes)
        # Chave e evento na mesma transação: ou os dois, ou nenhum.
        with unit_of_work(context.factory) as session:
            issued = issue_key_for_admin(
                session, owner_id=args.user, scopes=scopes, days=args.days, now=now
            )
            _audit(session, AuditEventType.KEY_ISSUED, args.user, now)
    except (
        InvalidScopesError,
        InvalidKeyLifetimeError,
        ActiveKeyLimitError,
        StoredKeyLimitError,
    ) as error:
        return _fail(EXIT_USAGE, str(error))
    except UnknownAccountError as error:
        return _fail(EXIT_NOT_FOUND, str(error))
    print(f"chave {issued.public_id} válida até {issued.expires_at.isoformat()}", file=sys.stderr)
    print(issued.token)
    return EXIT_OK


def _revoke_key(args: argparse.Namespace, context: _Context) -> int:
    now = context.now()
    with unit_of_work(context.factory) as session:
        owner_id = revoke_key(session, args.key, now)
        if owner_id is not None:
            _audit(session, AuditEventType.KEY_REVOKED, owner_id, now)
    if owner_id is None:
        return _fail(EXIT_NOT_FOUND, f"chave {args.key} não existe")
    print(f"chave {args.key} revogada", file=sys.stderr)
    return EXIT_OK


def _block(args: argparse.Namespace, context: _Context) -> int:
    if not args.yes:
        return _show_impact(
            args,
            context,
            "block bloquearia a conta, revogaria essas chaves e sessões e "
            "cancelaria a execução ativa",
        )
    with _run_finished_reporter(context) as finished:
        now = context.now()
        with unit_of_work(context.factory) as session:
            found = block_account(session, args.user, now)
            if found:
                _audit(session, AuditEventType.ACCOUNT_BLOCKED, args.user, now)
        if not found:
            return _fail(EXIT_NOT_FOUND, f"conta {args.user} não existe")
        # Depois do commit: a partir daqui nenhuma credencial da conta autentica, e o
        # cancelamento abre as próprias transações. Se cair aqui, rodar `block` de novo completa.
        canceled = _cancel_active_run(context, args.user, finished)
    print(f"conta {args.user} bloqueada", file=sys.stderr)
    if canceled is not None:
        print(f"execução {canceled.run_id}: {canceled.status}", file=sys.stderr)
    return EXIT_OK


def _unblock(args: argparse.Namespace, context: _Context) -> int:
    now = context.now()
    with unit_of_work(context.factory) as session:
        found = unblock_account(session, args.user)
        if found:
            _audit(session, AuditEventType.ACCOUNT_UNBLOCKED, args.user, now)
        impact = None if found else account_impact(session, args.user, now)
    if impact is not None and impact.awaiting_approval and not impact.deletion_requested:
        return _fail(
            EXIT_NOT_FOUND,
            f"conta {args.user} está pendente de liberação, não bloqueada por abuso; "
            f"use gs-admin approve --user {args.user}",
        )
    if not found:
        return _fail(EXIT_NOT_FOUND, f"conta {args.user} não existe ou tem exclusão pedida")
    print(f"conta {args.user} liberada", file=sys.stderr)
    return EXIT_OK


def _approve(args: argparse.Namespace, context: _Context) -> int:
    with unit_of_work(context.factory) as session:
        found = approve_account(session, args.user)
        if found:
            _audit(session, AuditEventType.ACCOUNT_APPROVED, args.user, context.now())
    if not found:
        return _fail(
            EXIT_NOT_FOUND,
            f"conta {args.user} não existe, não está pendente de liberação ou tem exclusão "
            "pedida; o bloqueio por abuso se desfaz com unblock",
        )
    print(f"conta {args.user} aprovada", file=sys.stderr)
    return EXIT_OK


def _show_impact(args: argparse.Namespace, context: _Context, consequence: str) -> int:
    """O resumo do comando destrutivo sem `--yes`: só lê, e nada é gravado.

    Com `--dry-run` sai com 0; sem nenhum dos dois, com 2 (erro de uso), para que um id trocado
    num comando digitado às pressas não revogue nada.
    """
    with context.factory() as session:
        impact = account_impact(session, args.user, context.now())
        run_id = None if impact is None else active_run_id(session, args.user)
    if impact is None:
        return _fail(EXIT_NOT_FOUND, f"conta {args.user} não existe")
    print(_impact_line(args.user, impact, run_id), file=sys.stderr)
    if args.dry_run:
        print(f"gs-admin: --dry-run, nada foi gravado; {consequence}", file=sys.stderr)
        return EXIT_OK
    return _fail(EXIT_USAGE, f"{consequence}; confirme com --yes ou veja com --dry-run")


def _impact_line(user_id: UUID, impact: AccountImpact, run_id: UUID | None) -> str:
    if impact.awaiting_approval:
        state = "pendente de liberação"
    else:
        state = {"active": "ativa", "blocked": "bloqueada"}.get(impact.status, impact.status)
    if impact.deletion_requested:
        state += ", com exclusão pedida"
    running = f"execução ativa {run_id}" if run_id is not None else "nenhuma execução ativa"
    return (
        f"conta {user_id} ({impact.display_name}): {state}; {impact.active_keys} chave(s) "
        f"ativa(s), {impact.active_sessions} sessão(ões) ativa(s), {running}"
    )


def _request_deletion(args: argparse.Namespace, context: _Context) -> int:
    if not args.yes:
        return _show_impact(
            args,
            context,
            "request-deletion pediria a exclusão da conta, revogaria essas chaves e sessões, "
            "cancelaria a execução ativa e entregaria a conta à purga em até 24 h, sem desfazer",
        )
    with _run_finished_reporter(context) as finished:
        now = context.now()
        try:
            with unit_of_work(context.factory) as session:
                request_account_deletion(session, args.user, now)
                _audit(session, AuditEventType.ACCOUNT_DELETION_REQUESTED, args.user, now)
        except UnknownAccountError:
            return _fail(EXIT_NOT_FOUND, f"conta {args.user} não existe")
        # Depois do commit, como em `DELETE /me`; se cair aqui, repetir o comando completa.
        canceled = _cancel_active_run(context, args.user, finished)
    print(f"exclusão da conta {args.user} pedida", file=sys.stderr)
    if canceled is not None:
        print(f"execução {canceled.run_id}: {canceled.status}", file=sys.stderr)
    return EXIT_OK


def _run_finished_reporter(context: _Context) -> AbstractContextManager[RunFinishedReporter]:
    """Emissor do `run.finished` dos comandos que cancelam a execução ativa.

    Aberto antes da primeira escrita: ele lê o segredo do `user.hash`, e sem ele o comando falha
    sem ter bloqueado nem pedido exclusão com a execução ainda na fila.
    """
    return run_finished_reporter(context.settings, context.factory, _SERVICE_NAME)


def _cancel_active_run(
    context: _Context, user_id: UUID, finished: RunFinishedReporter
) -> CancelResult | None:
    """Cancela a execução ativa da conta; a que estava na fila emite o `run.finished` (3.7)."""
    storage = FileStorage(context.settings.storage_root)
    return cancel_active_run(context.factory, storage, user_id, on_finished=finished.report)


def _list_users(args: argparse.Namespace, context: _Context) -> int:
    with unit_of_work(context.factory) as session:
        accounts = list_pending_accounts(session) if args.pending else list_accounts(session)
    for account in accounts:
        print(_listing_line(account))
    return EXIT_OK


def _find_user(args: argparse.Namespace, context: _Context) -> int:
    user_hash = _user_hash_argument(args.user_hash).lower()
    if not _USER_HASH.fullmatch(user_hash):
        return _fail(EXIT_USAGE, "o user.hash tem 64 caracteres hexadecimais")
    hasher = UserHasher(context.settings.user_hash_key())
    with unit_of_work(context.factory) as session:
        owner_id = find_account_by_user_hash(session, user_hash, hasher.hash)
        # Reidentificar o hash é ação a rastrear; a busca sem resultado não aponta para ninguém.
        if owner_id is not None:
            _audit(session, AuditEventType.ACCOUNT_LOOKED_UP, owner_id, context.now())
    if owner_id is None:
        return _fail(EXIT_NOT_FOUND, "nenhuma conta tem esse user.hash")
    print(owner_id)
    return EXIT_OK


def _add_confirmation(parser: argparse.ArgumentParser) -> None:
    """`--yes` executa; `--dry-run` só mostra o impacto. Sem nenhum dos dois, mostra e sai 2."""
    confirmation = parser.add_mutually_exclusive_group()
    confirmation.add_argument("--yes", action="store_true", help="confirma e executa")
    confirmation.add_argument(
        "--dry-run", action="store_true", help="só mostra o que mudaria, sem gravar nada"
    )


def _limit_value(text: str, *, maximum: int) -> int | None:
    """Inteiro de 1 a `maximum`, ou `None` para `default`; o resto é erro de uso (saída 2).

    O teto é conferido aqui, antes de abrir a transação: acima dele, o valor estouraria a coluna
    ou o `bigint` do livro-razão (`runs.limits`).
    """
    if text == _DEFAULT_WORD:
        return None
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"use um inteiro positivo ou {_DEFAULT_WORD}") from None
    if value <= 0:
        raise argparse.ArgumentTypeError("o limite precisa ser positivo")
    if value > maximum:
        raise argparse.ArgumentTypeError(f"o limite passa do teto de {maximum}")
    return value


def _set_limits(args: argparse.Namespace, context: _Context) -> int:
    limits = {
        name: getattr(args, name) for name in LIMIT_ITEMS if getattr(args, name) is not _UNCHANGED
    }
    if not limits:
        return _fail(EXIT_USAGE, "nada a mudar: informe ao menos um limite")
    try:
        with unit_of_work(context.factory) as session:
            if find_account(session, args.user) is None:
                return _fail(EXIT_NOT_FOUND, f"conta {args.user} não existe")
            change_account_limits(session, args.user, limits, context.now())
    except capacity.StorageBelowReservedError as error:
        return _fail(EXIT_USAGE, str(error))
    print(f"limites da conta {args.user} atualizados", file=sys.stderr)
    return EXIT_OK


def _usage(args: argparse.Namespace, context: _Context) -> int:
    defaults = QuotaLimits.from_settings(context.settings)
    with unit_of_work(context.factory) as session:
        if find_account(session, args.user) is None:
            return _fail(EXIT_NOT_FOUND, f"conta {args.user} não existe")
        now = transaction_now(session)
        daily = daily_usage(session, args.user, now)
        executor_ms = executor_time_ms(session, args.user, now)
        storage = capacity.usage(session, args.user)
        override = quota_override(session, args.user)
    quota = override.over(defaults)
    lines = [
        ("runs_last_24h", daily.runs),
        ("input_bytes_last_24h", daily.input_bytes),
        ("executor_ms_last_24h", executor_ms),
        ("storage_reserved_bytes", storage.storage_reserved_bytes),
        ("runs_per_24h", quota.runs_per_24h, _origin(override.runs_per_24h)),
        ("input_bytes_per_24h", quota.input_bytes_per_24h, _origin(override.input_bytes_per_24h)),
        (
            "storage_bytes",
            storage.storage_max_bytes,
            _origin(storage.storage_max_bytes, capacity.ACCOUNT_STORAGE_MAX_BYTES),
        ),
    ]
    for line in lines:
        print("\t".join(str(field) for field in line))
    return EXIT_OK


def _positive_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("use um inteiro positivo") from None
    if value <= 0:
        raise argparse.ArgumentTypeError("o valor precisa ser positivo")
    return value


def _positive_hours(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError("use um número positivo de horas") from None
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError("o valor precisa ser positivo e finito")
    return value


def _orphan_files(args: argparse.Namespace, context: _Context) -> int:
    if args.delete_orphans and not args.yes:
        return _fail(EXIT_USAGE, "use --yes depois de conferir a lista")
    if args.yes and not args.delete_orphans:
        return _fail(EXIT_USAGE, "--yes só vale com --delete-orphans")
    storage = FileStorage(context.settings.storage_root)
    modified_before = context.clock() - args.min_age_hours * _SECONDS_PER_HOUR
    if args.delete_orphans:
        return _delete_orphans(context, storage, modified_before, args.limit)
    try:
        with context.factory() as session:
            report = find_orphan_files(
                session, storage, modified_before=modified_before, list_limit=args.limit
            )
    except StorageNotMountedError as error:
        return _fail(EXIT_FAILURE, str(error))
    for file in report.listed:
        print(_orphan_line(file))
    _print_orphan_totals(report, args.limit)
    return EXIT_OK


def _delete_orphans(
    context: _Context, storage: FileStorage, modified_before: float, limit: int
) -> int:
    try:
        with context.factory() as session:
            result = delete_orphan_files(
                session,
                storage,
                modified_before=modified_before,
                limit=limit,
                on_outcome=_print_deletion_outcome,
            )
    except StorageNotMountedError as error:
        return _fail(EXIT_FAILURE, str(error))
    _print_deletion_totals(result, limit)
    return EXIT_FAILURE if result.failed else EXIT_OK


def _print_deletion_outcome(file: OrphanFile, outcome: DeletionOutcome) -> None:
    """Cada desfecho sai na hora, com flush: uma queda no meio deixa o rastro do que já foi."""
    if outcome is DeletionOutcome.DELETED:
        print(_orphan_line(file, category=outcome), flush=True)
    elif outcome is not DeletionOutcome.CHANGED:
        key = ascii(file.key)[1:-1]
        print(f"gs-admin: {outcome}: {key}", file=sys.stderr, flush=True)


def _orphan_line(file: OrphanFile, *, category: str | None = None) -> str:
    # `ascii()` sem as aspas: tab, quebra de linha e não-ASCII na chave nunca partem o TSV.
    key = ascii(file.key)[1:-1]
    modified = datetime.fromtimestamp(file.modified_at, UTC).isoformat()
    return "\t".join([key, str(file.size_bytes), modified, category or file.reason])


def _print_deletion_totals(result: OrphanDeletion, limit: int) -> None:
    deleted_bytes = sum(file.size_bytes for file in result.deleted)
    lines = [
        f"{len(result.deleted)} órfãos sem linha apagados, {deleted_bytes} bytes",
        f"{result.skipped} poupados porque mudaram depois da lista",
        f"{len(result.vanished)} sumiram antes da remoção",
        f"{len(result.tampered)} adulterados (não são arquivo comum), não apagados",
        f"{len(result.failed)} falharam ao apagar",
    ]
    if result.truncated:
        lines.append(f"chegou ao limite de {limit} e sobrou órfão; rode de novo")
    for line in lines:
        print(f"gs-admin: {line}", file=sys.stderr)


def _print_orphan_totals(report: OrphanReport, limit: int) -> None:
    print(
        f"gs-admin: {report.orphan_count} órfãos sem linha, {report.orphan_bytes} bytes",
        file=sys.stderr,
    )
    print(
        f"gs-admin: {report.marked_removed_count} marcados como removidos mas ainda presentes, "
        f"{report.marked_removed_bytes} bytes",
        file=sys.stderr,
    )
    print(
        f"gs-admin: {report.unknown_count} desconhecidos (nome fora dos formatos da aplicação; "
        f"nunca apagados), {report.unknown_bytes} bytes",
        file=sys.stderr,
    )
    if report.truncated:
        print(
            f"gs-admin: listagem truncada em {limit}; os totais acima contam tudo",
            file=sys.stderr,
        )


def _origin(value: int | None, default: int | None = None) -> str:
    return "padrão" if value is None or value == default else "conta"


def _user_hash_argument(value: str) -> str:
    if value != _FROM_STDIN:
        return value
    return sys.stdin.read(_MAX_STDIN_CHARS).strip()


def _listing_line(account: AccountListing) -> str:
    fields = [str(account.id), account.issuer, account.status, account.created_at.isoformat()]
    return "\t".join(fields)


def _audit(session: Session, event: AuditEventType, user_id: UUID, now: datetime) -> None:
    # Ação do administrador no servidor: não há IP de cliente a registrar.
    record_audit_event(
        session,
        event=event,
        user_id=user_id,
        ip=None,
        outcome=AuditOutcome.SUCCESS,
        now=now,
        actor=AuditActor.ADMIN,
    )


def _describe_failure(error: Exception) -> str:
    if not is_database_error(error):
        return f"falha inesperada ({type(error).__qualname__}); detalhes omitidos"
    return f"falha no banco de dados ({_type_and_sqlstate(error)})"


def _type_and_sqlstate(error: BaseException) -> str:
    """Só o tipo e o SQLSTATE: a mensagem pode trazer SQL, host ou valores do usuário."""
    kind = type(error).__qualname__
    sqlstate = database_sqlstate(error)
    return kind if sqlstate is None else f"{kind}, SQLSTATE {sqlstate}"


def _fail(exit_code: int, message: str) -> int:
    print(f"gs-admin: {message}", file=sys.stderr)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
