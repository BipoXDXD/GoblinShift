"""Dashboards do OpenObserve v1.1.2 como código (design 2026-12-07, §3.2).

Cada painel consulta exclusivamente colunas declaradas no schema (`TRACE_COLUMNS` em traces,
`LOG_COLUMNS` em `edge_stream` e `service_name='goblinshift-ci'` em `ci_stream`), evitando falhas
em instâncias recém-provisionadas.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from string import Template
from typing import Any

from openobserve.catalog import EDGE_STREAM, slo_named

_DASHBOARD_VERSION = 8
_EMPTY_FILTER: dict[str, object] = {
    "type": "list",
    "values": [],
    "logicalOperator": "AND",
    "filterType": "list",
}


@dataclass(frozen=True)
class Dashboard:
    """Um dashboard provisionável no OpenObserve v1.1.2."""

    title: str
    description: str
    tabs: tuple[dict[str, Any], ...]
    default_relative_period: str = "1h"

    def payload(self) -> dict[str, Any]:
        """Corpo v8 compatível com `POST /api/{org}/dashboards` e `PUT .../dashboards/{id}`."""
        return {
            "version": _DASHBOARD_VERSION,
            "title": self.title,
            "description": self.description,
            "tabs": list(self.tabs),
            "variables": {"list": [], "showDynamicFilters": False},
            "defaultDatetimeDuration": {
                "type": "relative",
                "relativeTimePeriod": self.default_relative_period,
            },
        }


def dashboards(
    stream: str,
    prefix: str,
    edge_stream: str = EDGE_STREAM,
    ci_stream: str = "default",
) -> list[Dashboard]:
    """Os três dashboards operacionais com o prefixo pedido."""
    return [
        _slos_dashboard(stream, prefix),
        _edge_and_post_opening_dashboard(stream, prefix, edge_stream),
        _webhooks_and_ci_dashboard(stream, prefix, ci_stream),
    ]


def _sql(template: str, **values: str) -> str:
    return Template(template).substitute(values)


def _slos_dashboard(stream: str, prefix: str) -> Dashboard:
    aceitacao_sql = slo_named("aceitacao").events_sql(stream)
    execucao_sql = slo_named("execucao").events_sql(stream)
    download_sql = slo_named("download").events_sql(stream)
    panels = [
        _panel(
            "sli-aceitacao",
            1,
            "metric",
            "SLI Aceitação (%)",
            "Proporção de respostas boas entre eventos elegíveis de POST /runs.",
            stream,
            "traces",
            _sql(
                "SELECT COALESCE(100.0 * sum(good) / NULLIF(count(*), 0), 100.0) AS sli_pct "
                "FROM ($events) AS events",
                events=aceitacao_sql,
            ),
            y=("sli_pct",),
            layout=(0, 0, 64, 4),
        ),
        _panel(
            "sli-execucao",
            2,
            "metric",
            "SLI Execução (%)",
            "Proporção de Runs elegíveis concluídas sem falha de infraestrutura em até 5 min.",
            stream,
            "traces",
            _sql(
                "SELECT COALESCE(100.0 * sum(good) / NULLIF(count(*), 0), 100.0) AS sli_pct "
                "FROM ($events) AS events",
                events=execucao_sql,
            ),
            y=("sli_pct",),
            layout=(64, 0, 64, 4),
        ),
        _panel(
            "sli-download",
            3,
            "metric",
            "SLI Download (%)",
            "Proporção de downloads 2xx completos com primeiro byte abaixo de 1 s.",
            stream,
            "traces",
            _sql(
                "SELECT COALESCE(100.0 * sum(good) / NULLIF(count(*), 0), 100.0) AS sli_pct "
                "FROM ($events) AS events",
                events=download_sql,
            ),
            y=("sli_pct",),
            layout=(128, 0, 64, 4),
        ),
        _panel(
            "eventos-aceitacao",
            4,
            "line",
            "Eventos Elegíveis — Aceitação",
            "Bons e ruins ao longo do tempo para o SLO de aceitação.",
            stream,
            "traces",
            _sql(
                "SELECT histogram(_timestamp) AS ts, sum(good) AS bons, sum(1 - good) AS ruins "
                "FROM ($events) AS events GROUP BY ts ORDER BY ts",
                events=aceitacao_sql,
            ),
            x=("ts",),
            y=("bons", "ruins"),
            layout=(0, 4, 64, 7),
        ),
        _panel(
            "eventos-execucao",
            5,
            "line",
            "Eventos Elegíveis — Execução",
            "Bons e ruins ao longo do tempo para o SLO de execução.",
            stream,
            "traces",
            _sql(
                "SELECT histogram(_timestamp) AS ts, sum(good) AS bons, sum(1 - good) AS ruins "
                "FROM ($events) AS events GROUP BY ts ORDER BY ts",
                events=execucao_sql,
            ),
            x=("ts",),
            y=("bons", "ruins"),
            layout=(64, 4, 64, 7),
        ),
        _panel(
            "eventos-download",
            6,
            "line",
            "Eventos Elegíveis — Download",
            "Bons e ruins ao longo do tempo para o SLO de download.",
            stream,
            "traces",
            _sql(
                "SELECT histogram(_timestamp) AS ts, sum(good) AS bons, sum(1 - good) AS ruins "
                "FROM ($events) AS events GROUP BY ts ORDER BY ts",
                events=download_sql,
            ),
            x=("ts",),
            y=("bons", "ruins"),
            layout=(128, 4, 64, 7),
        ),
        _panel(
            "falhas-por-codigo",
            7,
            "table",
            "Queima e Falhas por Código",
            "Contagem de eventos amplos com error_code preenchido.",
            stream,
            "traces",
            _sql(
                'SELECT error_code, count(*) AS total FROM "$stream" '
                "WHERE main = 'true' AND COALESCE(error_code, '') <> '' "
                "GROUP BY error_code ORDER BY total DESC LIMIT 20",
                stream=stream,
            ),
            x=("error_code",),
            y=("total",),
            layout=(0, 11, 192, 7),
        ),
    ]
    return Dashboard(
        title=f"{prefix}slos-e-queima",
        description="SLIs dos três SLOs (aceitação, execução e download) e eventos de queima.",
        tabs=(_tab("slos", "SLOs e Queima", panels),),
    )


def _edge_and_post_opening_dashboard(stream: str, prefix: str, edge_stream: str) -> Dashboard:
    panels = [
        _panel(
            "borda-429-serie",
            1,
            "line",
            "Recusas 429 na Borda",
            "Volume agregado de recusas 429 emitidas pelo Nginx.",
            edge_stream,
            "logs",
            _sql(
                "SELECT histogram(_timestamp) AS ts, COALESCE(sum(TRY_CAST(count AS BIGINT)), 0) "
                'AS recusas FROM "$edge_stream" WHERE TRY_CAST(status AS BIGINT) = 429 '
                "GROUP BY ts ORDER BY ts",
                edge_stream=edge_stream,
            ),
            x=("ts",),
            y=("recusas",),
            layout=(0, 0, 96, 7),
        ),
        _panel(
            "api-saturacao-serie",
            2,
            "line",
            "Saturação da API (503)",
            "Requisições recusadas nos tetos de concorrência da API.",
            stream,
            "traces",
            _sql(
                "SELECT histogram(_timestamp) AS ts, "
                "COALESCE(sum(TRY_CAST(api_saturation_rejected AS BIGINT)), 0) AS rejeitadas "
                "FROM \"$stream\" WHERE main = 'true' AND operation_name = 'api.saturation' "
                "GROUP BY ts ORDER BY ts",
                stream=stream,
            ),
            x=("ts",),
            y=("rejeitadas",),
            layout=(96, 0, 96, 7),
        ),
        _panel(
            "borda-rotas-429",
            3,
            "table",
            "Rotas e Métodos Recusados (Borda)",
            "Caminhos mais atingidos pelo limit_req na borda.",
            edge_stream,
            "logs",
            _sql(
                "SELECT method, path, COALESCE(sum(TRY_CAST(count AS BIGINT)), 0) AS recusas "
                'FROM "$edge_stream" WHERE TRY_CAST(status AS BIGINT) = 429 '
                "GROUP BY method, path ORDER BY recusas DESC LIMIT 20",
                edge_stream=edge_stream,
            ),
            x=("method", "path"),
            y=("recusas",),
            layout=(0, 7, 96, 7),
        ),
        _panel(
            "tetos-login-auth",
            4,
            "table",
            "Tetos de Login e Auth",
            "Contadores de limite de login anônimo e auth_time ausente.",
            stream,
            "traces",
            _sql(
                "SELECT "
                "COALESCE(sum(TRY_CAST(alert_login_state_cap AS BIGINT)), 0) AS login_state_cap, "
                "COALESCE(sum(TRY_CAST(alert_login_failure_audit_cap AS BIGINT)), 0) "
                "AS login_failure_audit_cap, "
                "COALESCE(sum(TRY_CAST(alert_google_auth_time_missing AS BIGINT)), 0) "
                "AS google_sem_auth_time "
                "FROM \"$stream\" WHERE main = 'true'",
                stream=stream,
            ),
            y=("login_state_cap", "login_failure_audit_cap", "google_sem_auth_time"),
            layout=(96, 7, 96, 7),
        ),
        _panel(
            "storage-global-uso",
            5,
            "metric",
            "Capacidade Global Reservada (%)",
            "Pico percentual de reserva global no período.",
            stream,
            "traces",
            _sql(
                "SELECT COALESCE(max(100.0 * TRY_CAST(maintenance_storage_global_reserved_bytes "
                "AS DOUBLE) / NULLIF(TRY_CAST(maintenance_storage_global_max_bytes AS DOUBLE), "
                "0)), 0.0) AS uso_pct FROM \"$stream\" WHERE main = 'true' "
                "AND operation_name = 'maintenance.cycle'",
                stream=stream,
            ),
            y=("uso_pct",),
            layout=(0, 14, 64, 5),
        ),
        _panel(
            "manutencao-ciclos-falhos",
            6,
            "line",
            "Ciclos de Manutenção Falhando",
            "Ciclos com exceção ou passo falho na manutenção.",
            stream,
            "traces",
            _sql(
                "SELECT histogram(_timestamp) AS ts, "
                "COALESCE(sum(TRY_CAST(maintenance_failed_cycles AS BIGINT)), 0) AS falhas "
                "FROM \"$stream\" WHERE main = 'true' AND operation_name = 'maintenance.cycle' "
                "GROUP BY ts ORDER BY ts",
                stream=stream,
            ),
            x=("ts",),
            y=("falhas",),
            layout=(64, 14, 128, 5),
        ),
    ]
    return Dashboard(
        title=f"{prefix}borda-e-pos-abertura",
        description="Recusas da borda, saturação da API, tetos de login e saúde da manutenção.",
        tabs=(_tab("borda", "Borda e Pós-Abertura", panels),),
    )


def _webhooks_and_ci_dashboard(stream: str, prefix: str, ci_stream: str) -> Dashboard:
    panels = [
        _panel(
            "webhooks-desfechos",
            1,
            "line",
            "Entregas de Webhook por Desfecho",
            "Contagem de entregas webhook.delivery por desfecho ao longo do tempo.",
            stream,
            "traces",
            _sql(
                "SELECT histogram(_timestamp) AS ts, "
                "sum(CASE WHEN webhook_outcome = 'delivered' THEN 1 ELSE 0 END) AS entregues, "
                "sum(CASE WHEN webhook_outcome = 'retry' THEN 1 ELSE 0 END) AS retentativas, "
                "sum(CASE WHEN webhook_outcome = 'failed' THEN 1 ELSE 0 END) AS falhas, "
                "sum(CASE WHEN webhook_outcome = 'canceled' THEN 1 ELSE 0 END) AS canceladas "
                "FROM \"$stream\" WHERE main = 'true' AND operation_name = 'webhook.delivery' "
                "GROUP BY ts ORDER BY ts",
                stream=stream,
            ),
            x=("ts",),
            y=("entregues", "retentativas", "falhas", "canceladas"),
            layout=(0, 0, 96, 7),
        ),
        _panel(
            "webhooks-latencia",
            2,
            "line",
            "Latência de Webhooks (ms)",
            "Duração média e máxima das tentativas de entrega.",
            stream,
            "traces",
            _sql(
                "SELECT histogram(_timestamp) AS ts, "
                "avg(TRY_CAST(webhook_duration_ms AS DOUBLE)) AS media_ms, "
                "max(TRY_CAST(webhook_duration_ms AS DOUBLE)) AS max_ms "
                "FROM \"$stream\" WHERE main = 'true' AND operation_name = 'webhook.delivery' "
                "GROUP BY ts ORDER BY ts",
                stream=stream,
            ),
            x=("ts",),
            y=("media_ms", "max_ms"),
            layout=(96, 0, 96, 7),
        ),
        _panel(
            "webhooks-backlog",
            3,
            "line",
            "Backlog de Webhooks (Manutenção)",
            "Entregas pendentes, atrasadas (> 5 min) e falhas de despacho por volta.",
            stream,
            "traces",
            _sql(
                "SELECT histogram(_timestamp) AS ts, "
                "COALESCE(max(TRY_CAST(maintenance_webhooks_pending AS BIGINT)), 0) AS pendentes, "
                "COALESCE(max(TRY_CAST(maintenance_webhooks_overdue AS BIGINT)), 0) AS atrasadas, "
                "COALESCE(sum(TRY_CAST(maintenance_webhooks_dispatch_failed AS BIGINT)), 0) "
                "AS falhas_despacho "
                "FROM \"$stream\" WHERE main = 'true' AND operation_name = 'maintenance.cycle' "
                "GROUP BY ts ORDER BY ts",
                stream=stream,
            ),
            x=("ts",),
            y=("pendentes", "atrasadas", "falhas_despacho"),
            layout=(0, 7, 96, 7),
        ),
        _panel(
            "webhooks-erros-ssrf",
            4,
            "table",
            "Erros e Bloqueios SSRF de Webhooks",
            "Falhas e retentativas agrupadas por webhook_error_code e webhook_event_type.",
            stream,
            "traces",
            _sql(
                "SELECT COALESCE(webhook_error_code, 'none') AS codigo_erro, "
                "webhook_event_type, count(*) AS total "
                "FROM \"$stream\" WHERE main = 'true' AND operation_name = 'webhook.delivery' "
                "AND webhook_outcome IN ('failed', 'retry') "
                "GROUP BY COALESCE(webhook_error_code, 'none'), webhook_event_type "
                "ORDER BY total DESC LIMIT 20",
                stream=stream,
            ),
            x=("codigo_erro", "webhook_event_type"),
            y=("total",),
            layout=(96, 7, 96, 7),
        ),
        _panel(
            "ci-eventos-serie",
            5,
            "line",
            "Eventos Observados da CI",
            "Série temporal de registros OTLP emitidos por goblinshift-ci.",
            ci_stream,
            "logs",
            _sql(
                'SELECT histogram(_timestamp) AS ts, count(*) AS eventos FROM "$ci_stream" '
                "WHERE service_name = 'goblinshift-ci' GROUP BY ts ORDER BY ts",
                ci_stream=ci_stream,
            ),
            x=("ts",),
            y=("eventos",),
            layout=(0, 14, 128, 6),
        ),
        _panel(
            "ci-total-eventos",
            6,
            "metric",
            "Total de Logs da CI",
            "Total de eventos observados do serviço goblinshift-ci na janela.",
            ci_stream,
            "logs",
            _sql(
                'SELECT count(*) AS eventos FROM "$ci_stream" '
                "WHERE service_name = 'goblinshift-ci'",
                ci_stream=ci_stream,
            ),
            y=("eventos",),
            layout=(128, 14, 64, 6),
        ),
    ]
    return Dashboard(
        title=f"{prefix}webhooks-e-ci",
        description="Entregas, backlog e falhas SSRF de webhooks junto aos sinais de CI.",
        tabs=(_tab("webhooks-ci", "Webhooks e CI", panels),),
    )


def _tab(tab_id: str, name: str, panels: list[dict[str, Any]]) -> dict[str, Any]:
    return {"tabId": tab_id, "name": name, "panels": panels}


def _axis(column: str) -> dict[str, Any]:
    return {"label": column, "alias": column, "column": column}


def _panel(
    panel_id: str,
    index: int,
    panel_type: str,
    title: str,
    description: str,
    stream: str,
    stream_type: str,
    sql: str,
    *,
    x: Sequence[str] = (),
    y: Sequence[str] = (),
    layout: tuple[int, int, int, int],
) -> dict[str, Any]:
    lx, ly, lw, lh = layout
    return {
        "id": panel_id,
        "type": panel_type,
        "title": title,
        "description": description,
        "config": {"show_legends": panel_type in {"line", "bar"}},
        "queryType": "sql",
        "queries": [
            {
                "query": sql,
                "customQuery": True,
                "fields": {
                    "stream": stream,
                    "stream_type": stream_type,
                    "x": [_axis(col) for col in x],
                    "y": [_axis(col) for col in y],
                    "z": [],
                    "filter": dict(_EMPTY_FILTER),
                },
                "config": {"promql_legend": "", "layer_type": "scatter"},
            }
        ],
        "layout": {"x": lx, "y": ly, "w": lw, "h": lh, "i": index},
    }
