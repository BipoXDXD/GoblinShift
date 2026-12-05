"""Política e falhas do baseline; estes testes não iniciam Docker."""

import hashlib
import json
import time
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from tests.openobserve import collector_baseline as baseline
from tests.openobserve.collector_harness import CapturedSpan, encode_spans
from tests.openobserve.test_collector_harness import synthetic_span


def _complete() -> baseline.BaselineReport:
    observations = {
        name: baseline.Observation("observed", 1, "measured", "test_fixture")
        for name in baseline.REQUIRED_OBSERVATIONS
    }
    observations["queue_trace_size"] = baseline.Observation(
        "observed", 0, "measured", "test_fixture"
    )
    observations["refused_spans"] = baseline.Observation("observed", 0, "measured", "test_fixture")
    report = baseline.BaselineReport(
        state="complete",
        capacity_isolated=True,
        gates={name: baseline.GateEvidence("passed", "a" * 64) for name in baseline.GATES},
    )
    hashes = {"synthetic_source.py": "a" * 64}
    report.source = {
        "file_hashes": hashes,
        "manifest_sha256": hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest(),
        "collector_image": "synthetic@sha256:" + "a" * 64,
        "openobserve_image": "synthetic@sha256:" + "b" * 64,
    }
    for scenario in baseline.SCENARIOS:
        for repetition in range(1, 4):
            result = baseline.RoundResult(scenario, repetition)
            result.state = "complete"
            counts = baseline.EXPECTED_COUNTS.get(scenario, (3, 4096, 0))
            result.expected = dict(zip(baseline.CLASSES, counts, strict=True))
            if scenario == "pressure":
                result.refused_ingress = 2049
            result.received_unique = dict(result.expected)
            result.drain_s = 1
            result.backend_query_latency_s = 0.1
            if scenario == "idle":
                result.filesystem_metrics_observed = True
            result.actual_limits = {"Memory": 268_435_456, "NanoCpus": 250_000_000, "PidsLimit": 64}
            result.effective_platform = "linux/arm64"
            result.collector_image_id = "sha256:" + "a" * 64
            result.snapshots = [dict(observations), dict(observations)]
            report.rounds.append(result)
    return report


@pytest.mark.parametrize("main", [None, "true", False])
def test_classificacao_conserva_desconhecidos_e_main_invalido(main: object) -> None:
    attrs: dict[str, Any] = {} if main is None else {"main": main}
    span = replace(synthetic_span(), name="client.observation", attributes=attrs)
    assert baseline.classify_span(span) == "unknown"
    assert baseline.classify_span(replace(span, name="ci.run")) == "unknown"


def test_catalogo_sql_fechado_e_precedencia_de_preservacao() -> None:
    sql = replace(
        synthetic_span(),
        name="SELECT",
        scope=baseline.SQL_SCOPE,
        attributes={"db.system": "postgresql", "db.statement": "SELECT 1"},
    )
    assert baseline.classify_span(sql) == "auxiliary"
    assert baseline.classify_span(replace(sql, attributes={**sql.attributes, "main": False})) == (
        "auxiliary"
    )
    for attrs in (
        {**sql.attributes, "main": "true"},
        {**sql.attributes, "sampling.priority": 0},
        {**sql.attributes, "db.statement": 1},
        {**sql.attributes, "new.key": "new"},
        {"db.system": "sqlite"},
    ):
        assert baseline.classify_span(replace(sql, attributes=attrs)) == "unknown"
    assert baseline.classify_span(replace(sql, scope="browser")) == "unknown"
    for protected in (
        replace(sql, attributes={**sql.attributes, "main": True}),
        replace(sql, attributes={**sql.attributes, "alert.anything": 1}),
        replace(sql, attributes={**sql.attributes, "slo.execution.eligible": True}),
        replace(sql, status="ERROR"),
        replace(sql, name="attempt"),
    ):
        assert baseline.classify_span(protected) == "essential"


def test_corpus_fixo_conserva_bytes_ids_e_duracoes_entre_rodadas(monkeypatch: Any) -> None:
    class Harness:
        def post(self, _spans: object) -> int:
            return 200

    def unexpected_clock() -> int:
        raise AssertionError("base temporal fixada não deve consultar relógio por rodada")

    monkeypatch.setattr(time, "time_ns", unexpected_clock)
    first: list[CapturedSpan] = []
    second: list[CapturedSpan] = []
    h: Any = Harness()
    baseline._execute_scenario(h, baseline.RoundResult("mixed", 1), first, base_ns=123_000_000_000)
    baseline._execute_scenario(h, baseline.RoundResult("mixed", 2), second, base_ns=123_000_000_000)
    assert len(first) == len(second) == 30
    assert encode_spans(first) == encode_spans(second)
    assert [s.key for s in first] == [s.key for s in second]
    assert all(s.start_ns == 123_000_000_000 for s in first)
    assert all(s.end_ns - s.start_ns == 6_000_000_000 for s in first)
    assert first[2].links == (first[0].key,)


def test_erro_predominante_nao_habilita_descarte_protegido() -> None:
    spans = baseline.flow_batch(1, auxiliary=16, failed=True, base_ns=1)
    assert len(spans) == 17
    assert {baseline.classify_span(s) for s in spans} == {"essential"}
    report = _complete()
    for result in report.rounds:
        if result.scenario == "error_majority":
            result.refused_ingress = 17
    decision = baseline.decide_reduction(report)
    assert decision.status == "inconclusive"
    assert decision.sampling_percentage is None
    assert "protected_deficit" in decision.reason_codes


@pytest.mark.parametrize("missing", ["round", "metric", "drain", "gate", "body", "pending"])
def test_decisao_sem_baseline_completo_e_inconclusiva(missing: str) -> None:
    report = _complete()
    if missing == "round":
        report.rounds.pop()
    elif missing == "metric":
        report.rounds[0].snapshots[-1].pop("heap_bytes")
    elif missing == "drain":
        report.rounds[0].drain_s = None
    elif missing == "gate":
        report.gates.pop("T2")
    elif missing == "body":
        report.rounds[0].body_mismatches = 1
    else:
        report.rounds[0].pending_after = 1
    decision = baseline.decide_reduction(report)
    assert decision.status == "inconclusive"
    assert decision.sampling_percentage is None


def test_baseline_sem_deficit_mantem_todos() -> None:
    decision = baseline.decide_reduction(_complete())
    assert decision.status == "keep_all"
    assert decision.reason_codes == ["within_budget"]
    assert decision.sampling_percentage is None


def test_deficit_auxiliar_pede_investigacao_sem_percentual() -> None:
    report = _complete()
    for result in report.rounds:
        if result.scenario == "flow_aux":
            result.refused_ingress = 17
    decision = baseline.decide_reduction(report)
    assert decision.status == "investigate_auxiliary"
    assert decision.reason_codes == ["auxiliary_attributed_deficit"]
    assert decision.sampling_percentage is None
    report.rounds[0].oom = True
    assert baseline.decide_reduction(report).status == "inconclusive"


def test_deficit_nao_atribuivel_e_concorrencia_nao_autorizam_t4() -> None:
    report = _complete()
    next(r for r in report.rounds if r.scenario == "flow_aux").refused_ingress = 17
    assert baseline.decide_reduction(report).status == "inconclusive"
    report = _complete()
    report.capacity_isolated = False
    # Ruling do coordenador: 100% saudável sob DB leve permite keep_all, sem extrapolação.
    assert baseline.decide_reduction(report).status == "keep_all"
    for result in report.rounds:
        if result.scenario == "flow_aux":
            result.refused_ingress = 17
    assert "external_contention" in baseline.decide_reduction(report).reason_codes
    report = _complete()
    for result in report.rounds:
        if result.scenario in {"pressure", "destination_503", "ack_lost"}:
            result.refused_ingress += 17
    assert baseline.decide_reduction(report).status == "keep_all"


def test_instrumento_ausente_continua_null_sem_inventar_zero() -> None:
    report = _complete()
    report.rounds[0].snapshots[-1]["send_failed_spans"] = baseline.Observation(
        "not_emitted", None, "known_terminal_semantics", "obs_report_sender.go@v0.162.0"
    )
    payload = json.loads(baseline.report_json(report))
    value = payload["rounds"][0]["snapshots"][-1]["send_failed_spans"]
    assert value["value"] is None and value["state"] == "not_emitted"
    assert payload["decision"]["status"] == "keep_all"
    text = baseline.report_json(report)
    assert "db.statement" not in text and "trace_id" not in text


@pytest.mark.parametrize("field", ["main", "capacity", "queue", "sampling"])
def test_contrato_de_recursos_e_proveniencia_nao_e_inferido(field: str) -> None:
    report = _complete()
    if field == "main":
        report.rounds[0].essential_missing = 1
    elif field == "capacity":
        report.rounds[0].actual_limits["Memory"] *= 2
    elif field == "queue":
        report.rounds[0].snapshots[-1]["queue_trace_size"] = baseline.Observation(
            "observed", 2, "measured", "test_fixture"
        )
    else:
        report.provenance["inclusion_probability"] = 0.5
    assert baseline.decide_reduction(report).status == "inconclusive"


def test_delta_nao_trata_primeira_serie_ausente_como_zero() -> None:
    result = baseline.RoundResult("mixed", 1)
    result.snapshots = [
        {
            "accepted_spans": baseline.Observation("unavailable", None, "missing", "test_fixture"),
            "cpu_ns": baseline.Observation("observed", 10, "measured", "test_fixture"),
        },
        {
            "accepted_spans": baseline.Observation("observed", 30, "measured", "test_fixture"),
            "cpu_ns": baseline.Observation("observed", 12, "measured", "test_fixture"),
        },
    ]
    baseline._deltas(result)
    assert result.metric_deltas["accepted_spans"].value is None
    assert result.metric_deltas["cpu_ns"].value == 2


def test_saida_fora_da_raiz_e_symlink_sao_recusados(tmp_path: Path, monkeypatch: Any) -> None:
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    monkeypatch.setattr(baseline, "ROOT", allowed)
    with pytest.raises(ValueError, match="output_outside_root"):
        baseline.run_baseline(rounds=3, output_root=tmp_path / "outside")
    (allowed / "escape").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError, match="output_outside_root"):
        baseline.run_baseline(rounds=3, output_root=allowed / "escape" / "outside")
    assert not (tmp_path / "outside").exists()


@pytest.mark.parametrize("failure", [RuntimeError("private detail"), KeyboardInterrupt()])
def test_falha_e_interrupcao_salvam_estado_sem_sobrescrever(
    tmp_path: Path, monkeypatch: Any, failure: BaseException
) -> None:
    monkeypatch.setattr(baseline, "ROOT", tmp_path)
    monkeypatch.setattr(baseline, "_source", lambda: {"manifest_sha256": "a" * 64})
    monkeypatch.setattr(baseline, "_load_gates", lambda: _complete().gates)
    monkeypatch.setattr(baseline, "_external_consumers", lambda: [])
    monkeypatch.setattr(baseline, "_memory_checkpoint", lambda: {})
    cleaned: list[bool] = []

    @contextmanager
    def failed_round(*_args: object, **_kwargs: object) -> Any:
        try:
            raise failure
            yield  # pragma: no cover — conserva o protocolo de contextmanager
        finally:
            cleaned.append(True)

    monkeypatch.setattr(baseline, "collector_runtime", failed_round)
    first = baseline.run_baseline(rounds=3, output_root=tmp_path / "reports")
    before = first.read_bytes()
    second = baseline.run_baseline(rounds=3, output_root=tmp_path / "reports")
    assert first != second and first.read_bytes() == before
    result = json.loads(second.read_text())
    assert result["state"] == ("interrupted" if isinstance(failure, KeyboardInterrupt) else "error")
    assert result["decision"]["status"] == "inconclusive"
    assert "private detail" not in second.read_text()
    assert cleaned == [True, True]


def test_docker_indisponivel_produz_relatorio_e_exit_nao_zero(
    tmp_path: Path, monkeypatch: Any
) -> None:
    monkeypatch.setattr(baseline, "ROOT", tmp_path)
    monkeypatch.setattr(baseline, "_source", lambda: {"manifest_sha256": "a" * 64})
    monkeypatch.setattr(baseline, "_load_gates", lambda: _complete().gates)

    def unavailable() -> list[dict[str, Any]]:
        raise baseline.DockerException("private address/header")

    monkeypatch.setattr(baseline, "_external_consumers", unavailable)
    code = baseline.main(["--output-root", str(tmp_path / "reports"), "--rounds", "3"])
    assert code == 1
    report = next((tmp_path / "reports").glob("**/report.json"))
    result = json.loads(report.read_text())
    assert result["errors"] == ["docker_unavailable"]
    assert "private address" not in report.read_text()


def test_gate_ligado_ao_hash_corrente_e_nao_ao_nome_do_log(
    tmp_path: Path, monkeypatch: Any
) -> None:
    monkeypatch.setattr(baseline, "ROOT", tmp_path)
    monkeypatch.setattr(baseline, "WORK", tmp_path)
    source = tmp_path / "source.py"
    source.write_text("verified source")
    log = tmp_path / "gate.log"
    log.write_text("observed exit zero")
    entry = {
        "T2": {
            "log": "gate.log",
            "exit_code": 0,
            "evidence_sha256": baseline._sha(log),
            "source_hashes": {"source.py": baseline._sha(source)},
        }
    }
    (tmp_path / "t3-gates.json").write_text(json.dumps(entry))
    assert baseline._load_gates()["T2"].status == "passed"
    source.write_text("changed source")
    assert baseline._load_gates()["T2"].status == "failed"


@pytest.mark.parametrize("mode", ["runtime", "interrupt"])
def test_recursos_entregues_ao_cenario_sao_fechados_na_falha(
    tmp_path: Path, monkeypatch: Any, mode: str
) -> None:
    from tests.openobserve.test_collector_harness import _DelayedSnapshots

    closed: list[bool] = []
    modes: list[str] = []

    class Wrapped:
        def __init__(self) -> None:
            self.attrs = {
                "HostConfig": {"Memory": 268_435_456, "NanoCpus": 250_000_000, "PidsLimit": 64}
            }
            self.image: Any = type(
                "Image",
                (),
                {"id": "sha256:synthetic", "attrs": {"Os": "linux", "Architecture": "arm64"}},
            )()

        def reload(self) -> None:
            pass

        def get_wrapped_container(self) -> Any:
            return self

    class Harness(_DelayedSnapshots):
        container: Any = Wrapped()

        def set_destination_mode(self, mode: str) -> None:
            modes.append(mode)

    @contextmanager
    def runtime(directory: Path, **_kwargs: object) -> Any:
        directory.mkdir()
        (directory / "runtime-resources.json").write_text("{}")
        try:
            yield Harness([1])
        finally:
            closed.append(True)

    def fail(*_args: object) -> None:
        if mode == "interrupt":
            raise KeyboardInterrupt
        raise RuntimeError("private data")

    monkeypatch.setattr(baseline, "collector_runtime", runtime)
    monkeypatch.setattr(baseline, "_execute_scenario", fail)
    with pytest.raises(KeyboardInterrupt if mode == "interrupt" else RuntimeError):
        baseline._run_round(baseline.RoundResult("mixed", 1), tmp_path / "runtime")
    assert closed == [True] and modes == ["ok"]


def test_paginacao_backend_reconcilia_ids_e_nao_somente_contagem() -> None:
    spans = [replace(synthetic_span(i), name="attempt") for i in range(1, 1202)]
    expected = {s.key for s in spans}
    queries: list[str] = []

    class API:
        def search(self, sql: str, *_args: object) -> list[dict[str, str]]:
            queries.append(sql)
            return [
                {"trace_id": trace, "span_id": span}
                for trace, span in expected
                if f"'{span}'" in sql
            ]

    harness: Any = type("Harness", (), {"api": API(), "stream": "exclusive"})()
    assert baseline.backend_ids(harness, expected) == expected
    assert len(queries) == 3
    assert all(sql.count(",") < 514 for sql in queries)
