"""SLOs e alertas do GoblinShift como dados (docs/GoblinShiftPlan.md, 3.7).

As consultas ficam em `sql/`, uma por arquivo, com comentários que explicam cada critério; aqui
elas são lidas, sem os comentários, e montadas com `string.Template` (`${stream}`, `${events}`).
O provisionamento (`provision.py`) só envia o que este módulo descreve.
"""

import struct
from dataclasses import dataclass
from enum import StrEnum
from functools import cache
from ipaddress import IPv4Network, IPv6Network, ip_network
from pathlib import Path
from string import Template

SQL_DIR = Path(__file__).resolve().parent / "sql"

# Janela das duas avaliações da queima, em minutos: a longa é o período do alerta.
LONG_WINDOW_MINUTES = 60
SHORT_WINDOW_DIVISOR = LONG_WINDOW_MINUTES // 15
# Avaliação a cada 5 min: a janela curta de 15 min ainda pega a queima em curso.
BURN_FREQUENCY_MINUTES = 5


class DestinationKey(StrEnum):
    """Para onde um alerta notifica; cada um vira um destino do OpenObserve."""

    URGENT = "urgente"
    WARNING = "aviso"
    HEARTBEAT = "heartbeat"


# Queima de 2x o ritmo permitido gera aviso; 4x ou mais, alerta urgente (3.7).
BURN_LEVELS: tuple[tuple[DestinationKey, int], ...] = (
    (DestinationKey.WARNING, 2),
    (DestinationKey.URGENT, 4),
)
# Depois de notificar, quanto tempo o mesmo alerta fica quieto.
BURN_SILENCE_MINUTES = {DestinationKey.WARNING: 180, DestinationKey.URGENT: 60}


@dataclass(frozen=True)
class Slo:
    """Um SLO baseado em eventos: proporção de bons entre os elegíveis (3.7).

    `budget_denominator` é N na meta 1 - 1/N (99,5% → 200), para a queima comparar inteiros.
    `min_events` é o mínimo de elegíveis na janela de 1 h para a queima disparar; a de 15 min
    exige um quarto dele. `columns` são os atributos do span que a consulta lê, já com os nomes
    do OpenObserve: o provisionamento os declara no stream antes de validar as consultas.
    """

    name: str
    budget_denominator: int
    min_events: int
    columns: tuple[str, ...]

    @property
    def target(self) -> float:
        return 1 - 1 / self.budget_denominator

    @property
    def min_events_short(self) -> int:
        return -(-self.min_events // SHORT_WINDOW_DIVISOR)

    def events_sql(self, stream: str) -> str:
        return _render(f"{self.name}.eventos.sql", stream=stream)

    def sli_sql(self, stream: str) -> str:
        return _render("sli.sql", events=self.events_sql(stream))

    def burn_sql(self, stream: str, burn_rate: int) -> str:
        return _render(
            "queima.sql",
            events=self.events_sql(stream),
            min_events_long=str(self.min_events),
            min_events_short=str(self.min_events_short),
            budget_denominator=str(self.budget_denominator),
            burn_rate=str(burn_rate),
        )


_HTTP_COLUMNS = ("main", "http_method", "http_route", "http_status_code")

# Mínimos: 1 ruim em `min_events` precisa ficar abaixo do aviso (2/N), senão uma falha isolada
# dispara (3.7). Com N = 200, mais de 100 eventos; com N = 100, mais de 50.
SLOS: tuple[Slo, ...] = (
    Slo("aceitacao", 200, 101, (*_HTTP_COLUMNS, "error_code", "duration_ms")),
    Slo(
        "execucao",
        100,
        51,
        ("main", "error_code", "run_duration_ms", "slo_execution_eligible"),
    ),
    Slo(
        "download",
        200,
        101,
        (*_HTTP_COLUMNS, "http_response_first_byte_ms", "http_response_completed"),
    ),
)


def slo_named(name: str) -> Slo:
    for slo in SLOS:
        if slo.name == name:
            return slo
    raise KeyError(name)


@dataclass(frozen=True)
class Alert:
    """Um alerta agendado: dispara quando a consulta devolve uma linha ou mais."""

    name: str
    description: str
    stream_type: str
    stream_name: str
    sql: str
    period_minutes: int
    frequency_minutes: int
    silence_minutes: int
    destination: DestinationKey


DISK_STREAM = "system_filesystem_utilization"
EDGE_STREAM = "edge_refusals"
CLOUDFLARE_IPS_FILE = (
    Path(__file__).resolve().parents[2] / "docker" / "gateway" / "sites" / "cloudflare-ips.conf"
)
_CLOUDFLARE_RULE_PREFIX = "remote_ip "
_IPV4_TRUNCATED_PREFIX = 24
_IPV6_TRUNCATED_PREFIX = 48
_PRIVATE_CLIENT_CONDITIONS: tuple[str, ...] = (
    "client LIKE '10.%'",
    "(client LIKE '172.%' AND TRY_CAST(split_part(client, '.', 2) AS BIGINT) BETWEEN 16 AND 31)",
    "client LIKE '192.168.%'",
    "lower(client) LIKE 'fc__:%'",
    "lower(client) LIKE 'fd__:%'",
)

# Atributos dos spans que as causas abaixo leem, com os nomes do OpenObserve ("." vira "_"); o
# provisionamento os declara no stream junto com os dos SLOs.
CAUSE_COLUMNS: tuple[str, ...] = (
    "main",
    "maintenance_runs_stuck_stopping",
    "maintenance_queue_stalled_runs",
    "maintenance_retention_backlog_growing",
    "maintenance_purge_limit_reached",
    "maintenance_accounts_deletion_overdue",
    "maintenance_audit_events_overdue",
    "maintenance_storage_global_reserved_bytes",
    "maintenance_storage_global_max_bytes",
    "maintenance_missing_sweep_skipped",
    "maintenance_missing_governor_tripped",
    "maintenance_objects_marked_missing",
    "maintenance_objects_missing_unreadable",
    "maintenance_file_removals_pending",
    "maintenance_missing_sweep_failed",
    "maintenance_tmp_parts_sweep_failed",
    "maintenance_failed_cycles",
    "maintenance_executor_image_missing",
    "maintenance_executor_image_probe_failed",
    "maintenance_webhooks_pending",
    "maintenance_webhooks_overdue",
    "maintenance_webhooks_dispatch_failed",
    "webhook_outcome",
    "webhook_error_code",
    "webhook_event_type",
    "webhook_duration_ms",
    "alert_purge_file_not_removed",
    "alert_capacity_divergence",
    "alert_capacity_over_max",
    "alert_upload_without_reservation",
    "alert_run_without_reservation",
    "alert_executor_start_failed",
    "alert_input_tampered",
    "alert_google_auth_time_missing",
    "alert_login_state_cap",
    "alert_login_failure_audit_cap",
    "api_saturation_rejected",
)


@dataclass(frozen=True)
class _SpanCause:
    """Causa lida do stream de traces: um arquivo SQL e a política de aviso."""

    name: str
    description: str
    period_minutes: int
    silence_minutes: int
    destination: DestinationKey


# Avaliadas a cada 5 min; a manutenção emite um span a cada 30 s.
_SPAN_CAUSE_FREQUENCY_MINUTES = 5
# Mais longo que a suspensão da manutenção pelas sondas da aceitação, que é esperada (ADR 017).
ABSENCE_PERIOD_MINUTES = 30
SPAN_CAUSES: tuple[_SpanCause, ...] = (
    _SpanCause(
        "causa-execucao-presa",
        "Execução presa em stopping há mais de 10 min: o executor não confirmou a parada e a "
        "Run segura a vaga da tentativa. Veja o runbook em deploy/openobserve/README.md.",
        period_minutes=10,
        silence_minutes=60,
        destination=DestinationKey.URGENT,
    ),
    _SpanCause(
        "causa-fila-parada",
        "Fila parada: Run elegível há mais de 10 min e nenhuma tentativa viva; o worker parece "
        "fora. Sem ação, a Run vence em QUEUE_EXPIRED. Veja o runbook em "
        "deploy/openobserve/README.md.",
        period_minutes=10,
        silence_minutes=60,
        destination=DestinationKey.URGENT,
    ),
    _SpanCause(
        "causa-retencao-atrasada",
        "Retenção acumulando: um acúmulo da retenção cresceu por três voltas seguidas sem o ciclo "
        "falhar (lote pequeno ou linha presa por trava). Veja o runbook em "
        "deploy/openobserve/README.md.",
        period_minutes=10,
        silence_minutes=180,
        destination=DestinationKey.WARNING,
    ),
    _SpanCause(
        "causa-limitador-de-exclusoes",
        "Limitador de exclusões da manutenção acionado: havia mais de 500 objetos ou 2 GiB a "
        "remover numa volta. Confira se a exclusão em massa é legítima; veja o runbook.",
        period_minutes=10,
        silence_minutes=180,
        destination=DestinationKey.WARNING,
    ),
    _SpanCause(
        "causa-exclusao-de-conta-atrasada",
        "Exclusão de conta pedida há 20 h ou mais e ainda não concluída; o prazo do DELETE /me é "
        "24 h. Veja o runbook em deploy/openobserve/README.md.",
        period_minutes=10,
        silence_minutes=60,
        destination=DestinationKey.URGENT,
    ),
    _SpanCause(
        "causa-auditoria-atrasada",
        "Retenção da auditoria atrasada: há eventos com mais de 91 dias, e a promessa é 90. A "
        "entrada passou do que o laço apaga no prazo de cada ciclo; veja o runbook.",
        period_minutes=10,
        silence_minutes=180,
        destination=DestinationKey.WARNING,
    ),
    _SpanCause(
        "causa-capacidade-global",
        "Armazenamento reservado no ambiente acima de 85% do teto global nos últimos 15 min. "
        "Veja o runbook em deploy/openobserve/README.md.",
        period_minutes=15,
        silence_minutes=240,
        destination=DestinationKey.WARNING,
    ),
    _SpanCause(
        "causa-storage-sem-sentinela",
        "Varredura de objetos ausentes suspensa: falta a sentinela de montagem na raiz do "
        "storage, quase sempre o filesystem desmontado. Veja o runbook.",
        period_minutes=10,
        silence_minutes=180,
        destination=DestinationKey.WARNING,
    ),
    _SpanCause(
        "causa-limitador-de-ausentes",
        "Limitador da varredura de objetos ausentes acionado: arquivos demais sumidos num lote e "
        "nada marcado. Storage errado ou backup antigo restaurado; veja o runbook.",
        period_minutes=10,
        silence_minutes=180,
        destination=DestinationKey.WARNING,
    ),
    _SpanCause(
        "causa-objetos-ausentes",
        "Objetos marcados missing: o arquivo sumiu do storage montado. Esperado depois de "
        "restaurar o banco de um backup; fora disso, investigue. Veja o runbook.",
        period_minutes=10,
        silence_minutes=180,
        destination=DestinationKey.WARNING,
    ),
    _SpanCause(
        "causa-objetos-ilegiveis",
        "Varredura de objetos ausentes com objetos ilegíveis: o disco devolveu erro que não é "
        "ausência (EIO, permissão). O log da manutenção traz errno e chaves; veja o runbook.",
        period_minutes=10,
        silence_minutes=180,
        destination=DestinationKey.WARNING,
    ),
    _SpanCause(
        "causa-arquivos-nao-removidos",
        "Arquivo segue no disco depois de a exclusão ser confirmada no banco: a remoção pela "
        "outbox falhou em três voltas ou mais. O log do processo traz a chave; veja o runbook.",
        period_minutes=10,
        silence_minutes=180,
        destination=DestinationKey.WARNING,
    ),
    _SpanCause(
        "causa-varredura-falhou",
        "Varredura de objetos ausentes falhando em três voltas ou mais nos últimos 10 min. O "
        "traceback está no log da manutenção; veja o runbook.",
        period_minutes=10,
        silence_minutes=180,
        destination=DestinationKey.WARNING,
    ),
    _SpanCause(
        "causa-temporarios-no-storage",
        "Limpeza dos temporários .part do storage falhando em três voltas ou mais nos últimos 10 "
        "min: o que uma queda deixou no disco não é apagado. O traceback está no log da "
        "manutenção; veja o runbook.",
        period_minutes=10,
        silence_minutes=180,
        destination=DestinationKey.WARNING,
    ),
    _SpanCause(
        "causa-ciclos-falhando",
        "Ciclo da manutenção falhando em três voltas ou mais nos últimos 10 min. O log da "
        "manutenção traz o ciclo e o traceback; veja o runbook.",
        period_minutes=10,
        silence_minutes=60,
        destination=DestinationKey.URGENT,
    ),
    _SpanCause(
        "causa-capacidade-divergente",
        "Livro-razão de capacidade divergente dos pools ou acima do teto. A reconciliação corrige "
        "o pool, mas a origem precisa ser achada; veja o runbook.",
        period_minutes=10,
        silence_minutes=180,
        destination=DestinationKey.WARNING,
    ),
    _SpanCause(
        "causa-sem-reserva",
        "Upload ou publicação sem reserva de capacidade: a operação seguiu e a reconciliação adota "
        "o objeto, mas isso só cabe a registros antigos. Veja o runbook.",
        period_minutes=10,
        silence_minutes=180,
        destination=DestinationKey.WARNING,
    ),
    _SpanCause(
        "causa-login-anonimo-no-teto",
        "Login sem autenticação no teto da aplicação. O teto global de estados de login vivos "
        "recusou inícios novos (login_state_cap): enquanto durar, ninguém consegue começar um "
        "login, e quem já estava no provedor termina. Ou o teto de LOGIN_FAILED sem conta por "
        "minuto deixou recusas só no log (login_failure_audit_cap). Veja o runbook em "
        "deploy/openobserve/README.md.",
        period_minutes=10,
        silence_minutes=180,
        destination=DestinationKey.WARNING,
    ),
    _SpanCause(
        "causa-executor-nao-iniciou",
        "Executor não chegou a rodar em três tentativas ou mais nos últimos 10 min: as Runs "
        "terminam em INFRA_POISON. São duas causas, e o log do worker diz qual. O executor-ctl "
        "recusou o start (log executor não iniciou): leia o motivo no campo error_reason antes de "
        "agir; work_area_dirty também conta, e a imagem no daemon é a primeira suspeita só com "
        "docker_unavailable. Ou a área de trabalho da tentativa não foi criada antes do start (log "
        "área de trabalho falhou, com o errno): confira a montagem de /srv/goblinshift/exec-work, "
        "não a imagem. Veja o runbook em deploy/openobserve/README.md.",
        period_minutes=10,
        silence_minutes=60,
        destination=DestinationKey.URGENT,
    ),
    _SpanCause(
        "causa-entrada-adulterada",
        "O storage tem um objeto adulterado (symlink ou diretório no lugar do arquivo): incidente "
        "de integridade. Se a Run o usou, terminou INPUT_TAMPERED e fica fora do SLO. O log do "
        "worker traz run_id e a posição da entrada, e o da manutenção traz as chaves; veja o "
        "runbook em deploy/openobserve/README.md.",
        period_minutes=10,
        silence_minutes=60,
        destination=DestinationKey.URGENT,
    ),
    _SpanCause(
        "causa-google-sem-auth-time",
        "Login no Google sem auth_time: a recência da sessão cai na hora do callback, e um "
        "navegador já logado no Google abre DELETE /me e a emissão de chave sem senha. Ligue "
        "Session age claims no Google Auth Platform (ADR 065); veja o runbook em "
        "deploy/openobserve/README.md.",
        period_minutes=10,
        silence_minutes=180,
        destination=DestinationKey.WARNING,
    ),
    _SpanCause(
        "causa-api-saturada",
        "API recusando pedidos no teto de concorrência do uvicorn (503 antes da aplicação, fora "
        "dos SLOs) em três minutos ou mais dos últimos 10 min. Veja o runbook em "
        "deploy/openobserve/README.md.",
        period_minutes=10,
        silence_minutes=60,
        destination=DestinationKey.URGENT,
    ),
    _SpanCause(
        "causa-imagem-executor-ausente",
        "A imagem do executor saiu do daemon e a próxima Run vai falhar: o executor-ctl não baixa "
        "imagem. Refaça a release ou o docker pull do digest; veja o runbook.",
        period_minutes=10,
        silence_minutes=60,
        destination=DestinationKey.URGENT,
    ),
    _SpanCause(
        "causa-sonda-imagem-falhou",
        "A sonda da imagem do executor falhou em dez voltas ou mais nos últimos 10 min: Docker ou "
        "executor-ctl parados. O log da manutenção traz o motivo; veja o runbook.",
        period_minutes=10,
        silence_minutes=180,
        destination=DestinationKey.WARNING,
    ),
    _SpanCause(
        "causa-manutencao-sem-ciclo",
        "Nenhuma volta da manutenção concluída em 30 min: processo parado ou travado. Veja o "
        "runbook em deploy/openobserve/README.md.",
        period_minutes=ABSENCE_PERIOD_MINUTES,
        silence_minutes=60,
        destination=DestinationKey.URGENT,
    ),
    _SpanCause(
        "causa-sem-traces",
        "Nenhum evento chegou ao stream de traces em 30 min: confira a exportação da aplicação e "
        "o Collector. Veja o runbook em deploy/openobserve/README.md.",
        period_minutes=ABSENCE_PERIOD_MINUTES,
        silence_minutes=60,
        destination=DestinationKey.URGENT,
    ),
    _SpanCause(
        "causa-webhooks-atrasados",
        "Fila de webhooks com entregas atrasadas há mais de 5 min ou falhas de despacho na "
        "manutenção em três voltas ou mais nos últimos 10 min. Veja o runbook em "
        "deploy/openobserve/README.md.",
        period_minutes=10,
        silence_minutes=180,
        destination=DestinationKey.WARNING,
    ),
    _SpanCause(
        "causa-webhooks-falhando",
        "Cinco ou mais entregas de webhook falharam em definitivo nos últimos 15 min (excluindo "
        "bloqueios SSRF). Veja o runbook em deploy/openobserve/README.md.",
        period_minutes=15,
        silence_minutes=180,
        destination=DestinationKey.WARNING,
    ),
    _SpanCause(
        "causa-webhooks-ssrf-bloqueado",
        "Três ou mais entregas de webhook bloqueadas pelo filtro anti-SSRF nos últimos 15 min "
        "(possível abuso ou destino resolvendo para IP interno). Veja o runbook em "
        "deploy/openobserve/README.md.",
        period_minutes=15,
        silence_minutes=180,
        destination=DestinationKey.WARNING,
    ),
)


def cloudflare_ranges(path: Path = CLOUDFLARE_IPS_FILE) -> tuple[IPv4Network | IPv6Network, ...]:
    """Faixas da Cloudflare lidas de `cloudflare-ips.conf`, válidas para IPs truncados."""
    rules = [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    if not rules:
        raise ValueError(f"{path.name} sem nenhuma faixa")
    ranges: list[IPv4Network | IPv6Network] = []
    for rule in rules:
        if not rule.startswith(_CLOUDFLARE_RULE_PREFIX):
            raise ValueError(f"linha inesperada em {path.name}: {rule}")
        network = ip_network(rule.removeprefix(_CLOUDFLARE_RULE_PREFIX).strip(), strict=True)
        max_prefix = (
            _IPV4_TRUNCATED_PREFIX if isinstance(network, IPv4Network) else _IPV6_TRUNCATED_PREFIX
        )
        if network.prefixlen > max_prefix:
            raise ValueError(
                f"faixa {network} mais estreita que o truncamento /{max_prefix} do log de acesso"
            )
        ranges.append(network)
    return tuple(ranges)


def cidr_sql_conditions(network: IPv4Network | IPv6Network) -> list[str]:
    """Condições SQL sobre `client` (/24 v4, /48 v6) equivalentes à faixa `network`."""
    if isinstance(network, IPv4Network):
        return _ipv4_cidr_conditions(network)
    return _ipv6_cidr_conditions(network)


def _ipv4_cidr_conditions(network: IPv4Network) -> list[str]:
    if network.prefixlen > _IPV4_TRUNCATED_PREFIX:
        raise ValueError(f"faixa IPv4 mais estreita que /24: {network}")
    a0, b0, c0, _ = network.network_address.packed
    a1, b1, c1, _ = network.broadcast_address.packed
    if network.prefixlen <= 8:
        if a0 == a1:
            return [f"client LIKE '{a0}.%'"]
        return [f"TRY_CAST(split_part(client, '.', 1) AS BIGINT) BETWEEN {a0} AND {a1}"]
    if network.prefixlen <= 16:
        if b0 == b1:
            return [f"client LIKE '{a0}.{b0}.%'"]
        return [
            f"(client LIKE '{a0}.%' AND TRY_CAST(split_part(client, '.', 2) AS BIGINT) "
            f"BETWEEN {b0} AND {b1})"
        ]
    if c0 == c1:
        return [f"client LIKE '{a0}.{b0}.{c0}.%'"]
    return [
        f"(client LIKE '{a0}.{b0}.%' AND TRY_CAST(split_part(client, '.', 3) AS BIGINT) "
        f"BETWEEN {c0} AND {c1})"
    ]


def _ipv6_cidr_conditions(network: IPv6Network) -> list[str]:
    if network.prefixlen > _IPV6_TRUNCATED_PREFIX:
        raise ValueError(f"faixa IPv6 mais estreita que /48: {network}")
    h1_start, h2_start, h3_start = struct.unpack("!HHH", network.network_address.packed[:6])
    h1_end, h2_end, h3_end = struct.unpack("!HHH", network.broadcast_address.packed[:6])
    if network.prefixlen <= 16:
        return [
            "(lower(client) LIKE '0:%' OR client = '::')"
            if h1 == 0
            else f"lower(client) LIKE '{h1:x}:%'"
            for h1 in range(h1_start, h1_end + 1)
        ]
    if network.prefixlen <= 32:
        return [
            f"(lower(client) LIKE '{h1_start:x}:0:%' OR lower(client) LIKE '{h1_start:x}::%')"
            if h2 == 0
            else f"lower(client) LIKE '{h1_start:x}:{h2:x}:%'"
            for h2 in range(h2_start, h2_end + 1)
        ]
    conditions: list[str] = []
    for h3 in range(h3_start, h3_end + 1):
        if h3 == 0 and h2_start == 0:
            conditions.append(
                f"(lower(client) LIKE '{h1_start:x}:0:0:%' OR lower(client) LIKE '{h1_start:x}::%')"
            )
        elif h3 == 0:
            conditions.append(
                f"(lower(client) LIKE '{h1_start:x}:{h2_start:x}:0:%' "
                f"OR lower(client) LIKE '{h1_start:x}:{h2_start:x}::%')"
            )
        else:
            conditions.append(f"lower(client) LIKE '{h1_start:x}:{h2_start:x}:{h3:x}:%'")
    return conditions


def _client_ranges_sql(cloudflare_ips_path: Path = CLOUDFLARE_IPS_FILE) -> str:
    conditions = list(_PRIVATE_CLIENT_CONDITIONS)
    for network in cloudflare_ranges(cloudflare_ips_path):
        conditions.extend(cidr_sql_conditions(network))
    return "\n    OR ".join(conditions)


def alerts(stream: str, prefix: str, edge_stream: str = EDGE_STREAM) -> list[Alert]:
    """Todos os alertas: queima por SLO e nível, causas, ausência de telemetria e o heartbeat."""
    return [
        *(
            _burn_alert(slo, level, rate, stream, prefix)
            for slo in SLOS
            for level, rate in BURN_LEVELS
        ),
        Alert(
            name=f"{prefix}causa-fila-cheia",
            description=(
                "Fila global cheia há mais de 15 min: POST /runs recusado com QUEUE_FULL em cada "
                "fatia de 5 min. Falta capacidade; veja o runbook em deploy/openobserve/README.md."
            ),
            stream_type="traces",
            stream_name=stream,
            sql=_render("causa-fila-cheia.sql", stream=stream),
            period_minutes=15,
            frequency_minutes=5,
            silence_minutes=60,
            destination=DestinationKey.URGENT,
        ),
        Alert(
            name=f"{prefix}causa-disco",
            description=(
                "Filesystem do PostgreSQL, do storage ou da telemetria acima de 85% nos últimos "
                "10 min (a linha traz o ponto de montagem). Veja o runbook."
            ),
            stream_type="metrics",
            stream_name=DISK_STREAM,
            sql=_render("causa-disco.sql"),
            period_minutes=10,
            frequency_minutes=5,
            silence_minutes=240,
            destination=DestinationKey.URGENT,
        ),
        *(_span_alert(cause, stream, prefix) for cause in SPAN_CAUSES),
        Alert(
            name=f"{prefix}causa-borda-sem-ip-real",
            description=(
                "Recusas 429 da borda com IP privado ou faixa da Cloudflare nos últimos 10 min: "
                "a chave do limite colapsou no Nginx (set_real_ip_from) ou no gateway "
                "(cloudflare-ips.conf). Veja o runbook em deploy/openobserve/README.md."
            ),
            stream_type="logs",
            stream_name=edge_stream,
            sql=_render(
                "causa-borda-sem-ip-real.sql",
                stream=edge_stream,
                client_ranges=_client_ranges_sql(),
            ),
            period_minutes=10,
            frequency_minutes=5,
            silence_minutes=60,
            destination=DestinationKey.URGENT,
        ),
        Alert(
            name=f"{prefix}causa-borda-limitando",
            description=(
                "Cinco clientes distintos ou mais recusados com 429 pela borda em pelo menos 3 "
                "dos últimos 10 min: confira primeiro se os clientes são faixas da Cloudflare "
                "antes de revisar as zonas do Nginx. Veja o runbook."
            ),
            stream_type="logs",
            stream_name=edge_stream,
            sql=_render("causa-borda-limitando.sql", stream=edge_stream),
            period_minutes=10,
            frequency_minutes=5,
            silence_minutes=180,
            destination=DestinationKey.WARNING,
        ),
        Alert(
            name=f"{prefix}heartbeat",
            description="Heartbeat dos alertas: pinga o healthchecks.io a cada hora.",
            stream_type="metrics",
            stream_name=DISK_STREAM,
            sql=_render("heartbeat.sql"),
            period_minutes=60,
            frequency_minutes=60,
            silence_minutes=0,
            destination=DestinationKey.HEARTBEAT,
        ),
    ]


def _span_alert(cause: _SpanCause, stream: str, prefix: str) -> Alert:
    return Alert(
        name=f"{prefix}{cause.name}",
        description=cause.description,
        stream_type="traces",
        stream_name=stream,
        sql=_render(f"{cause.name}.sql", stream=stream),
        period_minutes=cause.period_minutes,
        frequency_minutes=_SPAN_CAUSE_FREQUENCY_MINUTES,
        silence_minutes=cause.silence_minutes,
        destination=cause.destination,
    )


def _burn_alert(slo: Slo, level: DestinationKey, burn_rate: int, stream: str, prefix: str) -> Alert:
    return Alert(
        name=f"{prefix}slo-{slo.name}-{level.value}",
        description=(
            f"SLO de {slo.name} (meta {slo.target:.1%}) queimando o orçamento a {burn_rate}x o "
            f"ritmo permitido ou mais, na última hora e nos últimos 15 min. Veja o runbook em "
            f"deploy/openobserve/README.md."
        ),
        stream_type="traces",
        stream_name=stream,
        sql=slo.burn_sql(stream, burn_rate),
        period_minutes=LONG_WINDOW_MINUTES,
        frequency_minutes=BURN_FREQUENCY_MINUTES,
        silence_minutes=BURN_SILENCE_MINUTES[level],
        destination=level,
    )


def _render(file_name: str, **values: str) -> str:
    """Consulta do arquivo, sem comentários, com os marcadores substituídos.

    `substitute` falha com um marcador sem valor, em vez de mandar `${x}` ao OpenObserve.
    """
    return Template(_without_comments(file_name)).substitute(values)


@cache
def _without_comments(file_name: str) -> str:
    lines = (SQL_DIR / file_name).read_text(encoding="utf-8").splitlines()
    return "\n".join(line for line in lines if not line.lstrip().startswith("--")).strip()
