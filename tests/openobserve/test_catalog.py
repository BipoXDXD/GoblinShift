"""Catálogo de SLOs e alertas (docs/GoblinShiftPlan.md, 3.7), sem OpenObserve."""

import re
from ipaddress import IPv4Network, IPv6Network, ip_network
from pathlib import Path
from typing import Any

import pytest

from goblinshift.entrypoints.api.saturation import REJECTED_ATTRIBUTE, SATURATION_SPAN
from openobserve.catalog import (
    BURN_LEVELS,
    CAUSE_COLUMNS,
    CLOUDFLARE_IPS_FILE,
    EDGE_STREAM,
    SLOS,
    Alert,
    DestinationKey,
    Slo,
    alerts,
    cidr_sql_conditions,
    cloudflare_ranges,
    slo_named,
)
from openobserve.provision import LOG_COLUMNS, LOG_SEED_RECORD, TRACE_COLUMNS, provision
from scripts.cloudflare_ips import read_ranges as read_gateway_cloudflare_ranges

PREFIX = "gs-"
SRC = Path(__file__).resolve().parents[2] / "src" / "goblinshift"

ABSENCE_ALERTS = ("gs-causa-manutencao-sem-ciclo", "gs-causa-sem-traces")
# As sondas da aceitação param a manutenção por até 20 min, com a API sem tráfego (ADR 017).
ACCEPTANCE_SUSPENSION_MINUTES = 20

# Cada evento `alert=` do log e o alerta que o torna visível fora da VPS.
LOG_EVENT_ALERTS = {
    "account_deletion_overdue": "gs-causa-exclusao-de-conta-atrasada",
    "audit_retention_behind": "gs-causa-auditoria-atrasada",
    "capacity_divergence": "gs-causa-capacidade-divergente",
    "capacity_over_max": "gs-causa-capacidade-divergente",
    "executor_image_missing": "gs-causa-imagem-executor-ausente",
    "executor_image_probe_failed": "gs-causa-sonda-imagem-falhou",
    "executor_start_failed": "gs-causa-executor-nao-iniciou",
    "google_auth_time_missing": "gs-causa-google-sem-auth-time",
    "input_tampered": "gs-causa-entrada-adulterada",
    "login_failure_audit_cap": "gs-causa-login-anonimo-no-teto",
    "login_state_cap": "gs-causa-login-anonimo-no-teto",
    "missing_governor": "gs-causa-limitador-de-ausentes",
    "missing_sweep_failed": "gs-causa-varredura-falhou",
    "objects_missing": "gs-causa-objetos-ausentes",
    "objects_unreadable": "gs-causa-objetos-ilegiveis",
    "purge_file_not_removed": "gs-causa-arquivos-nao-removidos",
    "purge_governor": "gs-causa-limitador-de-exclusoes",
    "retention_backlog_growing": "gs-causa-retencao-atrasada",
    "run_without_reservation": "gs-causa-sem-reserva",
    "storage_unreachable": "gs-causa-storage-sem-sentinela",
    "upload_without_reservation": "gs-causa-sem-reserva",
    "webhooks_overdue": "gs-causa-webhooks-atrasados",
}
# Evento que a causa lê pela contagem do `maintenance.cycle`, não por `alert_<evento>`. Só cabe a
# quem é emitido dentro da manutenção: fora dela, a contagem do ciclo não enxerga o evento.
CYCLE_COUNTERS = {
    "account_deletion_overdue": "maintenance_accounts_deletion_overdue",
    "audit_retention_behind": "maintenance_audit_events_overdue",
    "executor_image_missing": "maintenance_executor_image_missing",
    "executor_image_probe_failed": "maintenance_executor_image_probe_failed",
    "missing_governor": "maintenance_missing_governor_tripped",
    "missing_sweep_failed": "maintenance_missing_sweep_failed",
    "objects_missing": "maintenance_objects_marked_missing",
    "objects_unreadable": "maintenance_objects_missing_unreadable",
    "purge_governor": "maintenance_purge_limit_reached",
    "retention_backlog_growing": "maintenance_retention_backlog_growing",
    "storage_unreachable": "maintenance_missing_sweep_skipped",
    "webhooks_overdue": "maintenance_webhooks_overdue",
}
MAINTENANCE_MODULES = {"entrypoints/maintenance.py", "runs/maintenance.py"}


def test_os_tres_slos_do_plano_com_as_metas() -> None:
    targets = {slo.name: 1 - 1 / slo.budget_denominator for slo in SLOS}

    assert targets == pytest.approx({"aceitacao": 0.995, "execucao": 0.99, "download": 0.995})


@pytest.mark.parametrize("slo", SLOS, ids=lambda slo: slo.name)
@pytest.mark.parametrize(("level", "burn_rate"), BURN_LEVELS)
def test_uma_falha_sozinha_nunca_dispara_a_queima(
    slo: Slo, level: DestinationKey, burn_rate: int
) -> None:
    # A queima dispara com bad * N >= taxa * elegíveis. Com o mínimo de eventos na janela longa,
    # um único evento ruim não pode chegar lá (3.7: "uma falha em vinte requisições não pode
    # acordar ninguém").
    assert 1 * slo.budget_denominator < burn_rate * slo.min_events


def test_niveis_de_queima_sao_aviso_em_2x_e_urgente_em_4x() -> None:
    assert dict(BURN_LEVELS) == {DestinationKey.WARNING: 2, DestinationKey.URGENT: 4}


def test_janela_curta_exige_um_quarto_do_minimo_da_longa_arredondado_para_cima() -> None:
    assert (slo_named("aceitacao").min_events, slo_named("aceitacao").min_events_short) == (101, 26)
    assert (slo_named("execucao").min_events, slo_named("execucao").min_events_short) == (51, 13)


def test_catalogo_tem_queima_por_slo_e_nivel_causas_e_heartbeat() -> None:
    names = {alert.name for alert in alerts(stream="default", prefix=PREFIX)}

    assert names == {
        "gs-slo-aceitacao-aviso",
        "gs-slo-aceitacao-urgente",
        "gs-slo-execucao-aviso",
        "gs-slo-execucao-urgente",
        "gs-slo-download-aviso",
        "gs-slo-download-urgente",
        "gs-causa-fila-cheia",
        "gs-causa-disco",
        "gs-causa-execucao-presa",
        "gs-causa-fila-parada",
        "gs-causa-retencao-atrasada",
        "gs-causa-limitador-de-exclusoes",
        "gs-causa-exclusao-de-conta-atrasada",
        "gs-causa-auditoria-atrasada",
        "gs-causa-capacidade-global",
        "gs-causa-storage-sem-sentinela",
        "gs-causa-limitador-de-ausentes",
        "gs-causa-objetos-ausentes",
        "gs-causa-objetos-ilegiveis",
        "gs-causa-arquivos-nao-removidos",
        "gs-causa-varredura-falhou",
        "gs-causa-temporarios-no-storage",
        "gs-causa-ciclos-falhando",
        "gs-causa-capacidade-divergente",
        "gs-causa-sem-reserva",
        "gs-causa-login-anonimo-no-teto",
        "gs-causa-executor-nao-iniciou",
        "gs-causa-entrada-adulterada",
        "gs-causa-google-sem-auth-time",
        "gs-causa-imagem-executor-ausente",
        "gs-causa-sonda-imagem-falhou",
        "gs-causa-manutencao-sem-ciclo",
        "gs-causa-sem-traces",
        "gs-causa-api-saturada",
        "gs-causa-borda-sem-ip-real",
        "gs-causa-borda-limitando",
        "gs-causa-webhooks-atrasados",
        "gs-causa-webhooks-falhando",
        "gs-causa-webhooks-ssrf-bloqueado",
        "gs-heartbeat",
    }
    assert len(names) == 40


def test_queima_urgente_vai_ao_destino_urgente_e_aviso_ao_de_aviso() -> None:
    by_name = {alert.name: alert for alert in alerts(stream="default", prefix=PREFIX)}

    assert by_name["gs-slo-download-urgente"].destination is DestinationKey.URGENT
    assert by_name["gs-slo-download-aviso"].destination is DestinationKey.WARNING
    assert by_name["gs-heartbeat"].destination is DestinationKey.HEARTBEAT


def test_queima_avalia_a_janela_de_uma_hora() -> None:
    burn = next(a for a in alerts(stream="default", prefix=PREFIX) if a.name.endswith("urgente"))

    assert burn.period_minutes == 60


@pytest.mark.parametrize("alert", alerts(stream="trafego", prefix=PREFIX), ids=lambda a: a.name)
def test_sql_renderizado_sem_marcador_nem_comentario(alert: Alert) -> None:
    assert "$" not in alert.sql
    assert "--" not in alert.sql
    # Alertas agendados do OpenObserve recusam SELECT * (ADR 013).
    assert not re.search(r"select\s+\*", alert.sql, re.IGNORECASE)


def test_sql_de_traces_le_o_stream_pedido() -> None:
    traces = [a for a in alerts(stream="trafego", prefix=PREFIX) if a.stream_type == "traces"]

    assert traces
    for alert in traces:
        assert alert.stream_name == "trafego"
        assert 'FROM "trafego"' in alert.sql


def test_alerta_de_disco_le_o_stream_de_metricas() -> None:
    disk = next(a for a in alerts(stream="trafego", prefix=PREFIX) if a.name == "gs-causa-disco")

    assert (disk.stream_type, disk.stream_name) == ("metrics", "system_filesystem_utilization")


def test_heartbeat_le_as_metricas_que_chegam_mesmo_sem_trafego() -> None:
    by_name = {a.name: a for a in alerts(stream="trafego", prefix=PREFIX)}

    heartbeat = by_name["gs-heartbeat"]
    assert (heartbeat.stream_type, heartbeat.stream_name) == (
        "metrics",
        "system_filesystem_utilization",
    )


@pytest.mark.parametrize("slo", SLOS, ids=lambda slo: slo.name)
def test_colunas_declaradas_aparecem_no_sql_do_slo(slo: Slo) -> None:
    sql = slo.events_sql("default")

    for column in slo.columns:
        assert re.search(rf"\b{column}\b", sql), column


def test_prefixo_nomeia_todos_os_alertas() -> None:
    assert all(a.name.startswith("teste-") for a in alerts(stream="s", prefix="teste-"))


@pytest.mark.parametrize("alert", alerts(stream="s", prefix=PREFIX), ids=lambda a: a.name)
def test_descricao_cabe_no_json_do_template_sem_escape(alert: Alert) -> None:
    # O template do webhook põe a descrição dentro de uma string JSON, sem escapar.
    assert not set(alert.description) & {'"', "\\", "\n", "\r", "\t"}


def test_alertas_da_manutencao_leem_o_span_do_ciclo_no_stream_de_traces() -> None:
    names = {
        "gs-causa-execucao-presa",
        "gs-causa-fila-parada",
        "gs-causa-retencao-atrasada",
        "gs-causa-limitador-de-exclusoes",
        "gs-causa-exclusao-de-conta-atrasada",
        "gs-causa-auditoria-atrasada",
        "gs-causa-capacidade-global",
        "gs-causa-storage-sem-sentinela",
        "gs-causa-limitador-de-ausentes",
        "gs-causa-objetos-ausentes",
        "gs-causa-objetos-ilegiveis",
        "gs-causa-arquivos-nao-removidos",
        "gs-causa-varredura-falhou",
        "gs-causa-temporarios-no-storage",
        "gs-causa-ciclos-falhando",
        "gs-causa-imagem-executor-ausente",
        "gs-causa-sonda-imagem-falhou",
        "gs-causa-manutencao-sem-ciclo",
        "gs-causa-webhooks-atrasados",
    }
    chosen = [a for a in alerts(stream="s", prefix=PREFIX) if a.name in names]

    assert len(chosen) == len(names)
    for alert in chosen:
        assert (alert.stream_type, alert.stream_name) == ("traces", "s"), alert.name
        assert "operation_name = 'maintenance.cycle'" in alert.sql, alert.name


def test_colunas_dos_alertas_da_manutencao_sao_declaradas() -> None:
    for column in CAUSE_COLUMNS:
        assert column in TRACE_COLUMNS
    assert "maintenance_runs_stuck_stopping" in CAUSE_COLUMNS
    assert "maintenance_queue_stalled_runs" in CAUSE_COLUMNS


def test_fila_parada_acorda_o_destino_urgente_lendo_a_contagem_do_ciclo() -> None:
    [alert] = [a for a in alerts(stream="s", prefix=PREFIX) if a.name == "gs-causa-fila-parada"]

    assert alert.destination is DestinationKey.URGENT
    assert (alert.period_minutes, alert.silence_minutes) == (10, 60)
    assert "maintenance_queue_stalled_runs" in alert.sql


def test_retencao_atrasada_avisa_a_partir_de_tres_voltas_de_acumulo() -> None:
    [alert] = [
        a for a in alerts(stream="s", prefix=PREFIX) if a.name == "gs-causa-retencao-atrasada"
    ]

    assert alert.destination is DestinationKey.WARNING
    assert (alert.period_minutes, alert.silence_minutes) == (10, 180)
    assert "maintenance_retention_backlog_growing AS BIGINT)) >= 3" in alert.sql


@pytest.mark.parametrize("log", ["executor não iniciou", "área de trabalho falhou"])
def test_aviso_do_executor_que_nao_inicia_cita_o_log_de_cada_causa(log: str) -> None:
    # Start recusado e área de trabalho não criada levam ao mesmo alerta: a notificação diz qual
    # log procurar, com os nomes do runbook e do log que o coordenador emite.
    alert = next(
        a for a in alerts(stream="s", prefix=PREFIX) if a.name == "gs-causa-executor-nao-iniciou"
    )
    emitter = (SRC / "runs" / "worker" / "coordinator.py").read_text(encoding="utf-8")

    assert f"log {log}" in alert.description
    assert f'"{log}"' in emitter


def test_executor_que_nao_inicia_avisa_no_destino_urgente_lendo_o_span_da_tentativa() -> None:
    alert = next(
        a for a in alerts(stream="s", prefix=PREFIX) if a.name == "gs-causa-executor-nao-iniciou"
    )

    assert alert.destination is DestinationKey.URGENT
    assert (alert.stream_type, alert.stream_name) == ("traces", "s")
    assert "alert_executor_start_failed" in CAUSE_COLUMNS
    assert "operation_name = 'attempt'" in alert.sql
    assert (alert.period_minutes, alert.frequency_minutes, alert.silence_minutes) == (10, 5, 60)


def test_imagem_ausente_acorda_e_sonda_falhando_so_avisa() -> None:
    by_name = {alert.name: alert for alert in alerts(stream="s", prefix=PREFIX)}

    missing = by_name["gs-causa-imagem-executor-ausente"]
    assert missing.destination is DestinationKey.URGENT
    assert (missing.period_minutes, missing.frequency_minutes, missing.silence_minutes) == (
        10,
        5,
        60,
    )
    assert "HAVING count(*) > 0" in missing.sql
    failing = by_name["gs-causa-sonda-imagem-falhou"]
    assert failing.destination is DestinationKey.WARNING
    assert (failing.period_minutes, failing.frequency_minutes, failing.silence_minutes) == (
        10,
        5,
        180,
    )
    assert "HAVING count(*) >= 10" in failing.sql


def test_causas_da_varredura_de_ausentes_vao_ao_destino_de_aviso() -> None:
    by_name = {alert.name: alert for alert in alerts(stream="default", prefix=PREFIX)}

    for name in (
        "gs-causa-storage-sem-sentinela",
        "gs-causa-limitador-de-ausentes",
        "gs-causa-objetos-ausentes",
        "gs-causa-objetos-ilegiveis",
        "gs-causa-arquivos-nao-removidos",
        "gs-causa-varredura-falhou",
        "gs-causa-temporarios-no-storage",
    ):
        assert by_name[name].destination is DestinationKey.WARNING, name


def test_falha_da_limpeza_de_temporarios_e_lida_por_um_alerta() -> None:
    # A contagem `tmp_parts_sweep_failed` da manutenção só ia ao log: sem alerta, o storage
    # enchendo de `.part` ficava invisível fora da VPS. `tmp_parts_bytes` fica sem limiar, porque
    # inclui upload em curso.
    emitter = (SRC / "runs" / "maintenance.py").read_text(encoding="utf-8")
    alert = next(
        a for a in alerts(stream="s", prefix=PREFIX) if a.name == "gs-causa-temporarios-no-storage"
    )

    assert '"tmp_parts_sweep_failed"' in emitter
    assert "maintenance_tmp_parts_sweep_failed" in CAUSE_COLUMNS
    assert "maintenance_tmp_parts_sweep_failed" in alert.sql
    assert "tmp_parts_bytes" not in alert.sql
    assert (alert.period_minutes, alert.frequency_minutes, alert.silence_minutes) == (10, 5, 180)
    assert "HAVING count(*) >= 3" in alert.sql


def test_contadores_lidos_pelas_causas_sao_declarados() -> None:
    # Coluna fora de CAUSE_COLUMNS não existe no stream quando o provisionamento valida a consulta.
    for alert in alerts(stream="s", prefix=PREFIX):
        for column in re.findall(r"\b(?:maintenance|alert|api|webhook)_\w+", alert.sql):
            assert column in CAUSE_COLUMNS, f"{alert.name}: {column}"


def test_causas_de_webhooks_no_catalogo_e_colunas_declaradas() -> None:
    expected_columns = {
        "maintenance_webhooks_pending",
        "maintenance_webhooks_overdue",
        "maintenance_webhooks_dispatch_failed",
        "webhook_outcome",
        "webhook_error_code",
        "webhook_event_type",
        "webhook_duration_ms",
    }
    assert expected_columns <= set(CAUSE_COLUMNS)

    by_name = {alert.name: alert for alert in alerts(stream="s", prefix=PREFIX)}
    atrasados = by_name["gs-causa-webhooks-atrasados"]
    assert atrasados.destination is DestinationKey.WARNING
    assert (atrasados.period_minutes, atrasados.frequency_minutes, atrasados.silence_minutes) == (
        10,
        5,
        180,
    )
    assert "maintenance_webhooks_overdue" in atrasados.sql
    assert "maintenance_webhooks_dispatch_failed" in atrasados.sql
    assert "HAVING count(*) >= 3" in atrasados.sql

    falhando = by_name["gs-causa-webhooks-falhando"]
    assert falhando.destination is DestinationKey.WARNING
    assert (falhando.period_minutes, falhando.frequency_minutes, falhando.silence_minutes) == (
        15,
        5,
        180,
    )
    assert "operation_name = 'webhook.delivery'" in falhando.sql
    assert "webhook_outcome = 'failed'" in falhando.sql
    assert "ssrf_blocked" in falhando.sql
    assert "HAVING count(*) >= 5" in falhando.sql

    ssrf = by_name["gs-causa-webhooks-ssrf-bloqueado"]
    assert ssrf.destination is DestinationKey.WARNING
    assert (ssrf.period_minutes, ssrf.frequency_minutes, ssrf.silence_minutes) == (15, 5, 180)
    assert "operation_name = 'webhook.delivery'" in ssrf.sql
    assert "webhook_error_code = 'ssrf_blocked'" in ssrf.sql
    assert "HAVING count(*) >= 3" in ssrf.sql


def modules_emitting_log_events() -> dict[str, set[str]]:
    modules: dict[str, set[str]] = {}
    for path in SRC.rglob("*.py"):
        for event in _log_events(path.read_text(encoding="utf-8")):
            modules.setdefault(event, set()).add(path.relative_to(SRC).as_posix())
    return modules


def _log_events(source: str) -> set[str]:
    # O evento vem como literal ou como constante do próprio módulo (`"alert": NOME`).
    constants = dict(re.findall(r'^([A-Z_]+) = "(\w+)"$', source, flags=re.MULTILINE))
    events = set(re.findall(r'"alert": "(\w+)"', source))
    events |= {constants[name] for name in re.findall(r'"alert": ([A-Z_]+)\b', source)}
    return events


def test_todo_evento_de_alerta_do_log_tem_um_alerta_no_catalogo() -> None:
    # Os logs não são exportados: evento novo sem alerta fica invisível fora da VPS.
    names = {alert.name for alert in alerts(stream="s", prefix=PREFIX)}

    assert set(modules_emitting_log_events()) == set(LOG_EVENT_ALERTS)
    assert set(LOG_EVENT_ALERTS.values()) <= names


@pytest.mark.parametrize(("event", "name"), LOG_EVENT_ALERTS.items(), ids=lambda value: value)
def test_o_alerta_le_o_proprio_evento(event: str, name: str) -> None:
    by_name = {alert.name: alert for alert in alerts(stream="s", prefix=PREFIX)}
    sql = by_name[name].sql

    if f"alert_{event}" in sql:
        return
    assert CYCLE_COUNTERS[event] in sql
    assert modules_emitting_log_events()[event] <= MAINTENANCE_MODULES


@pytest.mark.parametrize("name", ABSENCE_ALERTS)
def test_ausencia_tolera_a_suspensao_da_manutencao_pela_aceitacao(name: str) -> None:
    by_name = {alert.name: alert for alert in alerts(stream="s", prefix=PREFIX)}

    assert by_name[name].period_minutes > ACCEPTANCE_SUSPENSION_MINUTES


@pytest.mark.parametrize(
    "name", (*ABSENCE_ALERTS, "gs-causa-ciclos-falhando"), ids=lambda name: name
)
def test_o_que_cala_os_outros_alertas_vai_ao_destino_urgente(name: str) -> None:
    by_name = {alert.name: alert for alert in alerts(stream="s", prefix=PREFIX)}

    assert by_name[name].destination is DestinationKey.URGENT


@pytest.mark.parametrize("slo", SLOS, ids=lambda slo: slo.name)
def test_sli_e_queima_so_contam_o_evento_amplo(slo: Slo) -> None:
    # A API também exporta um span por consulta ao banco, no mesmo stream.
    assert "main = 'true'" in slo.sli_sql("s")
    assert "main = 'true'" in slo.burn_sql("s", 14)


def test_todo_alerta_sobre_traces_so_conta_o_evento_amplo() -> None:
    trace_alerts = [
        alert for alert in alerts(stream="s", prefix=PREFIX) if alert.stream_type == "traces"
    ]

    assert trace_alerts
    for alert in trace_alerts:
        assert "main = 'true'" in alert.sql, alert.name


@pytest.mark.parametrize("name", ABSENCE_ALERTS)
def test_ausencia_le_o_stream_de_traces_e_dispara_sem_nenhuma_linha(name: str) -> None:
    by_name = {alert.name: alert for alert in alerts(stream="s", prefix=PREFIX)}

    alert = by_name[name]
    assert (alert.stream_type, alert.stream_name) == ("traces", "s")
    assert "HAVING count(*) = 0" in alert.sql
    # A semente do provisionamento (`main = false`) não pode contar como telemetria viva.
    assert "main = 'true'" in alert.sql


def test_api_saturada_le_o_span_da_janela_e_avisa_no_destino_urgente() -> None:
    alert = next(a for a in alerts(stream="s", prefix=PREFIX) if a.name == "gs-causa-api-saturada")

    assert alert.destination is DestinationKey.URGENT
    assert (alert.stream_type, alert.stream_name) == ("traces", "s")
    assert "operation_name = 'api.saturation'" in alert.sql
    assert "api_saturation_rejected" in CAUSE_COLUMNS
    assert (alert.period_minutes, alert.frequency_minutes, alert.silence_minutes) == (10, 5, 60)


def test_api_saturada_le_o_atributo_e_o_span_que_a_api_exporta() -> None:
    # O nome no OpenObserve troca "." por "_": uma mudança só de um lado cala o alerta.
    alert = next(a for a in alerts(stream="s", prefix=PREFIX) if a.name == "gs-causa-api-saturada")

    assert f"operation_name = '{SATURATION_SPAN}'" in alert.sql
    assert REJECTED_ATTRIBUTE.replace(".", "_") in alert.sql


def test_borda_sem_ip_real_le_o_stream_de_logs_e_avisa_no_urgente() -> None:
    alert = next(
        a
        for a in alerts(stream="s", prefix=PREFIX, edge_stream="borda_teste")
        if a.name == "gs-causa-borda-sem-ip-real"
    )

    assert alert.destination is DestinationKey.URGENT
    assert (alert.stream_type, alert.stream_name) == ("logs", "borda_teste")
    assert 'FROM "borda_teste"' in alert.sql
    assert (alert.period_minutes, alert.frequency_minutes, alert.silence_minutes) == (10, 5, 60)
    assert "client LIKE '10.%'" in alert.sql
    assert "BETWEEN 16 AND 31" in alert.sql
    assert "client LIKE '192.168.%'" in alert.sql
    assert "lower(client) LIKE 'fc__:%'" in alert.sql
    assert "lower(client) LIKE 'fd__:%'" in alert.sql


def test_borda_limitando_le_o_stream_de_logs_e_avisa_com_cinco_clientes_em_tres_minutos() -> None:
    alert = next(
        a for a in alerts(stream="s", prefix=PREFIX) if a.name == "gs-causa-borda-limitando"
    )

    assert alert.destination is DestinationKey.WARNING
    assert (alert.stream_type, alert.stream_name) == ("logs", EDGE_STREAM)
    assert f'FROM "{EDGE_STREAM}"' in alert.sql
    assert (alert.period_minutes, alert.frequency_minutes, alert.silence_minutes) == (10, 5, 180)
    assert "HAVING count(DISTINCT client) >= 5" in alert.sql
    assert "HAVING count(*) >= 3" in alert.sql


def test_faixas_da_cloudflare_do_alerta_batem_com_o_gateway_e_cabem_no_truncamento() -> None:
    gateway_ranges = read_gateway_cloudflare_ranges(CLOUDFLARE_IPS_FILE)
    catalog_ranges = cloudflare_ranges()
    alert = next(
        a for a in alerts(stream="s", prefix=PREFIX) if a.name == "gs-causa-borda-sem-ip-real"
    )

    assert catalog_ranges == tuple(gateway_ranges)
    for network in catalog_ranges:
        if isinstance(network, IPv4Network):
            assert network.prefixlen <= 24
        else:
            assert isinstance(network, IPv6Network)
            assert network.prefixlen <= 48
        for condition in cidr_sql_conditions(network):
            assert condition in alert.sql


@pytest.mark.parametrize(
    "cidr",
    ["203.0.113.0/25", "2001:db8:1:8000::/49"],
)
def test_recusa_faixa_cloudflare_mais_estreita_que_o_truncamento(tmp_path: Path, cidr: str) -> None:
    conf = tmp_path / "cloudflare-ips.conf"
    conf.write_text(f"remote_ip {cidr}\n", encoding="utf-8")

    with pytest.raises(ValueError, match="mais estreita"):
        cloudflare_ranges(conf)
    with pytest.raises(ValueError, match="mais estreita"):
        cidr_sql_conditions(ip_network(cidr))


def test_cidr_sql_conditions_cobre_prefixos_v4_e_v6() -> None:
    assert cidr_sql_conditions(ip_network("10.0.0.0/8")) == ["client LIKE '10.%'"]
    assert cidr_sql_conditions(ip_network("172.64.0.0/13")) == [
        "(client LIKE '172.%' AND TRY_CAST(split_part(client, '.', 2) AS BIGINT) BETWEEN 64 AND 71)"
    ]
    assert cidr_sql_conditions(ip_network("198.41.128.0/17")) == [
        "(client LIKE '198.41.%' AND TRY_CAST(split_part(client, '.', 3) AS BIGINT) "
        "BETWEEN 128 AND 255)"
    ]
    assert cidr_sql_conditions(ip_network("203.0.113.0/24")) == ["client LIKE '203.0.113.%'"]
    assert cidr_sql_conditions(ip_network("2400:cb00::/32")) == ["lower(client) LIKE '2400:cb00:%'"]
    assert len(cidr_sql_conditions(ip_network("2a06:98c0::/29"))) == 8
    assert cidr_sql_conditions(ip_network("2001:db8:1::/48")) == [
        "lower(client) LIKE '2001:db8:1:%'"
    ]


def test_provision_semeia_stream_de_logs_antes_de_validar_consultas() -> None:
    events: list[tuple[str, object]] = []

    class FakeApi:
        def __init__(self) -> None:
            self._log_fields: set[str] = set()

        def stream_fields(self, _stream: str, stream_type: str) -> set[str]:
            if stream_type == "logs":
                return set(self._log_fields)
            return set(TRACE_COLUMNS)

        def ingest_logs(self, stream: str, records: list[dict[str, Any]]) -> None:
            events.append(("ingest_logs", (stream, records)))
            for record in records:
                self._log_fields.update(record.keys())

        def search(self, _sql: str, stream_type: str, *_args: object) -> list[dict[str, Any]]:
            events.append(("search", stream_type))
            assert stream_type != "logs" or set(LOG_COLUMNS) <= self._log_fields
            return []

        def save_template(self, *_args: object) -> bool:
            return True

        def save_destination(self, *_args: object) -> bool:
            return True

        def alerts_named(self, _prefix: str) -> dict[str, str]:
            return {}

        def dashboards_named(self, _prefix: str) -> dict[str, str]:
            return {}

        def create_alert(self, _payload: dict[str, Any]) -> None:
            return None

    edge_alerts = [
        a for a in alerts(stream="s", prefix=PREFIX) if a.name == "gs-causa-borda-sem-ip-real"
    ]
    provision(
        FakeApi(),  # type: ignore[arg-type]
        alerts=edge_alerts,
        destinations={DestinationKey.URGENT: "https://example.invalid/u"},
        prefix=PREFIX,
    )

    assert events[0] == ("ingest_logs", (EDGE_STREAM, [dict(LOG_SEED_RECORD)]))
    assert events[1] == ("search", "logs")
    assert LOG_SEED_RECORD["status"] == 200
    assert LOG_SEED_RECORD["count"] == 0
