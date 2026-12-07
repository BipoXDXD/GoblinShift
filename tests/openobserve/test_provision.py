"""Provisionamento idempotente pela API do OpenObserve real."""

import uuid
from collections.abc import Iterator
from dataclasses import replace

import pytest

from openobserve.catalog import SLOS, Alert, DestinationKey, alerts
from openobserve.dashboards import dashboards
from openobserve.provision import ProvisionError, provision
from tests.openobserve.conftest import Telemetry, WebhookReceiver, unique_stream

pytestmark = pytest.mark.openobserve


def destinations(receiver: WebhookReceiver, prefix: str) -> dict[DestinationKey, str]:
    return {key: receiver.url(f"{prefix}{key.value}") for key in DestinationKey}


def destination_url(telemetry: Telemetry, name: str) -> str:
    stored = telemetry.api.destination(name)
    assert stored is not None, name
    url: str = stored["url"]
    return url


@pytest.fixture
def prefix(telemetry: Telemetry) -> Iterator[str]:
    """Prefixo só deste teste; no fim, nenhum alerta dele fica agendado."""
    value = f"t{uuid.uuid4().hex[:8]}-"
    yield value
    provision(telemetry.api, alerts=[], destinations={}, prefix=value)


def test_cria_template_destinos_e_todos_os_alertas(
    telemetry: Telemetry, receiver: WebhookReceiver, prefix: str
) -> None:
    stream = unique_stream("prov")
    catalog = alerts(stream=stream, prefix=prefix)

    provision(
        telemetry.api, alerts=catalog, destinations=destinations(receiver, prefix), prefix=prefix
    )

    managed = telemetry.api.alerts_named(prefix)
    assert set(managed) == {alert.name for alert in catalog}
    for alert in catalog:
        stored = telemetry.api.alert(managed[alert.name])
        assert stored["query_condition"]["sql"] == alert.sql
        assert stored["stream_type"] == alert.stream_type
        assert stored["stream_name"] == alert.stream_name
        assert stored["destinations"] == [f"{prefix}{alert.destination.value}"]
        assert stored["trigger_condition"]["period"] == alert.period_minutes
        assert stored["trigger_condition"]["frequency"] == alert.frequency_minutes
        assert stored["enabled"] is True
    for key in DestinationKey:
        assert destination_url(telemetry, f"{prefix}{key.value}") == receiver.url(
            f"{prefix}{key.value}"
        )


def test_segunda_execucao_atualiza_no_lugar_sem_duplicar(
    telemetry: Telemetry, receiver: WebhookReceiver, prefix: str
) -> None:
    stream = unique_stream("prov")
    catalog = alerts(stream=stream, prefix=prefix)
    provision(
        telemetry.api, alerts=catalog, destinations=destinations(receiver, prefix), prefix=prefix
    )
    first_ids = telemetry.api.alerts_named(prefix)
    changed = [replace(alert, silence_minutes=alert.silence_minutes + 1) for alert in catalog]
    new_destinations = {**destinations(receiver, prefix), DestinationKey.WARNING: receiver.url("x")}

    provision(telemetry.api, alerts=changed, destinations=new_destinations, prefix=prefix)

    assert telemetry.api.alerts_named(prefix) == first_ids
    for alert in changed:
        stored = telemetry.api.alert(first_ids[alert.name])
        assert stored["trigger_condition"]["silence"] == alert.silence_minutes
    assert destination_url(telemetry, f"{prefix}aviso") == receiver.url("x")


def test_remove_o_alerta_gerenciado_que_saiu_do_catalogo_e_preserva_os_alheios(
    telemetry: Telemetry, receiver: WebhookReceiver, prefix: str
) -> None:
    stream = unique_stream("prov")
    heartbeat = next(a for a in alerts(stream=stream, prefix=prefix) if "heartbeat" in a.name)
    old = replace(heartbeat, name=f"{prefix}velho")
    other_prefix = f"o{uuid.uuid4().hex[:8]}-"
    foreign = replace(heartbeat, name=f"{other_prefix}heartbeat")
    provision(
        telemetry.api,
        alerts=[heartbeat, old],
        destinations=destinations(receiver, prefix),
        prefix=prefix,
    )
    provision(
        telemetry.api,
        alerts=[foreign],
        destinations=destinations(receiver, other_prefix),
        prefix=other_prefix,
    )

    provision(
        telemetry.api,
        alerts=[heartbeat],
        destinations=destinations(receiver, prefix),
        prefix=prefix,
    )

    try:
        assert set(telemetry.api.alerts_named(prefix)) == {heartbeat.name}
        assert set(telemetry.api.alerts_named(other_prefix)) == {foreign.name}
    finally:
        provision(telemetry.api, alerts=[], destinations={}, prefix=other_prefix)


def test_consulta_invalida_falha_antes_de_mudar_qualquer_coisa(
    telemetry: Telemetry, receiver: WebhookReceiver, prefix: str
) -> None:
    stream = unique_stream("prov")
    catalog = alerts(stream=stream, prefix=prefix)
    broken = replace(
        catalog[0],
        name=f"{prefix}quebrado",
        sql=f'SELECT count(*) AS n FROM "{stream}" WHERE coluna_que_nao_existe = 1',
    )

    with pytest.raises(ProvisionError, match=f"{prefix}quebrado"):
        provision(
            telemetry.api,
            alerts=[*catalog, broken],
            destinations=destinations(receiver, prefix),
            prefix=prefix,
        )

    assert telemetry.api.alerts_named(prefix) == {}
    assert telemetry.api.destination(f"{prefix}urgente") is None


def test_destino_que_falta_para_um_alerta_e_recusado(
    telemetry: Telemetry, receiver: WebhookReceiver, prefix: str
) -> None:
    catalog: list[Alert] = alerts(stream=unique_stream("prov"), prefix=prefix)
    partial = {DestinationKey.URGENT: receiver.url(f"{prefix}urgente")}

    with pytest.raises(ProvisionError, match="aviso"):
        provision(telemetry.api, alerts=catalog, destinations=partial, prefix=prefix)


def test_semente_declara_as_colunas_dos_slos_sem_virar_evento(
    telemetry: Telemetry, receiver: WebhookReceiver, prefix: str
) -> None:
    # Num stream novo, as colunas do evento de término da Run ainda não existem, e uma consulta
    # que as cita falharia em toda avaliação. A semente as declara com main = false.
    stream = unique_stream("semente")

    provision(
        telemetry.api,
        alerts=alerts(stream=stream, prefix=prefix),
        destinations=destinations(receiver, prefix),
        prefix=prefix,
    )

    fields = telemetry.api.stream_fields(stream, "traces")
    for slo in SLOS:
        assert set(slo.columns) <= fields, slo.name
    assert telemetry.count(stream) == 0


def test_provision_cria_dashboards_e_segunda_execucao_e_noop(
    telemetry: Telemetry, prefix: str
) -> None:
    stream = unique_stream("dash")
    items = dashboards(stream=stream, prefix=prefix)
    first_logs: list[str] = []
    second_logs: list[str] = []

    provision(
        telemetry.api,
        alerts=[],
        destinations={},
        dashboards=items,
        prefix=prefix,
        log=first_logs.append,
    )
    first_ids = telemetry.api.dashboards_named(prefix)
    assert set(first_ids) == {dash.title for dash in items}
    first_hashes = {title: telemetry.api.dashboard(did)["hash"] for title, did in first_ids.items()}

    provision(
        telemetry.api,
        alerts=[],
        destinations={},
        dashboards=items,
        prefix=prefix,
        log=second_logs.append,
    )
    second_ids = telemetry.api.dashboards_named(prefix)
    second_hashes = {
        title: telemetry.api.dashboard(did)["hash"] for title, did in second_ids.items()
    }

    assert second_ids == first_ids
    assert second_hashes == first_hashes
    assert all(f"dashboard criado: {d.title}" in first_logs for d in items)
    assert all(f"dashboard sem alterações: {d.title}" in second_logs for d in items)
    assert not any("criado" in line or "atualizado" in line for line in second_logs)


def test_provision_atualiza_dashboard_no_lugar_quando_muda(
    telemetry: Telemetry, prefix: str
) -> None:
    stream = unique_stream("dash_upd")
    items = dashboards(stream=stream, prefix=prefix)
    provision(telemetry.api, alerts=[], destinations={}, dashboards=items, prefix=prefix)
    first_ids = telemetry.api.dashboards_named(prefix)

    changed = [replace(items[0], description="Descrição atualizada no teste"), *items[1:]]
    logs: list[str] = []
    provision(
        telemetry.api,
        alerts=[],
        destinations={},
        dashboards=changed,
        prefix=prefix,
        log=logs.append,
    )

    assert telemetry.api.dashboards_named(prefix) == first_ids
    stored = telemetry.api.dashboard(first_ids[items[0].title])
    assert stored["v8"]["description"] == "Descrição atualizada no teste"
    assert f"dashboard atualizado: {items[0].title}" in logs
    assert f"dashboard sem alterações: {items[1].title}" in logs


def test_provision_remove_dashboard_orfao_com_prefixo_e_preserva_alheios(
    telemetry: Telemetry, prefix: str
) -> None:
    stream = unique_stream("dash_rm")
    items = dashboards(stream=stream, prefix=prefix)
    other_prefix = f"o{uuid.uuid4().hex[:8]}-"
    foreign_prefixed = dashboards(stream=stream, prefix=other_prefix)[0]
    unprefixed_title = f"alheio-{uuid.uuid4().hex[:8]}"
    unprefixed = telemetry.api.create_dashboard(
        {
            "version": 8,
            "title": unprefixed_title,
            "description": "Dashboard sem prefixo",
            "tabs": [],
            "variables": {"list": [], "showDynamicFilters": False},
            "defaultDatetimeDuration": {"type": "relative", "relativeTimePeriod": "1h"},
        }
    )
    unprefixed_id = str(unprefixed["v8"]["dashboardId"])

    try:
        provision(telemetry.api, alerts=[], destinations={}, dashboards=items, prefix=prefix)
        provision(
            telemetry.api,
            alerts=[],
            destinations={},
            dashboards=[foreign_prefixed],
            prefix=other_prefix,
        )

        provision(telemetry.api, alerts=[], destinations={}, dashboards=[items[0]], prefix=prefix)

        assert set(telemetry.api.dashboards_named(prefix)) == {items[0].title}
        assert set(telemetry.api.dashboards_named(other_prefix)) == {foreign_prefixed.title}
        assert telemetry.api.dashboard(unprefixed_id)["v8"]["title"] == unprefixed_title
    finally:
        provision(telemetry.api, alerts=[], destinations={}, dashboards=[], prefix=other_prefix)
        telemetry.api.delete_dashboard(unprefixed_id)
