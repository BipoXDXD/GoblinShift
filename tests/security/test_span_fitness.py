"""Nenhum span recebe exceção crua nem chaves fora da allowlist (Observability Engineering, PR 1).

Espelha `tests/security/test_log_fitness.py` para o canal de traces/wide events:
1. Onde uma exceção está em escopo em `src/goblinshift`, ela não pode fluir sem redutor para
   chamadas ou dicts de atributos de spans (`set_attribute`, `set_attributes`, `start_span`,
   `start_as_current_span`, `attempt_event.record`, `record_error`, `record_auth_refusal`).
2. Toda chave literal de atributo emitida pelos spans da aplicação está em `WIDE_EVENT_FIELDS`
   (ou começa com um prefixo controlado em `WIDE_EVENT_DYNAMIC_PREFIXES`), impedindo crescimento
   acidental de cardinalidade e campos proibidos (`FORBIDDEN_SPAN_FIELDS`).
3. Todos os produtores puros de wide events (`main = true`) emitem `event.kind` de enum fechado e
   respeitam o contrato de campos permitidos.
"""

import ast
import logging
import re
import uuid
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from goblinshift.entrypoints.api.saturation import (
    UVICORN_CONCURRENCY_MESSAGE,
    ConcurrencyLimitCounter,
    report_window,
)
from goblinshift.entrypoints.api.telemetry_client import (
    ClientTelemetryBatch,
    emit_client_observations,
)
from goblinshift.entrypoints.api.wide_event import RequestEvent, WideEventMiddleware
from goblinshift.entrypoints.maintenance import run_cycles
from goblinshift.platform.telemetry import (
    _MESSAGE_SAFE_ERRORS,
    FORBIDDEN_SPAN_FIELDS,
    WIDE_EVENT_DYNAMIC_PREFIXES,
    WIDE_EVENT_FIELDS,
    MaintenanceOutcome,
    RequestOutcome,
    ServiceRole,
    UserHasher,
    WideEventKind,
)
from goblinshift.runs.finished import FinishedRun
from goblinshift.runs.lifecycle import Status
from goblinshift.webhooks.dispatcher import WebhookDispatcher, _OutcomeKind

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "src" / "goblinshift"
SAFE_ERRORS = frozenset(error.__name__ for error in _MESSAGE_SAFE_ERRORS)

_ENUM_VALUE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_FIELD_KEY = re.compile(r"^[a-z][a-z0-9_.]{0,63}$")

SPAN_CALLS = frozenset(
    {
        "set_attribute",
        "set_attributes",
        "start_span",
        "start_as_current_span",
        "record",
        "record_error",
        "record_auth_refusal",
    }
)
# `_redact_request_attributes` apenas sobrescreve atributos de convenção ASGI já presentes no span
# da instrumentação FastAPI.
_ASGI_REDACTION_HELPER = "_redact_request_attributes"

REDUCERS = frozenset(
    {
        "type",
        "exception_fields",
        "database_sqlstate",
        "is_database_error",
        "_database_error_fields",
        "_error_fields",
        "_failure_kind",
        "_type_and_sqlstate",
        "_describe_failure",
        "describe_config_error",
        "sqlstate_of",
    }
)
SAFE_ATTRIBUTES = frozenset({"errno", "position", "alert", "sqlstate"})
EXCEPTION_BASE = "BaseException"
EXCEPTION_SUFFIXES = ("Error", "Exception")


def raw_span_exception_uses(source: str, safe_errors: frozenset[str] = SAFE_ERRORS) -> list[int]:
    """Linhas em que uma exceção em escopo chega a atributos de span sem redutor."""
    lines: set[int] = set()
    for name, scope in _exception_scopes(ast.parse(source), safe_errors):
        for sink in _span_sinks(scope):
            lines.update(_raw_uses(sink, name))
    return sorted(lines)


def _exception_scopes(
    tree: ast.AST, safe_errors: frozenset[str]
) -> Iterator[tuple[str, list[ast.stmt]]]:
    for node in ast.walk(tree):
        match node:
            case ast.ExceptHandler(name=str(name), type=caught) if not _only_safe(
                caught, safe_errors
            ):
                yield name, node.body
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                for argument in _arguments(node.args):
                    if _names_an_exception(argument.annotation):
                        yield argument.arg, node.body


def _only_safe(caught: ast.expr | None, safe_errors: frozenset[str]) -> bool:
    if caught is None:
        return False
    names = [
        _type_name(item) for item in (caught.elts if isinstance(caught, ast.Tuple) else [caught])
    ]
    return all(name in safe_errors for name in names)


def _type_name(node: ast.expr) -> str | None:
    match node:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name
    return None


def _arguments(args: ast.arguments) -> Iterator[ast.arg]:
    yield from args.posonlyargs
    yield from args.args
    yield from args.kwonlyargs
    if args.vararg is not None:
        yield args.vararg
    if args.kwarg is not None:
        yield args.kwarg


def _names_an_exception(annotation: ast.expr | None) -> bool:
    if annotation is None:
        return False
    names = (_type_name(node) for node in ast.walk(annotation) if isinstance(node, ast.expr))
    return any(
        name is not None and (name == EXCEPTION_BASE or name.endswith(EXCEPTION_SUFFIXES))
        for name in names
    )


def _span_sinks(scope: Iterable[ast.stmt]) -> Iterator[ast.AST]:
    """Expressões que gravam em spans ou em dicts de atributos de span."""
    for statement in scope:
        for node in ast.walk(statement):
            match node:
                case ast.Call(func=ast.Attribute(attr=method) | ast.Name(id=method)) if (
                    method in SPAN_CALLS
                ):
                    if method in {"start_span", "start_as_current_span"}:
                        yield from (kw.value for kw in node.keywords if kw.arg == "attributes")
                    else:
                        yield from node.args
                        yield from (kw.value for kw in node.keywords)
                case ast.Call(func=ast.Attribute(value=target, attr="update")) if _is_span_dict(
                    target
                ):
                    yield node
                case ast.Assign(targets=targets) if any(_is_span_dict(item) for item in targets):
                    yield node.value
                case (
                    ast.AnnAssign(target=target, value=ast.expr() as value)
                    | ast.AugAssign(target=target, value=value)
                ) if _is_span_dict(target):
                    yield value


def _is_span_dict(target: ast.expr) -> bool:
    while isinstance(target, ast.Subscript):
        target = target.value
    match target:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name == "attributes" or name.endswith("_attributes") or name == "extra"
    return False


def _raw_uses(node: ast.AST, name: str) -> Iterator[int]:
    if _is_reduced(node):
        return
    if isinstance(node, ast.Name) and node.id == name:
        yield node.lineno
        return
    for child in ast.iter_child_nodes(node):
        yield from _raw_uses(child, name)


def _is_reduced(node: ast.AST) -> bool:
    match node:
        case ast.Call(func=ast.Name(id=function) | ast.Attribute(attr=function)) if (
            function in REDUCERS
        ):
            return True
        case ast.Call(
            func=ast.Name(id="getattr"), args=[_, ast.Constant(value=str(attribute)), *_]
        ):
            return attribute in SAFE_ATTRIBUTES
        case ast.Attribute(attr=attribute):
            return attribute in SAFE_ATTRIBUTES
    return False


def _handler(body: str, caught: str = "OSError") -> str:
    return f"try:\n    pass\nexcept {caught} as error:\n    {body}\n"


@pytest.mark.parametrize(
    "source",
    [
        _handler('span.set_attribute("error.code", str(error))'),
        _handler('span.set_attributes({"error": repr(error)})'),
        _handler('tracer.start_span("op", attributes={"e": f"{error}"})'),
        _handler('with tracer.start_as_current_span("op", attributes={"e": error.args}): pass'),
        _handler('attempt_event.record({"e": str(error)})'),
        _handler("record_error(str(error))"),
        _handler("record_auth_refusal(str(error))"),
        _handler('attributes["detail"] = str(error)'),
        _handler("attributes.update(e=str(error))"),
        _handler('span.set_attribute("k", error)', caught="(MissingSecretError, OSError)"),
        'def _f(error: Exception | None) -> None:\n    span.set_attribute("e", str(error))\n',
    ],
    ids=[
        "set-attribute",
        "set-attributes",
        "start-span",
        "start-as-current-span",
        "attempt-record",
        "record-error",
        "record-auth-refusal",
        "attributes-subscript",
        "attributes-update",
        "except-misto",
        "parametro-anotado",
    ],
)
def test_verificador_span_acusa_excecao_crua(source: str) -> None:
    assert raw_span_exception_uses(source) == [source.count("\n")]


@pytest.mark.parametrize(
    "source",
    [
        _handler("attributes = {**exception_fields(error)}"),
        _handler('span.set_attribute("error.code", type(error).__name__)'),
        _handler('attributes = {"sqlstate": sqlstate_of(error)}'),
        _handler('span.set_attribute("error.code", error.errno)'),
        _handler('span.set_attribute("k", str(error))', caught="MissingSecretError"),
        _handler("raise PreparationError(str(error)) from error"),
        _handler("message = str(error)"),
        'def f(code: str) -> None:\n    span.set_attribute("error.code", code)\n',
    ],
    ids=[
        "exception-fields",
        "type-name",
        "sqlstate-of",
        "errno",
        "missing-secret-error",
        "raise-sem-span",
        "variavel-local",
        "parametro-str",
    ],
)
def test_verificador_span_aceita_redutores(source: str) -> None:
    assert raw_span_exception_uses(source) == []


def test_nenhum_span_recebe_excecao_crua() -> None:
    modules = sorted(SOURCE.rglob("*.py"))
    assert modules, f"nenhum módulo em {SOURCE}"

    offenders = [
        f"{module.relative_to(ROOT)}:{line}"
        for module in modules
        for line in raw_span_exception_uses(module.read_text(encoding="utf-8"))
    ]

    assert offenders == [], (
        "exceção crua em atributo de span; use código fechado ou redutor: " + ", ".join(offenders)
    )


def span_keys(source: str) -> Iterator[tuple[str, int]]:
    """Chaves literais gravadas em spans de aplicação em `src/goblinshift`."""
    tree = ast.parse(source)
    for node in _walk_excluding_asgi_redaction(tree):
        match node:
            case ast.Call(
                func=ast.Attribute(attr="set_attribute"),
                args=[ast.Constant(value=str(key)), *_],
            ):
                yield key, node.lineno
            case ast.Call(
                func=ast.Attribute(attr="set_attributes")
                | ast.Attribute(value=ast.Name(id="attempt_event"), attr="record")
                | ast.Name(id="record"),
                args=[first, *_],
            ):
                yield from _dict_keys(first)
            case ast.Call(
                func=ast.Attribute(attr="start_span" | "start_as_current_span"),
                keywords=keywords,
            ):
                for kw in keywords:
                    if kw.arg == "attributes":
                        yield from _dict_keys(kw.value)
            case ast.Assign(targets=targets, value=value) if any(
                _names_attributes(t) for t in targets
            ):
                yield from _dict_keys(value)
            case (
                ast.AnnAssign(target=target, value=ast.expr() as value)
                | ast.AugAssign(target=target, op=ast.BitOr(), value=value)
            ) if _names_attributes(target):
                yield from _dict_keys(value)
            case ast.Call(func=ast.Attribute(value=target, attr="update")) if _names_attributes(
                target
            ) or _is_current_extra(target):
                yield from _call_keys(node)
            case ast.Assign(targets=targets):
                for assigned in targets:
                    match assigned:
                        case ast.Subscript(value=base, slice=ast.Constant(value=str(literal))) if (
                            _names_attributes(base) or _is_current_extra(base)
                        ):
                            yield literal, assigned.lineno


def _walk_excluding_asgi_redaction(tree: ast.AST) -> Iterator[ast.AST]:
    """Percorre o módulo pulando o helper de redação ASGI (`_redact_request_attributes`)."""
    pending: list[ast.AST] = [tree]
    while pending:
        current = pending.pop()
        if isinstance(current, ast.FunctionDef) and current.name == _ASGI_REDACTION_HELPER:
            continue
        yield current
        pending.extend(ast.iter_child_nodes(current))


def _names_attributes(target: ast.expr) -> bool:
    match target:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name == "attributes" or name.endswith("_attributes")
    return False


def _is_current_extra(target: ast.expr) -> bool:
    return (
        isinstance(target, ast.Attribute)
        and target.attr == "extra"
        and isinstance(target.value, ast.Name)
        and target.value.id == "current"
    )


def _dict_keys(node: ast.expr | None) -> Iterator[tuple[str, int]]:
    match node:
        case ast.Dict(keys=keys):
            for key in keys:
                if isinstance(key, ast.Constant) and isinstance(key.value, str):
                    yield key.value, key.lineno
        case ast.Call(func=ast.Name(id="dict")):
            yield from _call_keys(node)


def _call_keys(call: ast.Call) -> Iterator[tuple[str, int]]:
    for argument in call.args:
        yield from _dict_keys(argument)
    for keyword in call.keywords:
        if keyword.arg is not None:
            yield keyword.arg, keyword.lineno


def _is_allowed_span_key(key: str) -> bool:
    return key in WIDE_EVENT_FIELDS or key.startswith(WIDE_EVENT_DYNAMIC_PREFIXES)


@pytest.mark.parametrize(
    "source",
    [
        'span.set_attribute("event.kind", "x")',
        'span.set_attributes({"k": 1})',
        'attempt_event.record({"k": 1})',
        'tracer.start_span("s", attributes={"k": 1})',
        'attributes = {"k": 1}',
        'attributes["k"] = 1',
        'current.extra["k"] = 1',
        'current.extra.update({"k": 1})',
    ],
    ids=[
        "set-attribute",
        "set-attributes",
        "attempt-record",
        "start-span",
        "attributes-dict",
        "attributes-subscript",
        "current-extra-subscript",
        "current-extra-update",
    ],
)
def test_coletor_span_keys_acha_a_chave(source: str) -> None:
    keys = [key for key, _ in span_keys(source)]
    assert len(keys) == 1


def test_toda_chave_literal_de_span_esta_na_allowlist() -> None:
    modules = sorted(SOURCE.rglob("*.py"))
    assert modules, f"nenhum módulo em {SOURCE}"

    outside = [
        f"{key} ({module.relative_to(ROOT)}:{line})"
        for module in modules
        for key, line in span_keys(module.read_text(encoding="utf-8"))
        if not _is_allowed_span_key(key)
    ]

    assert outside == [], (
        "chave de span fora de `WIDE_EVENT_FIELDS` / `WIDE_EVENT_DYNAMIC_PREFIXES`: "
        + ", ".join(outside)
    )


def test_contrato_allowlist_e_enums_de_cardinalidade_fechada() -> None:
    assert WIDE_EVENT_FIELDS.isdisjoint(FORBIDDEN_SPAN_FIELDS)
    for key in WIDE_EVENT_FIELDS:
        assert _FIELD_KEY.fullmatch(key), f"chave inválida na allowlist: {key!r}"
    for enum_cls in (ServiceRole, WideEventKind, RequestOutcome, MaintenanceOutcome):
        values = [member.value for member in enum_cls]
        assert values, enum_cls.__name__
        for value in values:
            assert _ENUM_VALUE.fullmatch(value), (
                f"valor fora do padrão em {enum_cls.__name__}: {value!r}"
            )


def _assert_contract_attributes(
    attributes: dict[str, object], expected_kind: WideEventKind
) -> None:
    assert attributes["main"] is True
    assert attributes["event.kind"] == expected_kind.value
    assert set(attributes).isdisjoint(FORBIDDEN_SPAN_FIELDS)
    outside = [key for key in attributes if not _is_allowed_span_key(key)]
    assert outside == [], f"chaves não autorizadas em {expected_kind.value}: {outside}"


def test_observacoes_cliente_sao_auxiliares_sem_redefinir_contexto_ou_sli() -> None:
    reported_request = str(uuid.UUID(int=42))
    run_id = str(uuid.UUID(int=43))
    batch = ClientTelemetryBatch.model_validate(
        {
            "version": 1,
            "events": [
                {
                    "stage": "upload",
                    "outcome": "success",
                    "duration_ms": 80,
                    "observation": "complete",
                    "request_id": reported_request,
                },
                {
                    "stage": "processing",
                    "outcome": "technical_failure",
                    "duration_ms": 250,
                    "observation": "partial",
                    "failure_kind": "network",
                    "error_code": "UNKNOWN",
                    "run_id": run_id,
                },
                {
                    "stage": "result",
                    "outcome": "download_started",
                    "duration_ms": 0,
                    "observation": "partial",
                    "run_id": run_id,
                },
            ],
        }
    )
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = provider.get_tracer("test")
    server_hash = "1" * 64
    with tracer.start_as_current_span("server.request") as request:
        parent_id = request.get_span_context().span_id
        emit_client_observations(tracer, batch, user_hash=server_hash)

    observations = [
        span for span in exporter.get_finished_spans() if span.name == "client.observation"
    ]
    assert len(observations) == 3
    for span in observations:
        attributes = dict(span.attributes or {})
        assert attributes["main"] is False
        assert attributes["event.kind"] == WideEventKind.CLIENT_OBSERVATION.value
        assert attributes["service.role"] == ServiceRole.API.value
        assert attributes["user.hash"] == server_hash
        assert set(attributes).isdisjoint(FORBIDDEN_SPAN_FIELDS)
        assert all(_is_allowed_span_key(key) for key in attributes)
        assert not any(key.startswith("slo.") for key in attributes)
        assert "request_id" not in attributes
        assert span.parent is not None and span.parent.span_id == parent_id
    assert observations[0].attributes is not None
    assert observations[0].attributes["client.reported_request_id"] == reported_request
    assert observations[1].attributes is not None
    assert observations[1].attributes["run_id"] == run_id
    assert observations[1].attributes["client.error_code"] == "UNKNOWN"


def test_produtores_puros_de_wide_events_respeitam_contrato() -> None:
    hasher = UserHasher(b"chave-de-teste-do-user-hash-com-32-caracteres")

    # 1. API HTTP wide event
    middleware = WideEventMiddleware(lambda *_args: None, hasher)  # type: ignore[arg-type]
    req = RequestEvent(started=0.0, status_code=200, completed=True, query_count=2)
    http_attrs = middleware._attributes(
        req, {"state": {"request_id": "req-1"}, "method": "GET"}, "/api/v1/me"
    )
    _assert_contract_attributes({"main": True, **http_attrs}, WideEventKind.HTTP_REQUEST)
    assert http_attrs["service.role"] == ServiceRole.API.value
    assert http_attrs["outcome"] == RequestOutcome.OK.value
    assert http_attrs["db.query.present"] is True
    assert http_attrs["request.has_error"] is False

    # 2. API saturation
    sat_exp = InMemorySpanExporter()
    sat_prov = TracerProvider()
    sat_prov.add_span_processor(SimpleSpanProcessor(sat_exp))
    counter = ConcurrencyLimitCounter()
    counter.handle(
        logging.LogRecord(
            "uvicorn.error",
            logging.WARNING,
            __file__,
            1,
            UVICORN_CONCURRENCY_MESSAGE,
            (),
            None,
        )
    )
    report_window(sat_prov.get_tracer("test"), counter)
    [sat_span] = sat_exp.get_finished_spans()
    _assert_contract_attributes(dict(sat_span.attributes or {}), WideEventKind.API_SATURATION)

    # 3. Run finished
    finished = FinishedRun(
        run_id=uuid.UUID("01890000-0000-7000-8000-000000000001"),
        owner_id=uuid.UUID("01890000-0000-7000-8000-00000000abcd"),
        recipe_id="csv-janitor",
        recipe_version=1,
        status=Status.SUCCEEDED,
        error_code=None,
        attempts=2,
        input_count=1,
        input_bytes=1234,
        accepted_at=datetime(2026, 10, 14, 12, 0, tzinfo=UTC),
        started_at=datetime(2026, 10, 14, 12, 0, 1, tzinfo=UTC),
        finished_at=datetime(2026, 10, 14, 12, 0, 2, tzinfo=UTC),
    )
    finished_attrs = finished.attributes(hasher)
    _assert_contract_attributes(dict(finished_attrs), WideEventKind.RUN_FINISHED)
    assert finished_attrs["run.is_retry"] is True
    assert finished_attrs["run.has_error"] is False
    assert finished_attrs["run.input_bytes"] == 1234

    # 4. Maintenance cycle
    maint_exp = InMemorySpanExporter()
    maint_prov = TracerProvider()
    maint_prov.add_span_processor(SimpleSpanProcessor(maint_exp))
    run_cycles(maint_prov.get_tracer("test"), (("execuções", lambda: {"runs_deleted": 1}),))
    [maint_span] = maint_exp.get_finished_spans()
    _assert_contract_attributes(dict(maint_span.attributes or {}), WideEventKind.MAINTENANCE_CYCLE)

    # 5. Webhook delivery
    wh_exp = InMemorySpanExporter()
    wh_prov = TracerProvider()
    wh_prov.add_span_processor(SimpleSpanProcessor(wh_exp))
    wh_dispatcher = WebhookDispatcher(
        Mock(),
        (b"0" * 32,),
        tracer=wh_prov.get_tracer("test"),
    )
    wh_dispatcher._emit_telemetry(
        event_type="run.succeeded",
        outcome=_OutcomeKind.DELIVERED,
        attempt=1,
        http_status=204,
        error_code=None,
        duration_ms=17,
    )
    [wh_span] = wh_exp.get_finished_spans()
    _assert_contract_attributes(dict(wh_span.attributes or {}), WideEventKind.WEBHOOK_DELIVERY)
    assert (wh_span.attributes or {})["service.role"] == ServiceRole.MAINTENANCE.value
