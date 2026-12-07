"""Dashboards como código no OpenObserve v1.1.2, sem OpenObserve."""

import re

import pytest

from openobserve.catalog import EDGE_STREAM, SLOS
from openobserve.dashboards import Dashboard, dashboards
from openobserve.provision import LOG_COLUMNS, TRACE_COLUMNS

pytestmark = pytest.mark.host_python

PREFIX = "gs-"
STANDARD_TRACE_COLUMNS = {"_timestamp", "operation_name"}
STANDARD_LOG_COLUMNS = {"_timestamp"}
DECLARED_TRACE_COLUMNS = set(TRACE_COLUMNS) | STANDARD_TRACE_COLUMNS
DECLARED_LOG_COLUMNS = set(LOG_COLUMNS) | STANDARD_LOG_COLUMNS


def _all_panels(dashboard: Dashboard) -> list[dict[str, object]]:
    payload = dashboard.payload()
    panels: list[dict[str, object]] = []
    for tab in payload["tabs"]:
        panels.extend(tab["panels"])
    return panels


def test_dashboards_gera_os_tres_dashboards_com_prefixo() -> None:
    items = dashboards(stream="default", prefix=PREFIX)

    assert [d.title for d in items] == [
        "gs-slos-e-queima",
        "gs-borda-e-pos-abertura",
        "gs-webhooks-e-ci",
    ]
    assert all(isinstance(d, Dashboard) for d in items)
    assert all(d.title.startswith("teste-") for d in dashboards(stream="s", prefix="teste-"))


def test_paineis_tem_ids_e_layouts_unicos_dentro_da_grade_de_192_colunas() -> None:
    for dash in dashboards(stream="default", prefix=PREFIX):
        panels = _all_panels(dash)
        assert panels, dash.title
        ids = [str(panel["id"]) for panel in panels]
        assert len(ids) == len(set(ids)), dash.title
        layout_indices = [panel["layout"]["i"] for panel in panels]  # type: ignore[index]
        assert len(layout_indices) == len(set(layout_indices)), dash.title
        for panel in panels:
            layout: dict[str, int] = panel["layout"]  # type: ignore[assignment]
            assert 0 <= layout["x"] < 192
            assert 1 <= layout["w"] <= 192
            assert layout["x"] + layout["w"] <= 192
            assert layout["y"] >= 0
            assert layout["h"] > 0


def test_payload_segue_contrato_v8_do_openobserve_sem_created_vazio() -> None:
    for dash in dashboards(stream="default", prefix=PREFIX):
        payload = dash.payload()
        assert "created" not in payload
        assert payload["version"] == 8
        assert payload["title"] == dash.title
        assert payload["tabs"]
        for panel in _all_panels(dash):
            assert panel["queryType"] == "sql"
            queries: list[dict[str, object]] = panel["queries"]  # type: ignore[assignment]
            assert len(queries) == 1
            query = queries[0]
            assert query["customQuery"] is True
            fields: dict[str, object] = query["fields"]  # type: ignore[assignment]
            assert isinstance(fields["filter"], dict)
            assert isinstance(fields["x"], list)
            assert isinstance(fields["y"], list)
            assert isinstance(fields["z"], list)


@pytest.mark.parametrize("dash", dashboards(stream="trafego", prefix=PREFIX), ids=lambda d: d.title)
def test_consultas_dos_paineis_sem_marcador_comentario_select_star_ou_segredo(
    dash: Dashboard,
) -> None:
    for panel in _all_panels(dash):
        queries: list[dict[str, object]] = panel["queries"]  # type: ignore[assignment]
        for query in queries:
            sql = str(query["query"])
            assert "$" not in sql
            assert "--" not in sql
            assert not re.search(r"select\s+\*", sql, re.IGNORECASE)
            assert "http://" not in sql.lower()
            assert "https://" not in sql.lower()
            assert "secret" not in sql.lower()


def test_paineis_usam_apenas_streams_pedidos_e_colunas_declaradas() -> None:
    items = dashboards(
        stream="traces_custom",
        prefix=PREFIX,
        edge_stream="borda_custom",
        ci_stream="ci_custom",
    )
    allowed_streams = {
        ("traces", "traces_custom"),
        ("logs", "borda_custom"),
        ("logs", "ci_custom"),
    }

    for dash in items:
        for panel in _all_panels(dash):
            queries: list[dict[str, object]] = panel["queries"]  # type: ignore[assignment]
            for query in queries:
                sql = str(query["query"])
                fields: dict[str, object] = query["fields"]  # type: ignore[assignment]
                stream = str(fields["stream"])
                stream_type = str(fields["stream_type"])
                assert (stream_type, stream) in allowed_streams
                assert f'FROM "{stream}"' in sql or any(
                    f'FROM "{stream}"' in slo.events_sql(stream) for slo in SLOS
                )
                if stream_type == "traces":
                    for prefix_col in re.findall(
                        r"\b(?:maintenance|alert|api|webhook|http|slo|run)_\w+", sql
                    ):
                        assert prefix_col in DECLARED_TRACE_COLUMNS, (
                            f"{dash.title}/{panel['id']}: {prefix_col}"
                        )
                    for col in ("main", "error_code", "duration_ms"):
                        if re.search(rf"\b{col}\b", sql):
                            assert col in DECLARED_TRACE_COLUMNS
                elif stream == "borda_custom":
                    edge_cols = re.findall(
                        r"\b(?:status|client|path|method|upstream_status|count)\b", sql
                    )
                    for col in edge_cols:
                        assert col in DECLARED_LOG_COLUMNS
                else:
                    assert stream == "ci_custom"
                    assert "service_name = 'goblinshift-ci'" in sql


def test_default_streams_batem_com_catalogo() -> None:
    items = dashboards(stream="default", prefix=PREFIX)
    streams = {
        (
            str(query["fields"]["stream_type"]),
            str(query["fields"]["stream"]),
        )
        for dash in items
        for panel in _all_panels(dash)
        for query in panel["queries"]  # type: ignore[attr-defined]
    }

    assert ("traces", "default") in streams
    assert ("logs", EDGE_STREAM) in streams
    assert ("logs", "default") in streams
