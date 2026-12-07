"""Tabelas da identidade (docs/GoblinShiftPlan.md, 3.3).

Contas, chaves de API (fatia 3), sessões web, estado transitório do login e auditoria
(fatia 6, migração 0006), as janelas do limite de requisições (fatia 8, migração 0007) e o
evento de aceite dos termos na auditoria (migração 0008).
"""

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    LargeBinary,
    PrimaryKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, CIDR, JSONB

from goblinshift.platform.db import metadata

app_user = Table(
    "app_user",
    metadata,
    Column("id", Uuid, primary_key=True, server_default=func.uuidv7()),
    # Identidade é (emissor, sujeito), nunca e-mail (3.6). Contas do administrador usam um
    # emissor próprio até o login por OIDC/OAuth da fatia 6.
    Column("issuer", Text, nullable=False),
    Column("subject", Text, nullable=False),
    Column("display_name", Text, nullable=False),
    Column("status", Text, nullable=False, server_default="active"),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    # Última versão dos termos aceita e a data do aceite (1.8; ADR 029, `identity/terms.py`).
    Column("terms_version", Text),
    Column("terms_accepted_at", DateTime(timezone=True)),
    # `DELETE /me`: a conta deixa de autenticar na hora e a manutenção a purga em até 24 h.
    Column("deletion_requested_at", DateTime(timezone=True)),
    # Última vez que a manutenção escolheu a conta para a purga: rodízio entre as pendentes (#442).
    Column("purge_attempted_at", DateTime(timezone=True)),
    # Pendente de liberação no cadastro fechado (ADR 023). Só nasce `true`; bloquear ou liberar
    # zera. Não se deduz de `web_session`, que a retenção apaga (migração 0018).
    Column("awaiting_approval", Boolean, nullable=False, server_default=false()),
    UniqueConstraint("issuer", "subject"),
    CheckConstraint("status IN ('active', 'blocked')", name="status"),
    CheckConstraint("length(display_name) BETWEEN 1 AND 200", name="display_name"),
    CheckConstraint("(terms_version IS NULL) = (terms_accepted_at IS NULL)", name="terms"),
    CheckConstraint("length(terms_version) BETWEEN 1 AND 64", name="terms_version"),
    Index(
        None, "deletion_requested_at", postgresql_where=text("deletion_requested_at IS NOT NULL")
    ),
)

api_key = Table(
    "api_key",
    metadata,
    Column("id", Uuid, primary_key=True, server_default=func.uuidv7()),
    Column("owner_id", Uuid, ForeignKey("app_user.id", ondelete="RESTRICT"), nullable=False),
    # Identificador público, exibido e usado para localizar a chave antes de comparar o hash.
    Column("public_id", Text, nullable=False, unique=True),
    # SHA-256 do segredo de 256 bits: alta entropia dispensa hash lento (3.6).
    Column("secret_hash", LargeBinary(32), nullable=False),
    # Os escopos válidos ficam no código, não num CHECK: o conjunto cresce com a API.
    Column("scopes", ARRAY(Text), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Column("revoked_at", DateTime(timezone=True)),
    Column("last_used_at", DateTime(timezone=True)),
    # `Idempotency-Key` da emissão pela sessão (opcional; #442, 57b): a repetição na mesma conta
    # responde 409 com o id desta chave. O formato é o de `runs.acceptance`.
    Column("idem_key", Text),
    Index(None, "owner_id"),
    Index(None, "owner_id", "idem_key", unique=True, postgresql_where=text("idem_key IS NOT NULL")),
    CheckConstraint("octet_length(secret_hash) = 32", name="secret_hash"),
    CheckConstraint("cardinality(scopes) > 0", name="scopes"),
    CheckConstraint("expires_at > created_at", name="expires_at"),
    CheckConstraint("idem_key ~ '^[A-Za-z0-9_-]{16,64}$'", name="idem_key"),
)

# Sessão web opaca e revogável (3.6). O nome evita confusão com a Session do SQLAlchemy.
web_session = Table(
    "web_session",
    metadata,
    Column("id", Uuid, primary_key=True, server_default=func.uuidv7()),
    Column("user_id", Uuid, ForeignKey("app_user.id", ondelete="RESTRICT"), nullable=False),
    # SHA-256 do segredo de 256 bits do cookie, como nas chaves de API.
    Column("secret_hash", LargeBinary(32), nullable=False, unique=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    # Login no provedor: base da autenticação recente de 10 min. O teto absoluto de 8 h conta da
    # abertura da sessão (`start_session`), então `absolute_expires_at > authenticated_at` vale.
    Column("authenticated_at", DateTime(timezone=True), nullable=False),
    Column("last_seen_at", DateTime(timezone=True), nullable=False),
    Column("idle_expires_at", DateTime(timezone=True), nullable=False),
    Column("absolute_expires_at", DateTime(timezone=True), nullable=False),
    Column("revoked_at", DateTime(timezone=True)),
    Index(None, "user_id"),
    Index(None, "absolute_expires_at", postgresql_where=text("revoked_at IS NULL")),
    # A mesma expressão do fim da sessão em `purge.delete_ended_web_sessions`, senão não casa.
    Index(
        "web_session_ended_at_idx", text("least(revoked_at, idle_expires_at, absolute_expires_at)")
    ),
    CheckConstraint("octet_length(secret_hash) = 32", name="secret_hash"),
    # Comparadas a `authenticated_at`, que vem do mesmo relógio da aplicação: `created_at` usa o
    # do banco e não serve de base a prazos calculados no código.
    CheckConstraint("absolute_expires_at > authenticated_at", name="absolute_expires_at"),
    CheckConstraint("idle_expires_at <= absolute_expires_at", name="idle_expires_at"),
)

# Cache do Authlib (`state`, `nonce`, `code_verifier`) durante o login, com TTL de 10 min (3.6).
# O cookie `__Host-gs_login` leva só o marcador; o conteúdo nunca sai do servidor (ADR 025).
login_state = Table(
    "login_state",
    metadata,
    Column("key", Text, primary_key=True),
    Column("value", Text, nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Index(None, "expires_at"),
    CheckConstraint("length(key) BETWEEN 1 AND 200", name="key"),
    CheckConstraint("length(value) <= 4096", name="value"),
)

# Eventos de segurança, guardados 90 dias (1.8). `user_id` não tem FK de propósito: o evento
# sobrevive à purga da conta (ADR 026). Os tipos repetem `AuditEventType`; um teste confere.
audit_event = Table(
    "audit_event",
    metadata,
    Column("id", BigInteger, Identity(always=True), primary_key=True),
    Column("user_id", Uuid),
    Column("event_type", Text, nullable=False),
    Column("outcome", Text, nullable=False),
    # IP truncado: /24 em IPv4 e /48 em IPv6 (3.6).
    Column("ip_prefix", CIDR),
    Column("occurred_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    # `X-Request-ID` da requisição que gerou o evento; no login recusado, é o código que a tela
    # mostra e que a pessoa cita no recurso contra o bloqueio (J-10). Nulo fora de requisição.
    Column("request_id", Uuid),
    # Só no `ACCOUNT_LIMITS_CHANGED` (migração 0016): `{"changes": {<item>: {"old", "new"}}}`.
    # Números e nomes fixos, sem dado pessoal: sai com a linha aos 90 dias (1.7).
    Column("details", JSONB),
    # Quem agiu (migração 0032): `user`, `admin` (`gs-admin`) ou `system`; nulo é evento anterior.
    Column("actor", Text),
    Index(None, "occurred_at"),
    Index(None, "user_id", "occurred_at"),
    CheckConstraint(
        "event_type IN ('LOGIN_SUCCEEDED', 'LOGIN_FAILED', 'LOGOUT', 'LOGOUT_ALL', 'KEY_ISSUED', "
        "'KEY_REVOKED', 'REAUTH_REQUIRED', 'CSRF_FAILED', 'ACCESS_DENIED', "
        "'ACCOUNT_DELETION_REQUESTED', 'ACCOUNT_BLOCKED', 'ACCOUNT_UNBLOCKED', 'TERMS_ACCEPTED', "
        "'ACCOUNT_LIMITS_CHANGED', 'ACCOUNT_CREATED', 'ACCOUNT_LOOKED_UP', 'ACCOUNT_APPROVED', "
        "'WEBHOOK_CREATED', 'WEBHOOK_SECRET_ROTATED', 'WEBHOOK_DELETED')",
        name="event_type",
    ),
    CheckConstraint("actor IN ('user', 'admin', 'system')", name="actor"),
    CheckConstraint(
        "CASE WHEN event_type = 'ACCOUNT_LIMITS_CHANGED' "
        "THEN coalesce(jsonb_typeof(details) = 'object', false) "
        "ELSE details IS NULL END",
        name="details",
    ),
    CheckConstraint("outcome IN ('success', 'failure')", name="outcome"),
    CheckConstraint(
        "masklen(ip_prefix) = CASE family(ip_prefix) WHEN 4 THEN 24 ELSE 48 END",
        name="ip_prefix",
    ),
)

# Contador de janela fixa de um minuto por conta, canal e classe de rota (1.7; ADR 028; #442,
# 49a). O canal é o `Principal.via`: as chaves da conta dividem um balde, e a sessão web tem o
# seu. Dado efêmero: a manutenção apaga as janelas velhas, e a purga da conta as leva junto
# (CASCADE), sem etapa própria. Sem índice em `window_start`: a tabela guarda só as janelas dos
# últimos minutos, e a limpeza lê poucas linhas. Classes e canais repetem `RequestClass` e
# `RequestChannel`; um teste confere.
channel_request_window = Table(
    "channel_request_window",
    metadata,
    Column("owner_id", Uuid, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False),
    Column("channel", Text, nullable=False),
    Column("request_class", Text, nullable=False),
    Column("window_start", DateTime(timezone=True), nullable=False),
    Column("request_count", Integer, nullable=False),
    PrimaryKeyConstraint("owner_id", "channel", "request_class", "window_start"),
    CheckConstraint("channel IN ('session', 'api_key')", name="channel"),
    CheckConstraint(
        "request_class IN ('read', 'command', 'run_create', 'telemetry')", name="request_class"
    ),
    CheckConstraint("request_count > 0", name="request_count"),
)

# A janela sem canal da 0007. O código não grava mais nela desde a 0031; só a réplica anterior ao
# deploy, até sair. A manutenção a esvazia, e o DROP vem num PR seguinte (contract; preflight R4).
legacy_request_window = Table(
    "request_window",
    metadata,
    Column("owner_id", Uuid, ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False),
    Column("request_class", Text, nullable=False),
    Column("window_start", DateTime(timezone=True), nullable=False),
    Column("request_count", Integer, nullable=False),
    PrimaryKeyConstraint("owner_id", "request_class", "window_start"),
    CheckConstraint(
        "request_class IN ('read', 'command', 'run_create', 'telemetry')", name="request_class"
    ),
    CheckConstraint("request_count > 0", name="request_count"),
)
