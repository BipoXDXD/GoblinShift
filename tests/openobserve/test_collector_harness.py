"""Contratos leves do codec, do sink e das métricas; não substituem testes Docker."""

import gzip
import http.client
import threading
import time
from collections.abc import MutableSequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, cast

import pytest
import yaml

from tests.openobserve.collector_harness import (
    MAX_BODY,
    CapturedSpan,
    CollectorHarness,
    CollectorSnapshot,
    OtlpSink,
    build_test_config,
    decode_spans,
    encode_spans,
    parse_metric_samples,
    parse_metrics,
)
from tests.openobserve.conftest import (
    COLLECTOR_CONFIG,
    CREDENTIALS,
    OTLP_TOKEN,
    collector_runtime_limits,
)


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


@pytest.mark.parametrize("observe_wire", [False, True])
def test_post_http_local_preserva_auth_codec_e_wire_antes_do_ack(observe_wire: bool) -> None:
    body_read, wire, release_ack = (threading.Event() for _ in range(3))
    captured: list[tuple[bool, list[CapturedSpan]]] = []
    stamps: list[float] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            payload = self.rfile.read(int(self.headers["Content-Length"]))
            captured.append(
                (self.headers.get("Authorization") == f"Bearer {OTLP_TOKEN}", decode_spans(payload))
            )
            body_read.set()
            if not release_ack.wait(5):
                return
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    serving = threading.Thread(target=server.serve_forever, daemon=True)
    serving.start()
    harness = CollectorHarness(
        ("127.0.0.1", server.server_port),
        sink=cast(Any, None),
        container=cast(Any, None),
        probe=cast(Any, None),
        config={},
    )
    span = synthetic_span()

    def observed(stamp: float) -> None:
        stamps.append(stamp)
        wire.set()

    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            try:
                kwargs: dict[str, Any] = {"on_wire": observed} if observe_wire else {}
                sent = executor.submit(harness.post, [span], **kwargs)
                assert body_read.wait(3)
                if observe_wire:
                    assert wire.wait(3)
                assert not sent.done(), "a escrita do request não é o ACK"
                assert harness._sent_lock.acquire(blocking=False)
                harness._sent_lock.release()  # nenhum lock de _sent retém a espera HTTP
            finally:
                release_ack.set()
            assert sent.result(timeout=3) == 200
        assert captured == [(True, [span])]
        assert len(stamps) == int(observe_wire)
        assert harness._sent == [span]
    finally:
        release_ack.set()
        server.shutdown()
        server.server_close()
        serving.join(timeout=3)


def test_post_falha_antes_de_escrever_nao_notifica_wire(monkeypatch: Any) -> None:
    closed: list[bool] = []
    observed: list[float] = []

    class BrokenConnection:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            pass

        def request(self, *_args: object) -> None:
            raise OSError("synthetic request failure")

        def close(self) -> None:
            closed.append(True)

    monkeypatch.setattr(http.client, "HTTPConnection", BrokenConnection)
    harness = CollectorHarness(
        ("unused", 0),
        sink=cast(Any, None),
        container=cast(Any, None),
        probe=cast(Any, None),
        config={},
    )
    with pytest.raises(OSError, match="synthetic request failure"):
        harness.post([synthetic_span()], on_wire=observed.append)
    assert observed == [] and closed == [True] and harness._sent == []


@pytest.mark.parametrize("observe_wire", [False, True])
@pytest.mark.parametrize("reply", ["ok", "partial", "invalid", "callback_error"])
def test_observacao_wire_preserva_validacao_ack_e_fecha_conexao(
    monkeypatch: Any, observe_wire: bool, reply: str
) -> None:
    from google.protobuf.message import DecodeError  # type: ignore[import-untyped]
    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceResponse

    calls: list[str] = []
    request = ExportTraceServiceResponse()
    if reply == "partial":
        request.partial_success.rejected_spans = 1

    class Connection:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            pass

        def request(self, _method: str, _path: str, body: bytes, headers: dict[str, str]) -> None:
            assert decode_spans(body) == [span]
            assert headers["Authorization"] == f"Bearer {OTLP_TOKEN}"
            calls.append("request_body_written")

        def getresponse(self) -> Any:
            calls.append("ack")
            body = b"\xff" if reply == "invalid" else request.SerializeToString()
            return type("Reply", (), {"status": 200, "read": lambda _self: body})()

        def close(self) -> None:
            calls.append("close")

    def observer(_stamp: float) -> None:
        calls.append("wire")
        if reply == "callback_error":
            raise ValueError("synthetic observer failure")

    monkeypatch.setattr(http.client, "HTTPConnection", Connection)
    harness = CollectorHarness(
        ("unused", 0),
        sink=cast(Any, None),
        container=cast(Any, None),
        probe=cast(Any, None),
        config={},
    )
    span = synthetic_span()
    kwargs: dict[str, Any] = {"on_wire": observer} if observe_wire else {}
    if reply == "partial":
        with pytest.raises(RuntimeError, match="parte do lote"):
            harness.post([span], **kwargs)
    elif reply == "invalid":
        with pytest.raises(DecodeError):
            harness.post([span], **kwargs)
    elif reply == "callback_error" and observe_wire:
        with pytest.raises(ValueError, match="synthetic observer failure"):
            harness.post([span], **kwargs)
    else:
        assert harness.post([span], **kwargs) == 200
    assert calls[0] == "request_body_written" and calls[-1] == "close"
    assert ("wire" in calls) is observe_wire
    if observe_wire:
        assert calls[1] == "wire"
    if reply == "callback_error" and observe_wire:
        assert "ack" not in calls
    accepted = reply in {"ok", "callback_error"} and not (
        reply == "callback_error" and observe_wire
    )
    assert harness._sent == ([span] if accepted else [])


def test_limites_do_harness_sao_derivados_da_infra() -> None:
    assert collector_runtime_limits() == {
        "mem_limit": "256m",
        "nano_cpus": 250_000_000,
        "pids_limit": 64,
    }


def test_codec_conserva_identidade_tipos_duracao_links_e_tracestate() -> None:
    span = replace(
        synthetic_span(1, count=3, duration=1.5, enabled=False),
        parent_span_id="0000000000000002",
        links=(("0" * 31 + "3", "0" * 15 + "4"),),
        trace_state="ot=th:c",
        attributes={"main": True, "array": (1, 2)},
    )
    assert decode_spans(encode_spans([span])) == [span]


def test_listas_em_atributos_e_resource_nao_mudam_o_corpus_nem_os_bytes() -> None:
    values = [1, 2]
    roles = ["api", "worker"]
    span = replace(
        synthetic_span(),
        attributes={"main": True, "array": values, "scalar": 42},
        resource={"service.name": "goblinshift-api", "roles": roles},
    )
    before = encode_spans([span])
    values.append(3)
    roles.append("maintenance")

    assert span.attributes["array"] == (1, 2)
    assert span.resource["roles"] == ("api", "worker")
    assert span.attributes["scalar"] == 42
    with pytest.raises(TypeError):
        cast(MutableSequence[int], span.attributes["array"])[0] = 4
    with pytest.raises(TypeError):
        cast(MutableSequence[str], span.resource["roles"])[0] = "ci"
    assert encode_spans([span]) == before
    assert decode_spans(before) == [span]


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


def test_metricas_preservam_sinal_e_ausencia_por_serie() -> None:
    body = 'queue{data_type="traces",exporter="otlphttp/test"} 5\nqueue{data_type="logs"} 2\n'
    snapshot = CollectorSnapshot(
        monotonic_s=0,
        memory_current_bytes=None,
        memory_limit_bytes=None,
        rss_bytes=None,
        heap_alloc_bytes=None,
        cpu_usage_ns=None,
        throttled_periods=None,
        throttled_ns=None,
        oom_killed=False,
        restart_count=0,
        metrics=parse_metrics(body),
        samples=parse_metric_samples(body),
    )
    assert snapshot.metric("queue") == 7
    assert snapshot.metric("queue", data_type="traces") == 5
    assert snapshot.metric("queue", data_type="metrics") is None


class _DelayedSnapshots(CollectorHarness):
    """Fonte controlada de observações: não cria serviço, socket ou container."""

    def __init__(self, values: list[float | None]) -> None:
        self._values = iter(values)
        self._last = values[-1]
        self.observed: list[float | None] = []

    def snapshot(self) -> CollectorSnapshot:
        value = next(self._values, self._last)
        self.observed.append(value)
        return CollectorSnapshot(
            monotonic_s=float(len(self.observed)),
            memory_current_bytes=None,
            memory_limit_bytes=None,
            rss_bytes=None,
            heap_alloc_bytes=None,
            cpu_usage_ns=None,
            throttled_periods=None,
            throttled_ns=None,
            oom_killed=False,
            restart_count=0,
            metrics={} if value is None else {"otelcol_exporter_sent_spans": value},
        )


def test_espera_sent_exige_amostra_real_e_aguarda_valor_final() -> None:
    harness = _DelayedSnapshots([None, 0, 1, 1, 3])
    before = harness.wait_for_sent(1, timeout_s=3)
    assert before.metric("otelcol_exporter_sent_spans") == 1
    assert harness.observed == [None, 0, 1]
    after = harness.wait_for_sent(3, timeout_s=3)
    assert after.metric("otelcol_exporter_sent_spans") == 3
    assert harness.observed == [None, 0, 1, 1, 3]


def test_espera_sent_ausente_esgota_prazo_sem_inventar_zero() -> None:
    harness = _DelayedSnapshots([None])
    with pytest.raises(TimeoutError, match="spans exportados"):
        harness.wait_for_sent(1, timeout_s=0)
    assert harness.observed == [None]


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
    from tests.openobserve.conftest import wait_until

    span = synthetic_span()
    with OtlpSink() as sink:
        sink.set_mode("unavailable")
        assert _post_sink(sink, encode_spans([span])) == 503
        assert sink.received() == []
        sink.set_mode("ok")
        assert _post_sink(sink, encode_spans([span]), compressed=True) == 200
        assert sink.received() == [span]
        assert len(sink.attempts()) == 2
        wait_until(
            lambda: True if [a.status_code for a in sink.attempts()] == [503, 200] else None,
            "registro final das duas respostas do sink",
            timeout_s=5,
        )
        assert [a.status_code for a in sink.attempts()] == [503, 200]
        assert all(a.completed_monotonic_s is not None for a in sink.attempts())


def test_sink_aceita_batch_de_saida_maior_que_um_ingresso_valido() -> None:
    spans = [
        replace(synthetic_span(i + 1), attributes={"padding": "x" * (2 * 1024 * 1024)})
        for i in range(4)
    ]
    body = encode_spans(spans)
    assert len(body) > MAX_BODY
    with OtlpSink() as sink:
        assert _post_sink(sink, body, compressed=True) == 200
        assert sink.received() == spans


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
