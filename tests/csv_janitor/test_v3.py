"""Testes estritos (TDD) para o csv-janitor v3: parâmetros, transformações, stats e catálogo."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from goblinshift.catalog.csv_janitor_v3 import CsvJanitorV3Parameters, SortKeyParameters
from goblinshift.processing.csv_janitor import (
    MAX_COLUMN_CHARS,
    MAX_SORT_KEYS,
    Delimiter,
    Filter,
    FilterOp,
    FormulaGuard,
    InvalidParametersError,
    Params,
    RejectionCode,
    SortDirection,
    SortKey,
    WarningCode,
    params_from_mapping,
    params_v2_from_mapping,
    params_v3_from_mapping,
)
from goblinshift.processing.csv_janitor.recipe import VERSION_3, CsvJanitor
from goblinshift.processing.output_dir import FileSystemOutputDir
from goblinshift.processing.recipe import InputFile, ItemOk, ItemRejected, ItemWarningCode
from tests.csv_janitor.support import cleaned, output, rejected


def test_v3_defaults_preservam_comportamento_anterior() -> None:
    params = params_v3_from_mapping({})

    assert params == Params()
    assert params.sort_by == ()
    assert dict(params.rename_columns) == {}
    assert params.drop_empty_columns is False
    assert params.fill_short_rows is False
    assert params.deduplicate_normalized is False


@pytest.mark.parametrize(
    "raw",
    [
        {"sort_by": [{"column": "a"}]},
        {"rename_columns": {"a": "b"}},
        {"drop_empty_columns": True},
        {"fill_short_rows": True},
        {"deduplicate_normalized": False},
    ],
)
def test_parsers_v1_e_v2_recusam_opcoes_v3(raw: dict[str, object]) -> None:
    with pytest.raises(InvalidParametersError, match="opções desconhecidas"):
        params_from_mapping(raw)
    with pytest.raises(InvalidParametersError, match="opções desconhecidas"):
        params_v2_from_mapping(raw)


def test_params_v3_from_mapping_converte_todas_as_opcoes() -> None:
    raw: dict[str, object] = {
        "input_delimiter": ";",
        "output_delimiter": ",",
        "deduplicate_by": ["email"],
        "deduplicate_normalized": True,
        "sort_by": [
            {"column": "score", "direction": "desc", "numeric": True},
            {"column": "email"},
        ],
        "rename_columns": {"email": "correo", "score": "nota"},
        "drop_empty_columns": True,
        "fill_short_rows": True,
    }

    params = params_v3_from_mapping(raw)

    assert params == Params(
        input_delimiter=Delimiter.SEMICOLON,
        deduplicate_by=("email",),
        deduplicate_normalized=True,
        sort_by=(
            SortKey("score", SortDirection.DESC, numeric=True),
            SortKey("email", SortDirection.ASC, numeric=False),
        ),
        rename_columns={"email": "correo", "score": "nota"},
        drop_empty_columns=True,
        fill_short_rows=True,
    )


@pytest.mark.parametrize(
    ("build", "match"),
    [
        (lambda: Params(deduplicate_normalized=True), "deduplicate_by"),
        (
            lambda: Params(sort_by=tuple(SortKey(f"c{i}") for i in range(MAX_SORT_KEYS + 1))),
            str(MAX_SORT_KEYS),
        ),
        (
            lambda: Params(sort_by=(SortKey("a"), SortKey("a", SortDirection.DESC))),
            "sort_by",
        ),
        (lambda: SortKey(""), "vazio"),
        (lambda: SortKey("x" * (MAX_COLUMN_CHARS + 1)), str(MAX_COLUMN_CHARS)),
        (lambda: Params(rename_columns={"": "b"}), "vazio"),
        (lambda: Params(rename_columns={"a": ""}), "vazio"),
        (lambda: Params(rename_columns={"a" * (MAX_COLUMN_CHARS + 1): "b"}), str(MAX_COLUMN_CHARS)),
        (lambda: Params(rename_columns={"a": "b" * (MAX_COLUMN_CHARS + 1)}), str(MAX_COLUMN_CHARS)),
        (lambda: Params(rename_columns={"a": "x", "b": "x"}), "rename_columns"),
        (
            lambda: Params(output_columns=("a", "b"), rename_columns={"a": "b"}),
            "rename_columns",
        ),
    ],
)
def test_regras_combinatorias_v3_recusam_config_invalida(build: object, match: str) -> None:
    with pytest.raises(InvalidParametersError, match=match):
        build()  # type: ignore[operator]


def test_referenced_columns_inclui_sort_by_e_rename_columns() -> None:
    params = Params(
        trim_columns=("a",),
        sort_by=(SortKey("b"), SortKey("a")),
        rename_columns={"c": "c_novo", "a": "a_novo"},
    )

    assert params.referenced_columns == ("a", "b", "c")


def test_sort_by_ou_rename_com_coluna_inexistente_rejeita_tabela() -> None:
    assert rejected("a,b\r\n1,2\r\n", Params(sort_by=(SortKey("z"),))).code is (
        RejectionCode.CSV_STRUCTURE_INVALID
    )
    assert rejected("a,b\r\n1,2\r\n", Params(rename_columns={"z": "x"})).code is (
        RejectionCode.CSV_STRUCTURE_INVALID
    )


def test_deduplicate_normalized_ignora_espacos_e_caixa_mas_preserva_valor() -> None:
    params = Params(deduplicate_by=("email",), deduplicate_normalized=True)
    table = "email,nome\r\n  Ana@Exemplo.COM ,Ana\r\nana@exemplo.com,Ana 2\r\nbia@x.com,Bia\r\n"

    result = cleaned(table, params)

    assert result.counts.duplicates_removed == 1
    assert result.content == b"email,nome\r\n  Ana@Exemplo.COM ,Ana\r\nbia@x.com,Bia\r\n"


def test_sort_by_textual_multichave_estavel() -> None:
    params = Params(
        sort_by=(SortKey("grupo", SortDirection.ASC), SortKey("nome", SortDirection.DESC))
    )
    table = "grupo,nome,id\r\nb,Ana,1\r\na,Carlos,2\r\na,Bia,3\r\na,Bia,4\r\n"

    assert output(table, params) == (
        "grupo,nome,id\r\na,Carlos,2\r\na,Bia,3\r\na,Bia,4\r\nb,Ana,1\r\n"
    )


@pytest.mark.parametrize(
    ("direction", "expected_ids"),
    [
        (SortDirection.ASC, ["n2", "n1", "n3", "vazio", "txt", "nan", "inf", "ninf"]),
        (SortDirection.DESC, ["n3", "n1", "n2", "vazio", "txt", "nan", "inf", "ninf"]),
    ],
)
def test_sort_by_numeric_usa_decimal_e_poe_invalidos_e_vazios_sempre_por_ultimo(
    direction: SortDirection, expected_ids: list[str]
) -> None:
    params = Params(sort_by=(SortKey("valor", direction, numeric=True),))
    table = (
        "id,valor\r\n"
        "vazio,\r\n"
        "n1, 2.5 \r\n"
        "txt,abc\r\n"
        "n2,-10\r\n"
        "nan,NaN\r\n"
        "n3,100\r\n"
        "inf,Infinity\r\n"
        "ninf,-Infinity\r\n"
    )

    lines = output(table, params).splitlines()[1:]
    assert [line.split(",")[0] for line in lines] == expected_ids


def test_drop_empty_columns_remove_colunas_vazias_e_rejeita_se_todas_cairem() -> None:
    params = Params(drop_empty_columns=True)

    assert output("a,b,c\r\n1,,3\r\n2,,\r\n", params) == "a,c\r\n1,3\r\n2,\r\n"

    rejection = rejected("a,b\r\n,\r\n,\r\n", params)
    assert rejection.code is RejectionCode.CSV_STRUCTURE_INVALID


def test_drop_empty_columns_com_tudo_filtrado_preserva_cabecalho_e_aviso() -> None:
    params = Params(filters=(Filter("a", FilterOp.EQ, "nao"),), drop_empty_columns=True)

    result = cleaned("a,b\r\n1,2\r\n", params)

    assert result.content == b"a,b\r\n"
    assert [w.code for w in result.warnings] == [WarningCode.ALL_RECORDS_FILTERED]


def test_rename_columns_renomeia_cabecalho_e_rejeita_colisao_na_tabela() -> None:
    params = Params(rename_columns={"a": "alpha", "c": "gamma"})
    assert output("a,b,c\r\n1,2,3\r\n", params) == "alpha,b,gamma\r\n1,2,3\r\n"

    collision = rejected("a,b\r\n1,2\r\n", Params(rename_columns={"a": "b"}))
    assert collision.code is RejectionCode.CSV_STRUCTURE_INVALID


def test_drop_empty_columns_antes_de_rename_evita_colisao() -> None:
    params = Params(drop_empty_columns=True, rename_columns={"a": "b"})

    assert output("a,b\r\n1,\r\n", params) == "b\r\n1\r\n"


def test_fill_short_rows_preenche_curtas_emite_aviso_e_rejeita_longas() -> None:
    params = Params(fill_short_rows=True)
    table = "a,b,c\r\n1\r\n2,3\r\n4,5,6\r\n"

    result = cleaned(table, params)

    assert result.content == b"a,b,c\r\n1,,\r\n2,3,\r\n4,5,6\r\n"
    assert result.filled_short_rows_count == 2
    assert result.counts.records_read == 3
    assert result.counts.written == 3
    assert [w.code for w in result.warnings] == [WarningCode.SHORT_ROWS_FILLED]

    long_rejection = rejected("a,b\r\n1,2,3\r\n", params)
    assert long_rejection.code is RejectionCode.CSV_STRUCTURE_INVALID


def test_column_stats_calcula_contagens_e_top_values_truncados_a_80_chars() -> None:
    long_val = "x" * 100
    rows = "\r\n".join(
        [
            "nome,nota",
            f"{long_val},10",
            f"{long_val},10",
            "Ana,",
            "Bia,20",
            "Caio,30",
            "Duda,40",
            "Eva,50",
            "Fabi,60",
        ]
    )
    result = cleaned(rows + "\r\n", Params(formula_guard=FormulaGuard.TAB_PREFIX))

    assert len(result.column_stats) == 2
    nome_stat, nota_stat = result.column_stats
    assert nome_stat.column == "nome"
    assert nome_stat.non_empty_count == 8
    assert nome_stat.empty_count == 0
    assert nome_stat.distinct_count == 7
    assert len(nome_stat.top_values) == 5
    assert nome_stat.top_values[0].count == 2
    assert len(nome_stat.top_values[0].value) == 80
    assert nome_stat.top_values[0].value.endswith("…")

    assert nota_stat.column == "nota"
    assert nota_stat.non_empty_count == 7
    assert nota_stat.empty_count == 1
    assert nota_stat.distinct_count == 6


def test_receita_v3_emite_column_stats_json_e_filled_short_rows_sem_mudar_v1_v2(
    tmp_path: Path,
) -> None:
    assert VERSION_3 == 3
    inputs_dir = tmp_path / "in"
    inputs_dir.mkdir()
    csv_path = inputs_dir / "dados.csv"
    csv_path.write_bytes(b"a,b\r\n1\r\n2,3\r\n")
    entry = InputFile(0, csv_path, "dados.csv", csv_path.stat().st_size, "0" * 64)
    valid_path = inputs_dir / "valido.csv"
    valid_path.write_bytes(b"a,b\r\n1,2\r\n")
    valid_entry = InputFile(0, valid_path, "valido.csv", valid_path.stat().st_size, "1" * 64)

    class _NoopProgress:
        def item_done(self, position: int) -> None:
            pass

    out_v1 = tmp_path / "out_v1"
    out_v1.mkdir()
    report_v1 = CsvJanitor().run(
        Params(), [valid_entry], FileSystemOutputDir(out_v1), _NoopProgress()
    )
    [item_v1] = report_v1.items
    assert isinstance(item_v1, ItemOk)
    assert item_v1.details == {}
    assert "filled_short_rows" not in item_v1.counts

    out_v1_short = tmp_path / "out_v1_short"
    out_v1_short.mkdir()
    report_v1_short = CsvJanitor().run(
        Params(), [entry], FileSystemOutputDir(out_v1_short), _NoopProgress()
    )
    assert isinstance(report_v1_short.items[0], ItemRejected)

    out_v3 = tmp_path / "out_v3"
    out_v3.mkdir()
    report_v3 = CsvJanitor(include_column_stats=True).run(
        Params(fill_short_rows=True), [entry], FileSystemOutputDir(out_v3), _NoopProgress()
    )
    [item_v3] = report_v3.items
    assert isinstance(item_v3, ItemOk)
    assert item_v3.counts["filled_short_rows"] == 1
    assert item_v3.counts["records_read"] == (
        item_v3.counts["filtered_out"]
        + item_v3.counts["duplicates_removed"]
        + item_v3.counts["written"]
    )
    assert [w.code for w in item_v3.warnings] == [ItemWarningCode.CSV_SHORT_ROWS_FILLED]
    stats_json = item_v3.details["column_stats_json"]
    assert isinstance(stats_json, str)
    parsed = json.loads(stats_json)
    assert [c["column"] for c in parsed] == ["a", "b"]
    assert parsed[1]["empty_count"] == 1


def test_receita_v3_trunca_column_stats_json_com_teto_seguro(tmp_path: Path) -> None:
    inputs_dir = tmp_path / "in"
    inputs_dir.mkdir()
    header = ",".join(f"col_{i:02d}_" + "h" * 100 for i in range(100))
    row = ",".join(f"val_{i:02d}_" + "v" * 70 for i in range(100))
    rows = "\r\n".join([header] + [row.replace("val_", f"r{r}_") for r in range(6)]) + "\r\n"
    csv_path = inputs_dir / "largo.csv"
    csv_path.write_bytes(rows.encode())
    entry = InputFile(0, csv_path, "largo.csv", csv_path.stat().st_size, "0" * 64)

    class _NoopProgress:
        def item_done(self, position: int) -> None:
            pass

    out_v3 = tmp_path / "out_v3"
    out_v3.mkdir()
    report = CsvJanitor(include_column_stats=True).run(
        Params(), [entry], FileSystemOutputDir(out_v3), _NoopProgress()
    )
    [item] = report.items
    assert isinstance(item, ItemOk)
    raw_json = item.details["column_stats_json"]
    assert isinstance(raw_json, str)
    assert len(raw_json) <= 32 * 1024
    parsed = json.loads(raw_json)
    assert isinstance(parsed, list)
    assert len(parsed) >= 1


def test_sort_by_coluna_fora_de_output_columns_funciona() -> None:
    params = Params(sort_by=(SortKey("ordem", numeric=True),), output_columns=("nome",))

    assert output("ordem,nome\r\n10,Bia\r\n2,Ana\r\n", params) == "nome\r\nAna\r\nBia\r\n"


@pytest.mark.parametrize(
    "raw",
    [
        {"sort_by": [{"column": "a", "direction": "up"}]},
        {"sort_by": [{"column": "a", "numeric": "yes"}]},
        {"rename_columns": ["a"]},
        {"rename_columns": {"a": 1}},
        {"drop_empty_columns": "true"},
        {"fill_short_rows": 1},
        {"deduplicate_normalized": "false"},
    ],
)
def test_params_v3_from_mapping_recusa_tipos_invalidos(raw: dict[str, object]) -> None:
    with pytest.raises(InvalidParametersError):
        params_v3_from_mapping(raw)


def test_catalogo_v3_valida_campos_e_converte_para_params() -> None:
    model = CsvJanitorV3Parameters.model_validate(
        {
            "sort_by": [{"column": "valor", "direction": "desc", "numeric": True}],
            "rename_columns": {"valor": "total"},
            "drop_empty_columns": True,
            "fill_short_rows": True,
            "deduplicate_by": ["id"],
            "deduplicate_normalized": True,
        }
    )

    assert model.to_params() == params_v3_from_mapping(model.model_dump(mode="json"))
    assert SortKeyParameters(column="x").to_sort_key() == SortKey("x")

    with pytest.raises(ValidationError):
        CsvJanitorV3Parameters.model_validate({"deduplicate_normalized": True})
    with pytest.raises(ValidationError):
        CsvJanitorV3Parameters.model_validate({"rename_columns": {"a": "x", "b": "x"}})
    with pytest.raises(ValidationError):
        CsvJanitorV3Parameters.model_validate(
            {"output_columns": ["a", "b"], "rename_columns": {"a": "b"}}
        )
    with pytest.raises(ValidationError):
        CsvJanitorV3Parameters.model_validate({"sort_by": [{"column": "a"}] * 4})
