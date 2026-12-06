"""Alertas agendados de verdade: a queima e a causa disparam sob erro, o normal fica quieto.

Um cenário só, porque o agendador do OpenObserve avalia no máximo a cada minuto: três streams
ficam prontos ao mesmo tempo e os alertas de cada um notificam caminhos próprios do receptor.

- "queima": 200 POST /runs nos últimos minutos, 20 deles com 500. São 10% de ruins, 20x o
  orçamento de 0,5%: aviso e urgente da aceitação disparam. O alerta de disco também está
  aqui e vê o tmpfs da telemetria 88% cheio. Há traces, mas nenhuma volta da manutenção.
- "normal": 200 POST /runs com 1 só ruim (0,5%, exatamente o ritmo permitido, abaixo do aviso
  de 2x), downloads bons, recusas de política e uma volta da manutenção. Só o heartbeat notifica.
- "silêncio": só a semente do provisionamento. Os dois alertas de ausência disparam.

O teste espera dois heartbeats do "normal" depois das notificações da "queima": cada alerta foi
avaliado pelo menos uma vez com os dados já gravados.
"""

import json
import time
from dataclasses import dataclass, replace

import pytest

from openobserve.catalog import SPAN_CAUSES, Alert, DestinationKey, alerts
from openobserve.provision import provision
from tests.openobserve.conftest import (
    US_PER_S,
    Notification,
    Telemetry,
    WebhookReceiver,
    notification_text,
    now_us,
    unique_stream,
    wait_until,
)
from tests.openobserve.scheduler_round import (
    EVALUATION_MINUTES,
    heartbeat_report,
    two_rounds_timeout_s,
)

pytestmark = pytest.mark.openobserve

FIRING_TIMEOUT_S = 240.0
RECENT_S = 3 * 60
BURNING = "queima-"
NORMAL = "normal-"
SILENT = "silencio-"
CLOUDFLARE = "cf-"
LIMITING = "limite-"
ABSENCE_CAUSES = ("causa-sem-traces", "causa-manutencao-sem-ciclo")
EDGE_CAUSES = ("causa-borda-sem-ip-real", "causa-borda-limitando")


def fast(catalog: list[Alert]) -> list[Alert]:
    """Avaliação a cada minuto e sem silêncio; consultas e períodos iguais aos de produção."""
    return [
        replace(alert, frequency_minutes=EVALUATION_MINUTES, silence_minutes=0) for alert in catalog
    ]


@dataclass(frozen=True)
class Scenario:
    receiver: WebhookReceiver
    started: float

    def at(self, prefix: str, key: DestinationKey) -> list[Notification]:
        return self.receiver.at(f"{prefix}{key.value}", self.started)

    def texts(self, prefix: str, key: DestinationKey) -> str:
        return "\n".join(notification_text(n) for n in self.at(prefix, key))


@pytest.fixture(scope="module")
def scenario(telemetry: Telemetry, receiver: WebhookReceiver) -> Scenario:
    burning, normal, silent = (unique_stream(s) for s in ("queima", "normal", "silencio"))
    burning_edge, normal_edge, cloudflare_edge, limiting_edge = (
        unique_stream(s) for s in ("borda_privada", "borda_normal", "borda_cf", "borda_limite")
    )
    _write_burning_traffic(telemetry, burning)
    _write_normal_traffic(telemetry, normal)
    _write_edge_traffic(telemetry, burning_edge, normal_edge, cloudflare_edge, limiting_edge)
    started = time.monotonic()
    catalogs = scenario_catalogs(
        burning,
        normal,
        silent,
        burning_edge=burning_edge,
        normal_edge=normal_edge,
        cloudflare_edge=cloudflare_edge,
        limiting_edge=limiting_edge,
    )
    alert_count = sum(len(catalog) for _, catalog in catalogs)
    for prefix, catalog in catalogs:
        provision(
            telemetry.api,
            alerts=fast(catalog),
            destinations={key: receiver.url(f"{prefix}{key.value}") for key in DestinationKey},
            prefix=prefix,
        )
    result = Scenario(receiver, started)

    def burning_notified() -> bool | None:
        burning_urgent = result.texts(BURNING, DestinationKey.URGENT)
        silent_urgent = result.texts(SILENT, DestinationKey.URGENT)
        cloudflare_urgent = result.texts(CLOUDFLARE, DestinationKey.URGENT)
        limiting_warning = result.texts(LIMITING, DestinationKey.WARNING)
        expected = (
            "queima-slo-aceitacao-urgente" in burning_urgent,
            "queima-causa-disco" in burning_urgent,
            "queima-causa-manutencao-sem-ciclo" in burning_urgent,
            "queima-causa-borda-sem-ip-real" in burning_urgent,
            "cf-causa-borda-sem-ip-real" in cloudflare_urgent,
            "limite-causa-borda-limitando" in limiting_warning,
            "silencio-causa-sem-traces" in silent_urgent,
            "silencio-causa-manutencao-sem-ciclo" in silent_urgent,
        )
        return True if all(expected) else None

    wait_until(
        burning_notified,
        "notificações da queima, do disco, da borda e da ausência",
        FIRING_TIMEOUT_S,
    )
    after = time.monotonic()
    _wait_two_heartbeats(receiver, started, after, alert_count)
    for prefix in (BURNING, NORMAL, SILENT, CLOUDFLARE, LIMITING):
        provision(telemetry.api, alerts=[], destinations={}, prefix=prefix)
    return result


def scenario_catalogs(
    burning: str,
    normal: str,
    silent: str,
    *,
    burning_edge: str = "edge_queima",
    normal_edge: str = "edge_normal",
    cloudflare_edge: str = "edge_cf",
    limiting_edge: str = "edge_limite",
) -> tuple[tuple[str, list[Alert]], ...]:
    """Os alertas que cada cenário provisiona, por prefixo, lendo os streams dados."""
    # O alerta de disco lê as métricas do Collector, que são as mesmas para os dois cenários:
    # fica só no da queima.
    normal_catalog = [
        a
        for a in alerts(stream=normal, prefix=NORMAL, edge_stream=normal_edge)
        if a.name != f"{NORMAL}causa-disco"
    ]
    # O agendador avalia uma quantidade limitada de alertas por vez, e a volta cresce com o número
    # de alertas (scheduler_round.py). O cenário "queima" não tem span da manutenção, e só o
    # "normal" precisa das causas lidas dele; menos alertas encurtam a volta.
    idle_causes = {
        f"{BURNING}{cause.name}" for cause in SPAN_CAUSES if cause.name not in ABSENCE_CAUSES
    }
    burning_catalog = [
        a
        for a in alerts(stream=burning, prefix=BURNING, edge_stream=burning_edge)
        if a.name not in idle_causes
    ]
    silent_names = {f"{SILENT}{name}" for name in ABSENCE_CAUSES}
    silent_catalog = [
        a
        for a in alerts(stream=silent, prefix=SILENT, edge_stream=f"{silent}_edge")
        if a.name in silent_names
    ]
    cloudflare_names = {f"{CLOUDFLARE}{name}" for name in EDGE_CAUSES}
    cloudflare_catalog = [
        a
        for a in alerts(stream=burning, prefix=CLOUDFLARE, edge_stream=cloudflare_edge)
        if a.name in cloudflare_names
    ]
    limiting_names = {f"{LIMITING}{name}" for name in EDGE_CAUSES}
    limiting_catalog = [
        a
        for a in alerts(stream=burning, prefix=LIMITING, edge_stream=limiting_edge)
        if a.name in limiting_names
    ]
    return (
        (BURNING, burning_catalog),
        (NORMAL, normal_catalog),
        (SILENT, silent_catalog),
        (CLOUDFLARE, cloudflare_catalog),
        (LIMITING, limiting_catalog),
    )


def _wait_two_heartbeats(
    receiver: WebhookReceiver, started: float, after: float, alert_count: int
) -> None:
    heartbeat = f"{NORMAL}{DestinationKey.HEARTBEAT.value}"
    timeout_s = two_rounds_timeout_s(alert_count)
    try:
        wait_until(
            lambda: True if len(receiver.at(heartbeat, after)) >= 2 else None,
            "duas avaliações do cenário normal",
            timeout_s,
        )
    except TimeoutError as error:
        # Sem os instantes, o próximo flake não diz se o agendador ficou lento ou parou.
        received = [n.received for n in receiver.at(heartbeat, started)]
        raise TimeoutError(
            f"{error}: {heartbeat_report(received, after, alert_count, timeout_s)}"
        ) from error


def _write_burning_traffic(telemetry: Telemetry, stream: str) -> None:
    traces = telemetry.traces(stream)
    for index in range(200):
        if index % 10 == 0:
            traces.acceptance(500, error_code="INTERNAL_ERROR", age_s=RECENT_S)
        else:
            traces.acceptance(202, age_s=RECENT_S)
    traces.flush()


def _write_normal_traffic(telemetry: Telemetry, stream: str) -> None:
    traces = telemetry.traces(stream)
    traces.acceptance(500, error_code="INTERNAL_ERROR", age_s=RECENT_S)
    for _ in range(199):
        traces.acceptance(202, age_s=RECENT_S)
    for _ in range(30):
        traces.acceptance(429, error_code="RATE_LIMITED", age_s=RECENT_S)
        traces.acceptance(503, error_code="QUEUE_FULL", age_s=RECENT_S)
    for _ in range(150):
        traces.download(200, age_s=RECENT_S)
    for _ in range(60):
        traces.run_finished(age_s=RECENT_S)
    traces.maintenance_cycle(age_s=RECENT_S)
    traces.flush()


def _edge_record(client: str, timestamp_us: int) -> dict[str, object]:
    return {
        "_timestamp": timestamp_us,
        "status": 429,
        "client": client,
        "path": "/api/v1/runs",
        "method": "POST",
        "upstream_status": "",
        "count": 1,
    }


def _log_count(telemetry: Telemetry, stream: str) -> int:
    rows = telemetry.api.search(
        f'SELECT count(*) AS n FROM "{stream}"',
        "logs",
        now_us() - 3600 * US_PER_S,
        now_us() + 60 * US_PER_S,
    )
    return int(rows[0]["n"]) if rows else 0


def _write_logs_and_wait(
    telemetry: Telemetry, stream: str, records: list[dict[str, object]]
) -> None:
    telemetry.api.ingest_logs(stream, records)
    expected = len(records)
    wait_until(
        lambda: True if _log_count(telemetry, stream) >= expected else None,
        f"{expected} logs no stream {stream}",
    )


def _write_edge_traffic(
    telemetry: Telemetry,
    burning_edge: str,
    normal_edge: str,
    cloudflare_edge: str,
    limiting_edge: str,
) -> None:
    base_us = now_us()
    minute_us = 60 * US_PER_S
    _write_logs_and_wait(telemetry, burning_edge, [_edge_record("172.31.0.0", base_us - minute_us)])
    _write_logs_and_wait(
        telemetry, cloudflare_edge, [_edge_record("172.69.39.0", base_us - minute_us)]
    )
    _write_logs_and_wait(
        telemetry,
        limiting_edge,
        [
            _edge_record(f"198.51.100.{client_idx}", base_us - minute_idx * minute_us)
            for minute_idx in (1, 2, 3)
            for client_idx in range(1, 6)
        ],
    )
    _write_logs_and_wait(
        telemetry,
        normal_edge,
        [_edge_record("198.51.100.10", base_us - (1 + idx % 3) * minute_us) for idx in range(200)],
    )


def test_queima_de_aceitacao_dispara_o_urgente_e_o_aviso(scenario: Scenario) -> None:
    assert "queima-slo-aceitacao-urgente" in scenario.texts(BURNING, DestinationKey.URGENT)
    assert "queima-slo-aceitacao-aviso" in scenario.texts(BURNING, DestinationKey.WARNING)


def test_disco_acima_de_85_porcento_dispara_o_alerta_de_causa(scenario: Scenario) -> None:
    assert "queima-causa-disco" in scenario.texts(BURNING, DestinationKey.URGENT)


def test_manutencao_parada_dispara_mesmo_com_traces_chegando(scenario: Scenario) -> None:
    urgent = scenario.texts(BURNING, DestinationKey.URGENT)

    assert "queima-causa-manutencao-sem-ciclo" in urgent
    assert "queima-causa-sem-traces" not in urgent


def test_stream_sem_telemetria_dispara_os_dois_alertas_de_ausencia(scenario: Scenario) -> None:
    urgent = scenario.texts(SILENT, DestinationKey.URGENT)

    assert "silencio-causa-sem-traces" in urgent
    assert "silencio-causa-manutencao-sem-ciclo" in urgent


def test_slos_sem_queima_nao_disparam_no_stream_com_erro(scenario: Scenario) -> None:
    texts = scenario.texts(BURNING, DestinationKey.URGENT) + scenario.texts(
        BURNING, DestinationKey.WARNING
    )

    assert "slo-download" not in texts
    assert "slo-execucao" not in texts
    assert "causa-fila-cheia" not in texts


def test_estado_normal_nao_dispara_nenhum_alerta(scenario: Scenario) -> None:
    assert scenario.at(NORMAL, DestinationKey.URGENT) == []
    assert scenario.at(NORMAL, DestinationKey.WARNING) == []


def test_heartbeat_notifica_a_cada_avaliacao(scenario: Scenario) -> None:
    assert len(scenario.at(NORMAL, DestinationKey.HEARTBEAT)) >= 2


def test_notificacao_e_json_com_texto_para_os_canais_de_chat(scenario: Scenario) -> None:
    body = json.loads(scenario.at(BURNING, DestinationKey.URGENT)[0].body)

    assert set(body) == {"text", "content", "alert"}
    assert body["text"] == body["content"]
    assert body["text"].startswith(f"[GoblinShift] {body['alert']}: ")
    assert "runbook" in body["text"]


def test_borda_com_ip_privado_dispara_sem_ip_real(scenario: Scenario) -> None:
    assert "queima-causa-borda-sem-ip-real" in scenario.texts(BURNING, DestinationKey.URGENT)
    assert "queima-causa-borda-limitando" not in scenario.texts(BURNING, DestinationKey.WARNING)


def test_borda_com_ip_da_cloudflare_dispara_sem_ip_real(scenario: Scenario) -> None:
    assert "cf-causa-borda-sem-ip-real" in scenario.texts(CLOUDFLARE, DestinationKey.URGENT)
    assert scenario.at(CLOUDFLARE, DestinationKey.WARNING) == []


def test_borda_com_cinco_clientes_publicos_em_tres_minutos_dispara_limitando(
    scenario: Scenario,
) -> None:
    assert "limite-causa-borda-limitando" in scenario.texts(LIMITING, DestinationKey.WARNING)
    assert scenario.at(LIMITING, DestinationKey.URGENT) == []


def test_borda_com_um_cliente_publico_em_duzentas_recusas_nao_dispara(scenario: Scenario) -> None:
    assert "normal-causa-borda-sem-ip-real" not in scenario.texts(NORMAL, DestinationKey.URGENT)
    assert "normal-causa-borda-limitando" not in scenario.texts(NORMAL, DestinationKey.WARNING)
