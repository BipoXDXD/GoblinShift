"""Contratos leves do codec, do sink e das métricas; não substituem testes Docker."""

import gzip
import http.client
import time
from dataclasses import replace

import pytest
import yaml

from tests.openobserve.collector_harness import (
    CapturedSpan,
    OtlpSink,
    build_test_config,
    decode_spans,
    encode_spans,
    parse_metrics,
)
from tests.openobserve.conftest import COLLECTOR_CONFIG, CREDENTIALS

pytestmark = pytest.mark.host_python


def synthetic_span(index: int = 1, **attributes: str | bool | int | float) -> CapturedSpan:
    now = time.time_ns() - 60_000_000_000
    return CapturedSpan(
        (f"{index:032x}", f"{index:016x}"),
        None,
        "attempt",
        now,
        now + 6_000_000_000,
        "OK",
        "tests.openobserve",
        {"main": True, **attributes},
        {"service.name": "goblinshift-api", "deployment.environment": "test"},
    )


def test_codec_conserva_identidade_tipos_duracao_links_e_tracestate() -> None:
    span = replace(
        synthetic_span(1, count=3, duration=1.5, enabled=False),
        parent_span_id="0000000000000002",
        links=(("0" * 31 + "3", "0" * 15 + "4"),),
        trace_state="ot=th:c",
        attributes={"main": True, "array": (1, 2)},
    )
    assert decode_spans(encode_spans([span])) == [span]


def test_config_de_teste_preserva_processors_auth_e_teto() -> None:
    original = yaml.safe_load(COLLECTOR_CONFIG.read_text())
    config = build_test_config(original, endpoint="http://sink:1234", stream="exclusive")
    assert config["processors"] == original["processors"]
    assert config["receivers"] == original["receivers"]
    assert config["extensions"] == original["extensions"]
    assert config["service"]["pipelines"] == original["service"]["pipelines"]
    assert original["exporters"]["otlphttp/openobserve"]["headers"]["stream-name"] == "default"


def test_metricas_ausentes_nao_viram_zero_e_series_sao_somadas() -> None:
    values = parse_metrics('# HELP ignored\nmetric{exporter="a"} 2\nmetric{exporter="b"} 3\n')
    assert values == {"metric": 5}
    assert "otelcol_exporter_enqueue_failed_spans" not in values


def test_atributo_otlp_fora_do_contrato_nao_e_inventado() -> None:
    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

    request = ExportTraceServiceRequest()
    item = request.resource_spans.add().scope_spans.add().spans.add()
    item.attributes.add(key="invalid")
    with pytest.raises(ValueError, match="fora do contrato"):
        decode_spans(request.SerializeToString())


def _post_sink(sink: OtlpSink, body: bytes, *, token: bool = True, compressed: bool = False) -> int:
    connection = http.client.HTTPConnection("127.0.0.1", sink.port, timeout=3)
    headers = {"Content-Type": "application/x-protobuf"}
    if token:
        headers["Authorization"] = CREDENTIALS.basic_auth()
    if compressed:
        headers["Content-Encoding"] = "gzip"
        body = gzip.compress(body)
    try:
        connection.request("POST", "/v1/traces", body, headers)
        response = connection.getresponse()
        response.read()
        return response.status
    finally:
        connection.close()


def test_sink_503_nao_captura_e_recuperacao_preserva_protobuf_comprimido() -> None:
    span = synthetic_span()
    with OtlpSink() as sink:
        sink.set_mode("unavailable")
        assert _post_sink(sink, encode_spans([span])) == 503
        assert sink.received() == []
        sink.set_mode("ok")
        assert _post_sink(sink, encode_spans([span]), compressed=True) == 200
        assert sink.received() == [span]
        assert len(sink.attempts()) == 2


def test_sink_ack_perdido_captura_antes_de_cortar_e_pode_duplicar() -> None:
    span = synthetic_span()
    with OtlpSink() as sink:
        sink.set_mode("ack_lost")
        with pytest.raises(http.client.RemoteDisconnected):
            _post_sink(sink, encode_spans([span]))
        sink.set_mode("ok")
        assert _post_sink(sink, encode_spans([span])) == 200
        assert sink.received() == [span, span]


def test_sink_sem_credencial_nao_captura() -> None:
    with OtlpSink() as sink:
        assert _post_sink(sink, encode_spans([synthetic_span()]), token=False) == 401
        assert sink.received() == []
