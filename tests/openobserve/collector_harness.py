"""Caminho OTLP real, destino controlável e observação do Collector sob limites reais.

O sink captura protobuf sem imprimir payload/credenciais. Opcionalmente encaminha o mesmo
corpo ao OpenObserve: captura não substitui a consulta ao backend como prova de entrega.
"""

import copy
import gzip
import http.client
import io
import json
import re
import socket
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal, cast
from urllib.parse import urlsplit

import yaml
from google.protobuf.message import DecodeError  # type: ignore[import-untyped]
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
    ExportTraceServiceResponse,
)
from opentelemetry.proto.common.v1.common_pb2 import AnyValue, KeyValue
from opentelemetry.proto.trace.v1.trace_pb2 import Span, Status
from opentelemetry.util.types import AttributeValue
from testcontainers.core.container import DockerContainer
from testcontainers.core.network import Network

from openobserve.catalog import slo_named
from openobserve.client import OpenObserve
from tests.openobserve.conftest import (
    BUSYBOX_IMAGE,
    COLLECTOR_CONFIG,
    CREDENTIALS,
    O2_PORT,
    OTLP_TOKEN,
    _filled_volume,
    _openobserve,
    collector_runtime_limits,
    collector_secret_mounts,
    compose_image,
    compose_privileges,
    now_us,
    unique_stream,
    wait_until,
    write_secret_files,
)

type SpanKey = tuple[str, str]
type DestinationMode = Literal["ok", "unavailable", "ack_lost", "blocked"]
STATUS_CODES = {
    "UNSET": Status.STATUS_CODE_UNSET,
    "OK": Status.STATUS_CODE_OK,
    "ERROR": Status.STATUS_CODE_ERROR,
}
MAX_BODY = 8 * 1024 * 1024
# O batch pode combinar vários ingressos válidos de até 8 MiB. Este é o limite do
# destino de teste, não uma mudança no receptor de produção.
MAX_SINK_BODY = 64 * 1024 * 1024
_METRIC = re.compile(r"^([a-zA-Z_:][a-zA-Z0-9_:]*)(?:\{([^\n]*)\})?\s+([^\s]+)")
_LABEL = re.compile(r'([a-zA-Z_][a-zA-Z0-9_]*)=("(?:[^"\\]|\\.)*")')


@dataclass(frozen=True)
class CapturedSpan:
    key: SpanKey
    parent_span_id: str | None
    name: str
    start_ns: int
    end_ns: int
    status: Literal["UNSET", "OK", "ERROR"]
    scope: str
    attributes: Mapping[str, AttributeValue]
    resource: Mapping[str, AttributeValue]
    links: tuple[SpanKey, ...] = ()
    trace_state: str = ""

    def __post_init__(self) -> None:
        for name in ("attributes", "resource"):
            values: Mapping[str, AttributeValue] = getattr(self, name)
            object.__setattr__(
                self,
                name,
                MappingProxyType({key: _freeze_value(value) for key, value in values.items()}),
            )


def _freeze_value(value: AttributeValue) -> AttributeValue:
    if isinstance(value, (str, bool, int, float)):
        return value
    if isinstance(value, Sequence):
        return cast(AttributeValue, tuple(_freeze_value(item) for item in value))
    raise ValueError("atributo sintético precisa ser escalar ou sequência")


def _value(value: AttributeValue) -> AnyValue:
    if isinstance(value, bool):
        return AnyValue(bool_value=value)
    if isinstance(value, int):
        return AnyValue(int_value=value)
    if isinstance(value, float):
        return AnyValue(double_value=value)
    if isinstance(value, str):
        return AnyValue(string_value=value)
    if value is None or isinstance(value, Mapping):
        raise ValueError("atributo sintético precisa ser escalar ou sequência")
    result = AnyValue()
    for item in value:
        result.array_value.values.append(_value(item))
    return result


def _attributes(values: Mapping[str, AttributeValue]) -> list[KeyValue]:
    return [KeyValue(key=key, value=_value(value)) for key, value in values.items()]


def _decode_value(value: AnyValue) -> AttributeValue:
    kind = value.WhichOneof("value")
    if kind == "array_value":
        return cast(AttributeValue, tuple(_decode_value(item) for item in value.array_value.values))
    if kind in {"string_value", "bool_value", "int_value", "double_value"}:
        return cast(AttributeValue, getattr(value, kind))
    raise ValueError("tipo OTLP fora do contrato de atributos sintéticos")


def encode_spans(spans: Sequence[CapturedSpan]) -> bytes:
    request = ExportTraceServiceRequest()
    for span in spans:
        resource = request.resource_spans.add()
        resource.resource.attributes.extend(_attributes(span.resource))
        scope = resource.scope_spans.add()
        scope.scope.name = span.scope
        item = scope.spans.add(
            trace_id=bytes.fromhex(span.key[0]),
            span_id=bytes.fromhex(span.key[1]),
            parent_span_id=bytes.fromhex(span.parent_span_id) if span.parent_span_id else b"",
            name=span.name,
            start_time_unix_nano=span.start_ns,
            end_time_unix_nano=span.end_ns,
            kind=Span.SPAN_KIND_SERVER,
            trace_state=span.trace_state,
        )
        item.status.code = STATUS_CODES[span.status]
        item.attributes.extend(_attributes(span.attributes))
        for trace_id, span_id in span.links:
            item.links.add(trace_id=bytes.fromhex(trace_id), span_id=bytes.fromhex(span_id))
    return cast(bytes, request.SerializeToString())


def decode_spans(body: bytes) -> list[CapturedSpan]:
    request = ExportTraceServiceRequest.FromString(body)
    spans = []
    statuses = {value: key for key, value in STATUS_CODES.items()}
    for resource in request.resource_spans:
        for scope in resource.scope_spans:
            for item in scope.spans:
                spans.append(
                    CapturedSpan(
                        key=(item.trace_id.hex(), item.span_id.hex()),
                        parent_span_id=item.parent_span_id.hex() or None,
                        name=item.name,
                        start_ns=item.start_time_unix_nano,
                        end_ns=item.end_time_unix_nano,
                        status=cast(Literal["UNSET", "OK", "ERROR"], statuses[item.status.code]),
                        scope=scope.scope.name,
                        attributes={a.key: _decode_value(a.value) for a in item.attributes},
                        resource={
                            a.key: _decode_value(a.value) for a in resource.resource.attributes
                        },
                        links=tuple(
                            (link.trace_id.hex(), link.span_id.hex()) for link in item.links
                        ),
                        trace_state=item.trace_state,
                    )
                )
    return spans


def parse_metrics(body: str) -> dict[str, float]:
    """Soma séries do mesmo instrumento; ausência permanece ausência, nunca zero inventado."""
    values: dict[str, float] = {}
    for sample in parse_metric_samples(body):
        values[sample.name] = values.get(sample.name, 0.0) + sample.value
    return values


@dataclass(frozen=True)
class MetricSample:
    name: str
    labels: tuple[tuple[str, str], ...]
    value: float


def parse_metric_samples(body: str) -> tuple[MetricSample, ...]:
    samples = []
    for line in body.splitlines():
        match = _METRIC.match(line)
        if match:
            name, labels, value = match.groups()
            samples.append(
                MetricSample(
                    name,
                    tuple((key, json.loads(text)) for key, text in _LABEL.findall(labels or "")),
                    float(value),
                )
            )
    return tuple(samples)


@dataclass(frozen=True)
class CollectorSnapshot:
    monotonic_s: float
    memory_current_bytes: int | None
    memory_limit_bytes: int | None
    rss_bytes: float | None
    heap_alloc_bytes: float | None
    cpu_usage_ns: int | None
    throttled_periods: int | None
    throttled_ns: int | None
    oom_killed: bool
    restart_count: int
    metrics: Mapping[str, float]
    samples: tuple[MetricSample, ...] = ()

    def metric(self, name: str, *, data_type: str | None = None) -> float | None:
        # Prometheus pode acrescentar _total aos instrumentos monotônicos.
        if data_type is not None:
            matches = [
                sample.value
                for sample in self.samples
                if sample.name in {name, f"{name}_total"}
                and dict(sample.labels).get("data_type") == data_type
            ]
            return sum(matches) if matches else None
        return self.metrics.get(name, self.metrics.get(f"{name}_total"))


@dataclass(frozen=True)
class ExportAttempt:
    keys: tuple[SpanKey, ...]
    mode: DestinationMode
    monotonic_s: float
    completed_monotonic_s: float | None = None
    status_code: int | None = None


class OtlpSink:
    """Servidor de teste; 503 não captura, ACK perdido captura antes de cortar a conexão."""

    def __init__(self, upstream: str | None = None, stream: str = "default") -> None:
        self.upstream = upstream
        self.stream = stream
        self._lock = threading.Lock()
        self._released = threading.Event()
        self._released.set()
        self._mode: DestinationMode = "ok"
        self._received: list[CapturedSpan] = []
        self._attempts: list[ExportAttempt] = []
        sink = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, _format: str, *_args: object) -> None:
                pass

            def do_POST(self) -> None:
                if self.headers.get("Authorization") != CREDENTIALS.basic_auth():
                    self.send_error(401)
                    return
                length = int(self.headers.get("Content-Length", "0"))
                if length > MAX_SINK_BODY:
                    self.send_error(413)
                    return
                body = self.rfile.read(length)
                if self.headers.get("Content-Encoding") == "gzip":
                    with gzip.GzipFile(fileobj=io.BytesIO(body)) as compressed:
                        body = compressed.read(MAX_SINK_BODY + 1)
                    if len(body) > MAX_SINK_BODY:
                        self.send_error(413)
                        return
                is_traces = self.path.endswith("/v1/traces")
                try:
                    spans = decode_spans(body) if is_traces else []
                except DecodeError, ValueError:
                    self.send_error(400)
                    return
                mode = sink.mode
                attempt_index = None
                if is_traces:
                    with sink._lock:
                        attempt_index = len(sink._attempts)
                        sink._attempts.append(
                            ExportAttempt(
                                tuple(span.key for span in spans),
                                mode,
                                time.monotonic(),
                            )
                        )
                if mode == "blocked":
                    sink._released.wait(30)
                    mode = sink.mode
                if mode in {"unavailable", "blocked"}:
                    self.send_response(503)
                    self.end_headers()
                    sink.complete_attempt(attempt_index, 503)
                    return
                status, response = sink.forward(self.path, body)
                if status == 200 and is_traces:
                    with sink._lock:
                        sink._received.extend(spans)
                if mode == "ack_lost":
                    self.close_connection = True
                    self.connection.shutdown(socket.SHUT_RDWR)
                    sink.complete_attempt(attempt_index, None)
                    return
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/x-protobuf")
                    self.send_header("Content-Length", str(len(response)))
                    self.end_headers()
                    self.wfile.write(response)
                except BrokenPipeError, ConnectionResetError:
                    pass  # cliente expirou enquanto o destino estava bloqueado
                finally:
                    sink.complete_attempt(attempt_index, status)

        self.server = ThreadingHTTPServer(("0.0.0.0", 0), Handler)  # noqa: S104 (rede de teste)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def mode(self) -> DestinationMode:
        with self._lock:
            return self._mode

    @property
    def port(self) -> int:
        return int(self.server.server_address[1])

    def set_mode(self, mode: DestinationMode) -> None:
        with self._lock:
            self._mode = mode
        if mode == "blocked":
            self._released.clear()
        else:
            self._released.set()

    def received(self) -> list[CapturedSpan]:
        with self._lock:
            return list(self._received)

    def attempts(self) -> list[ExportAttempt]:
        with self._lock:
            return list(self._attempts)

    def complete_attempt(self, index: int | None, status: int | None) -> None:
        if index is not None:
            with self._lock:
                self._attempts[index] = replace(
                    self._attempts[index],
                    completed_monotonic_s=time.monotonic(),
                    status_code=status,
                )

    def forward(self, path: str, body: bytes) -> tuple[int, bytes]:
        if self.upstream is None:
            return 200, b""
        target = urlsplit(self.upstream)
        if target.scheme != "http" or target.hostname is None:
            raise ValueError("upstream de teste precisa de host HTTP explícito")
        connection = http.client.HTTPConnection(target.hostname, target.port, timeout=10)
        try:
            connection.request(
                "POST",
                f"{target.path}{path}",
                body,
                {
                    "Authorization": CREDENTIALS.basic_auth(),
                    "stream-name": self.stream,
                    "Content-Type": "application/x-protobuf",
                },
            )
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def __enter__(self) -> OtlpSink:
        self.thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.set_mode("ok")
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def build_test_config(base: Mapping[str, Any], *, endpoint: str, stream: str) -> dict[str, Any]:
    """Copia a configuração efetiva; só destino/stream e leitor interno são próprios do teste."""
    config = copy.deepcopy(dict(base))
    exporter = config["exporters"]["otlphttp/openobserve"]
    exporter["endpoint"] = endpoint
    exporter["headers"]["stream-name"] = stream
    config["service"]["telemetry"] = {
        "metrics": {
            "level": "detailed",
            "readers": [
                {"pull": {"exporter": {"prometheus": {"host": "0.0.0.0", "port": 8888}}}},  # noqa: S104 (sem porta publicada)
            ],
        }
    }
    return config


@dataclass
class CollectorHarness:
    address: tuple[str, int]
    sink: OtlpSink
    container: DockerContainer
    probe: DockerContainer
    config: Mapping[str, Any]
    api: OpenObserve | None = None
    stream: str = "default"
    _sent: list[CapturedSpan] = field(default_factory=list, repr=False)
    _sent_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def post(
        self,
        spans: Sequence[CapturedSpan],
        *,
        authenticated: bool = True,
        on_wire: Callable[[float], None] | None = None,
    ) -> int:
        """Notifica escrita do request/body concluída, antes de aguardar ACK.

        O callback opcional não mede primeiro byte, ingestão ou persistência.
        Sem callback, auth, serialização e aceitação OTLP mantêm o contrato.
        """
        body = encode_spans(spans)
        if len(body) > MAX_BODY:
            raise ValueError("lote sintético excede o teto OTLP de 8 MiB")
        connection = http.client.HTTPConnection(*self.address, timeout=10)
        headers = {"Content-Type": "application/x-protobuf"}
        if authenticated:
            headers["Authorization"] = f"Bearer {OTLP_TOKEN}"
        try:
            connection.request("POST", "/v1/traces", body, headers)
            if on_wire is not None:
                on_wire(time.monotonic())
            response = connection.getresponse()
            payload = response.read()
            if response.status == 200 and payload:
                ack = ExportTraceServiceResponse.FromString(payload)
                if ack.partial_success.rejected_spans:
                    raise RuntimeError("OTLP aceitou apenas parte do lote")
            if response.status == 200:
                with self._sent_lock:
                    self._sent.extend(spans)
            return response.status
        finally:
            connection.close()

    def received(self) -> list[CapturedSpan]:
        return self.sink.received()

    def backend_ids(self) -> set[SpanKey]:
        if self.api is None:
            raise RuntimeError("este harness não tem backend OpenObserve")
        # Agrupamento por trace e páginas por prefixo evitam o teto de 1000 hits do cliente.
        result: set[SpanKey] = set()
        with self._sent_lock:
            traces = {span.key[0] for span in self._sent}
        for trace_id in traces:
            rows = self.api.search(
                f"SELECT trace_id, span_id FROM \"{self.stream}\" WHERE trace_id = '{trace_id}'",
                "traces",
                now_us() - 6 * 3600 * 1_000_000,
                now_us() + 60 * 1_000_000,
            )
            result.update((str(row["trace_id"]), str(row["span_id"])) for row in rows)
        return result

    def wait_for_ids(self, expected: set[SpanKey], *, timeout_s: float = 60) -> list[CapturedSpan]:
        def delivered() -> list[CapturedSpan] | None:
            spans = self.received()
            if not expected.issubset({span.key for span in spans}):
                return None
            if self.api is not None and not expected.issubset(self.backend_ids()):
                return None
            return spans

        return wait_until(delivered, "IDs enviados pelo Collector", timeout_s)

    def wait_for_sent(self, count: int, *, timeout_s: float = 30) -> CollectorSnapshot:
        """A captura no sink precede o ACK; espere uma amostra real do contador após ele."""

        def sampled() -> CollectorSnapshot | None:
            snapshot = self.snapshot()
            sent = snapshot.metric("otelcol_exporter_sent_spans")
            return snapshot if sent is not None and sent == count else None

        return wait_until(sampled, f"contador de spans exportados = {count}", timeout_s)

    def set_destination_mode(self, mode: DestinationMode) -> None:
        self.sink.set_mode(mode)

    def wait_for_attempts(self, count: int, *, timeout_s: float = 60) -> None:
        wait_until(
            lambda: (
                True
                if sum(a.completed_monotonic_s is not None for a in self.sink.attempts()) >= count
                else None
            ),
            "tentativas de exportação",
            timeout_s,
        )

    def query_sli(self, name: str) -> tuple[int, int]:
        if self.api is None:
            raise RuntimeError("SLI exige o OpenObserve real")
        rows = self.api.search(
            slo_named(name).sli_sql(self.stream),
            "traces",
            now_us() - 2 * 3600 * 1_000_000,
            now_us() + 60 * 1_000_000,
        )
        return int(rows[0]["eligible"]), int(rows[0]["good"])

    def snapshot(self) -> CollectorSnapshot:
        container = self.container.get_wrapped_container()
        container.reload()
        stats = container.stats(stream=False)
        result = self.probe.get_wrapped_container().exec_run(
            ["wget", "-qO-", "-T", "3", "http://collector:8888/metrics"],
        )
        text = result.output.decode() if result.exit_code == 0 else ""
        metrics = parse_metrics(text)
        memory = stats.get("memory_stats", {})
        cpu = stats.get("cpu_stats", {})
        throttle = cpu.get("throttling_data", {})
        return CollectorSnapshot(
            monotonic_s=time.monotonic(),
            memory_current_bytes=memory.get("usage"),
            memory_limit_bytes=memory.get("limit"),
            rss_bytes=metrics.get("otelcol_process_memory_rss"),
            heap_alloc_bytes=metrics.get("otelcol_process_runtime_heap_alloc_bytes"),
            cpu_usage_ns=cpu.get("cpu_usage", {}).get("total_usage"),
            throttled_periods=throttle.get("throttled_periods"),
            throttled_ns=throttle.get("throttled_time"),
            oom_killed=bool(container.attrs["State"]["OOMKilled"]),
            restart_count=int(container.attrs["RestartCount"]),
            metrics=metrics,
            samples=parse_metric_samples(text),
        )


@contextmanager
def collector_runtime(
    directory: Path, *, with_openobserve: bool = False
) -> Iterator[CollectorHarness]:
    directory.mkdir(parents=True, exist_ok=True)
    directory.chmod(0o755)
    secrets_dir = directory / "synthetic-secrets"
    secrets_dir.mkdir(mode=0o755)
    secret_files = write_secret_files(secrets_dir)
    stream = unique_stream("collector")
    with ExitStack() as stack:
        network = stack.enter_context(Network())
        api = None
        upstream = None
        if with_openobserve:
            o2 = stack.enter_context(_openobserve(network, secret_files["openobserve_env"]))
            base_url = f"http://{o2.get_container_host_ip()}:{o2.get_exposed_port(O2_PORT)}"
            api = OpenObserve(base_url, CREDENTIALS)
            wait_until(lambda: True if api.healthy() else None, "OpenObserve real", 90)
            upstream = f"{base_url}/api/default"
        sink = stack.enter_context(OtlpSink(upstream, stream))
        base = yaml.safe_load(COLLECTOR_CONFIG.read_text(encoding="utf-8"))
        config = build_test_config(
            base, endpoint=f"http://host.docker.internal:{sink.port}", stream=stream
        )
        config_path = directory / "collector.yaml"
        config_path.write_text(yaml.safe_dump(config), encoding="utf-8")
        config_path.chmod(0o644)
        volumes = stack.enter_context(_filled_volume())
        container = collector_secret_mounts(
            DockerContainer(compose_image("otel-collector"))
            .with_command(["--config=/etc/otelcol/config.yaml"])
            .with_volume_mapping(str(config_path), "/etc/otelcol/config.yaml", "ro")
            .with_network(network)
            .with_network_aliases("collector")
            .with_env("GS_HOSTMETRICS_INTERVAL", "5s")
            .with_kwargs(
                extra_hosts={"host.docker.internal": "host-gateway"},
                read_only=True,
                **compose_privileges("otel-collector"),
                **collector_runtime_limits(),
            ),
            secret_files,
        ).with_exposed_ports(4318)
        for mount, volume in volumes.items():
            container.with_volume_mapping(volume, mount, "ro")
        stack.enter_context(container)
        probe = stack.enter_context(
            DockerContainer(BUSYBOX_IMAGE)
            .with_network(network)
            .with_command(["sleep", "3600"])
            .with_kwargs(
                mem_limit="32m",
                nano_cpus=50_000_000,
                pids_limit=16,
                cap_drop=["ALL"],
                security_opt=["no-new-privileges:true"],
            ),
        )
        harness = CollectorHarness(
            (container.get_container_host_ip(), int(container.get_exposed_port(4318))),
            sink,
            container,
            probe,
            config,
            api,
            stream,
        )

        def accepting() -> bool | None:
            try:
                return True if harness.post([], authenticated=False) == 401 else None
            except OSError:
                return None

        wait_until(accepting, "Collector real autenticado", 90)
        wrapped = container.get_wrapped_container()
        wrapped.reload()
        (directory / "runtime-resources.json").write_text(
            json.dumps(
                {
                    "collector_id": wrapped.id,
                    "probe_id": probe.get_wrapped_container().id,
                    "network_ids": [
                        v["NetworkID"]
                        for v in wrapped.attrs["NetworkSettings"]["Networks"].values()
                    ],
                    "exclusive_volumes": list(volumes.values()),
                    "limits": collector_runtime_limits(),
                    "stream": stream,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        yield harness
