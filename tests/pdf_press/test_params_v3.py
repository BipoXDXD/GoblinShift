"""Parâmetros do PDF Press v3: SplitRange, split_ranges e params_v3_from_mapping."""

import pytest

from goblinshift.processing import pdf_press
from goblinshift.processing.pdf_press import (
    MAX_INPUT_PAGES,
    MAX_OUTPUT_DOCUMENTS,
    VERSION,
    VERSION_2,
    VERSION_3,
    Compression,
    InvalidParametersError,
    Operation,
    PageRange,
    Params,
    SplitRange,
    params_from_mapping,
    params_v2_from_mapping,
    params_v3_from_mapping,
)
from goblinshift.processing.pdf_press import limits as pdf_limits
from goblinshift.processing.pdf_press import recipe as pdf_recipe

UPLOAD_A = "4eb3e442-3f30-4d83-8d34-cb18a99a46cb"


def test_version_3_exportada_sem_mudar_v1_e_v2() -> None:
    assert (VERSION, VERSION_2, VERSION_3) == (1, 2, 3)
    assert pdf_limits.VERSION_3 == 3
    assert pdf_recipe.VERSION_3 == 3
    assert pdf_press.VERSION_3 == 3


def test_split_range_fechado_e_aberto_sao_validos() -> None:
    assert SplitRange(1, 3) == SplitRange(first_page=1, last_page=3)
    assert SplitRange(2, None) == SplitRange(first_page=2, last_page=None)
    assert SplitRange(1, MAX_INPUT_PAGES).last_page == MAX_INPUT_PAGES


@pytest.mark.parametrize(
    ("first", "last", "field"),
    [
        (0, 1, "first_page"),
        (-1, 2, "first_page"),
        (MAX_INPUT_PAGES + 1, None, "first_page"),
        (4, 3, "last_page"),
        (1, MAX_INPUT_PAGES + 1, "last_page"),
    ],
)
def test_split_range_invalido_e_recusado(first: int, last: int | None, field: str) -> None:
    with pytest.raises(InvalidParametersError, match=field):
        SplitRange(first, last)


@pytest.mark.parametrize("operation", [Operation.MERGE, Operation.SELECT])
def test_split_ranges_fora_do_split_e_recusado(operation: Operation) -> None:
    kwargs: dict[str, object] = {"split_ranges": (SplitRange(1, 2),)}
    if operation is Operation.SELECT:
        kwargs["select"] = (PageRange.single(UPLOAD_A, 1),)
    with pytest.raises(InvalidParametersError, match="split_ranges"):
        Params(operation=operation, **kwargs)  # type: ignore[arg-type]


def test_split_ranges_vazio_e_recusado() -> None:
    with pytest.raises(InvalidParametersError, match="split_ranges"):
        Params(operation=Operation.SPLIT, split_ranges=())


def test_split_ranges_acima_de_max_output_documents_e_recusado() -> None:
    ranges = (SplitRange(1, 1),) * (MAX_OUTPUT_DOCUMENTS + 1)
    with pytest.raises(InvalidParametersError, match=str(MAX_OUTPUT_DOCUMENTS)):
        Params(operation=Operation.SPLIT, split_ranges=ranges)


def test_split_ranges_no_teto_e_aceito() -> None:
    ranges = (SplitRange(1, 1),) * MAX_OUTPUT_DOCUMENTS
    params = Params(operation=Operation.SPLIT, split_ranges=ranges)
    assert params.split_ranges is not None and len(params.split_ranges) == MAX_OUTPUT_DOCUMENTS


def test_split_ranges_com_pages_per_document_nao_default_e_recusado() -> None:
    with pytest.raises(InvalidParametersError, match="pages_per_document"):
        Params(
            operation=Operation.SPLIT,
            pages_per_document=2,
            split_ranges=(SplitRange(1, 2),),
        )


def test_parsers_v1_e_v2_recusam_split_ranges() -> None:
    raw: dict[str, object] = {
        "operation": "split",
        "split_ranges": [{"first_page": 1, "last_page": 2}],
    }
    with pytest.raises(InvalidParametersError, match="desconhecidas"):
        params_from_mapping(raw)
    with pytest.raises(InvalidParametersError, match="desconhecidas"):
        params_v2_from_mapping(raw)


def test_parser_v3_le_split_ranges_e_opcoes_v2() -> None:
    raw = {
        "operation": "split",
        "pages_per_document": 1,
        "rotation": 90,
        "compression": "lossless",
        "strip_metadata": True,
        "split_ranges": [
            {"first_page": 1, "last_page": 2},
            {"first_page": 3, "last_page": None},
        ],
    }

    assert params_v3_from_mapping(raw) == Params(
        operation=Operation.SPLIT,
        pages_per_document=1,
        select=None,
        rotation=90,
        compression=Compression.LOSSLESS,
        strip_metadata=True,
        split_ranges=(SplitRange(1, 2), SplitRange(3, None)),
    )


def test_parser_v3_vazio_usa_defaults() -> None:
    assert params_v3_from_mapping({}) == Params()


@pytest.mark.parametrize(
    ("raw", "match"),
    [
        ({"unknown": 1}, "desconhecidas"),
        ({"operation": "split", "split_ranges": "1-2"}, "split_ranges"),
        ({"operation": "split", "split_ranges": [1]}, "exatamente"),
        ({"operation": "split", "split_ranges": [{"first_page": 1}]}, "exatamente"),
        (
            {"operation": "split", "split_ranges": [{"first_page": 1, "last_page": 2, "x": 1}]},
            "exatamente",
        ),
        (
            {"operation": "split", "split_ranges": [{"first_page": True, "last_page": 2}]},
            "first_page",
        ),
        (
            {"operation": "split", "split_ranges": [{"first_page": 1, "last_page": "2"}]},
            "last_page",
        ),
    ],
)
def test_parser_v3_recusa_tipos_invalidos(raw: dict[str, object], match: str) -> None:
    with pytest.raises(InvalidParametersError, match=match):
        params_v3_from_mapping(raw)
