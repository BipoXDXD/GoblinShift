"""Preservação observada pelo Collector real; resposta de ingresso sozinha não aprova."""

import json
from dataclasses import asdict
from pathlib import Path

import pytest

from tests.openobserve.collector_harness import CollectorHarness
from tests.openobserve.test_collector_harness import synthetic_span

pytestmark = pytest.mark.openobserve


def test_collector_entrega_span_autenticado(collector_sink: CollectorHarness) -> None:
    span = synthetic_span()
    assert collector_sink.post([span]) == 200
    assert collector_sink.wait_for_ids({span.key}) == [span]


def test_sem_token_nao_entrega_span(collector_sink: CollectorHarness) -> None:
    span = synthetic_span()
    assert collector_sink.post([span], authenticated=False) == 401
    assert collector_sink.received() == []


def test_limites_reais_e_limiter(collector_sink: CollectorHarness, tmp_path: Path) -> None:
    container = collector_sink.container.get_wrapped_container()
    container.reload()
    host = container.attrs["HostConfig"]
    assert (host["Memory"], host["NanoCpus"], host["PidsLimit"]) == (
        268_435_456,
        250_000_000,
        64,
    )
    assert "8888/tcp" not in (host["PortBindings"] or {})
    assert collector_sink.config["processors"]["memory_limiter"] == {
        "check_interval": "1s",
        "limit_mib": 180,
        "spike_limit_mib": 40,
    }
    span = synthetic_span()
    assert collector_sink.post([span]) == 200
    collector_sink.wait_for_ids({span.key})
    snapshot = collector_sink.snapshot()
    assert snapshot.memory_limit_bytes == 268_435_456
    assert snapshot.memory_current_bytes is not None
    assert snapshot.rss_bytes is not None
    assert snapshot.heap_alloc_bytes is not None
    assert snapshot.metric("otelcol_receiver_accepted_spans") is not None
    assert snapshot.metric("otelcol_exporter_sent_spans") is not None
    assert snapshot.oom_killed is False
    assert snapshot.restart_count == 0
    (tmp_path / "observed-limits.json").write_text(
        json.dumps(
            {
                "limits": {key: host[key] for key in ("Memory", "NanoCpus", "PidsLimit")},
                "snapshot": asdict(snapshot),
            },
            indent=2,
            allow_nan=False,
        ),
        encoding="utf-8",
    )


def test_collector_entrega_ao_openobserve(collector_openobserve: CollectorHarness) -> None:
    span = synthetic_span()
    assert collector_openobserve.post([span]) == 200
    assert collector_openobserve.wait_for_ids({span.key}) == [span]
    assert span.key in collector_openobserve.backend_ids()
