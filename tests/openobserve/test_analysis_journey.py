"""Ciclo de análise com coortes sintéticas, sem inferir sucesso de eventos ausentes.

Observability Engineering, caps. 8 e 19: comparar uma coorte lenta à saudável,
refinar pelos tempos do servidor e correlacionar observações sem tratá-las como SLI.
As fixtures demonstram consultas; não são uma medição de desempenho de produção.
"""

import time
from uuid import UUID

import pytest
from opentelemetry.util.types import AttributeValue

from openobserve.provision import declare_columns
from tests.openobserve.collector_harness import CapturedSpan, CollectorHarness
from tests.openobserve.conftest import now_us

pytestmark = pytest.mark.openobserve

NS_PER_MS = 1_000_000
USER_HASH = "a1" * 32


def _span(
    number: int, name: str, duration_ms: int, attributes: dict[str, AttributeValue]
) -> CapturedSpan:
    start = time.time_ns() - 120_000_000_000
    return CapturedSpan(
        key=(f"{number:032x}", f"{number:016x}"),
        parent_span_id=None,
        name=name,
        start_ns=start,
        end_ns=start + duration_ms * NS_PER_MS,
        status="OK",
        scope="goblinshift.analysis.fixture",
        attributes=attributes,
        resource={"service.name": "goblinshift-analysis-fixture"},
    )


def test_analysis_refines_cohort_and_keeps_missing_client_coverage_unknown(
    collector_openobserve: CollectorHarness,
) -> None:
    harness = collector_openobserve
    api = harness.api
    assert api is not None
    runs = (str(UUID(int=1)), str(UUID(int=2)))
    # Mesmas duas operações durante todo o ensaio: a coorte 2 espera mais na fila.
    server = [
        _span(
            version,
            "run.finished",
            0,
            {
                "main": True,
                "event.kind": "run_finished",
                "service.role": "worker",
                "user.hash": USER_HASH,
                "run_id": runs[version - 1],
                "recipe_id": "csv-janitor",
                "recipe_version": version,
                "run.state": "succeeded",
                "run.duration_ms": duration,
                "run.queue_wait_ms": queue,
                "slo.execution.eligible": True,
            },
        )
        for version, duration, queue in [(1, 700, 100), (2, 1000, 5000)]
    ]
    server.extend(
        _span(
            10 + version,
            "attempt",
            processing,
            {
                "main": True,
                "event.kind": "run_attempt",
                "service.role": "worker",
                "user.hash": USER_HASH,
                "run_id": runs[version - 1],
                "recipe_id": "csv-janitor",
                "recipe_version": version,
                "process_ms": processing,
                "queue_wait_ms": queue,
            },
        )
        for version, queue, processing in [(1, 100, 700), (2, 5000, 1000)]
    )
    assert harness.post(server) == 200
    delivered = {span.key for span in server}
    harness.wait_for_ids(delivered)
    # Mesmo provisionamento usado em produção: uma coorte sem erros não cria error_code.
    declare_columns(api, harness.stream)
    window_start, window_end = now_us() - 600_000_000, now_us() + 60_000_000
    rows = api.search(
        f"SELECT * FROM \"{harness.stream}\" WHERE operation_name = 'run.finished' "
        "ORDER BY TRY_CAST(recipe_version AS BIGINT)",
        "traces",
        window_start,
        window_end,
    )
    assert len(rows) == 2
    assert [int(row["run_duration_ms"]) for row in rows] == [700, 1000]
    # Refinamento: há evidência de espera na fila, sem atribuir causalidade ao SHA/versão.
    assert [int(row["run_queue_wait_ms"]) for row in rows] == [100, 5000]
    # Neste corpus, fila + execução corresponde ao intervalo completo observado no cliente.
    assert [int(row["run_queue_wait_ms"]) + int(row["run_duration_ms"]) for row in rows] == [
        800,
        6000,
    ]
    assert [(row["run_id"], row["user_hash"]) for row in rows] == [(run, USER_HASH) for run in runs]
    attempts = api.search(
        f'SELECT run_id, user_hash, process_ms FROM "{harness.stream}" '
        "WHERE operation_name = 'attempt' ORDER BY TRY_CAST(recipe_version AS BIGINT)",
        "traces",
        window_start,
        window_end,
    )
    assert [int(row["process_ms"]) for row in attempts] == [700, 1000]
    assert [(row["run_id"], row["user_hash"]) for row in attempts] == [
        (run, USER_HASH) for run in runs
    ]

    def observed_client_runs() -> set[tuple[str, str]]:
        observations = api.search(
            f'SELECT run_id, user_hash FROM "{harness.stream}" '
            "WHERE operation_name = 'client.observation' AND main = 'false'",
            "traces",
            window_start,
            window_end,
        )
        return {(str(row["run_id"]), str(row["user_hash"])) for row in observations}

    assert observed_client_runs() == set()
    assert harness.query_sli("execucao") == (2, 2)
    for index, duration in enumerate([800, 6000]):
        observation = _span(
            100 + index,
            "client.observation",
            0,
            {
                "main": False,
                "event.kind": "client_observation",
                "service.role": "api",
                "user.hash": USER_HASH,
                "run_id": runs[index],
                "client.stage": "processing",
                "client.outcome": "success",
                "client.duration_ms": duration,
                "client.observation": "complete",
            },
        )
        assert harness.post([observation]) == 200
        delivered.add(observation.key)
        harness.wait_for_ids(delivered)
        assert observed_client_runs() == {(run, USER_HASH) for run in runs[: index + 1]}
        # Receber menos observações não melhora o SLI nem demonstra abandono/cancelamento.
        assert harness.query_sli("execucao") == (2, 2)
    # Não existe denominador independente de inícios no browser nesta pipeline.
    # Mesmo com duas observações recebidas, a cobertura global continua desconhecida.
