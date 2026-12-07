"""Modelo Pydantic do pdf-press v3 no catálogo: split_ranges e compatibilidade com v1/v2."""

import subprocess
import sys
from typing import Any

import pytest
from pydantic import ValidationError

from goblinshift.catalog import CATALOG
from goblinshift.catalog.pdf_press_v3 import PdfPressV3Parameters
from goblinshift.processing.pdf_press import (
    MAX_INPUT_PAGES,
    MAX_OUTPUT_DOCUMENTS,
    Compression,
    Operation,
    Params,
    SplitRange,
    params_v2_from_mapping,
    params_v3_from_mapping,
)

UPLOAD_A = "4eb3e442-3f30-4d83-8d34-cb18a99a46cb"


def errors(raw: object) -> list[tuple[str, ...]]:
    with pytest.raises(ValidationError) as caught:
        PdfPressV3Parameters.model_validate(raw)
    return [tuple(str(part) for part in error["loc"]) for error in caught.value.errors()]


def test_defaults_da_v3_no_catalogo() -> None:
    assert PdfPressV3Parameters.model_validate({}).model_dump(mode="json") == {
        "compression": "none",
        "operation": "merge",
        "pages_per_document": 1,
        "rotation": 0,
        "select": None,
        "split_ranges": None,
        "strip_metadata": True,
    }


@pytest.mark.parametrize(
    "raw_v2",
    [
        {},
        {"operation": "split", "pages_per_document": 3, "rotation": 90},
        {
            "operation": "select",
            "compression": "lossless",
            "select": [{"upload_id": UPLOAD_A, "first_page": 1, "last_page": None}],
        },
    ],
)
def test_parametros_da_v2_valem_na_v3(raw_v2: dict[str, object]) -> None:
    resolved_v2 = CATALOG.resolve("pdf-press", 2, raw_v2)
    model_v3 = PdfPressV3Parameters.model_validate(raw_v2)
    dumped = model_v3.model_dump(mode="json")
    assert params_v3_from_mapping(dumped) == model_v3.to_params()
    assert params_v3_from_mapping(resolved_v2) == params_v2_from_mapping(resolved_v2)


def test_v3_split_ranges_vira_params() -> None:
    model = PdfPressV3Parameters.model_validate(
        {
            "operation": "split",
            "rotation": 270,
            "compression": "lossless",
            "split_ranges": [
                {"first_page": 1, "last_page": 2},
                {"first_page": 3, "last_page": None},
            ],
        }
    )
    assert model.to_params() == Params(
        operation=Operation.SPLIT,
        pages_per_document=1,
        select=None,
        rotation=270,
        compression=Compression.LOSSLESS,
        strip_metadata=True,
        split_ranges=(SplitRange(1, 2), SplitRange(3, None)),
    )


@pytest.mark.parametrize(
    "raw",
    [
        {"operation": "merge", "split_ranges": [{"first_page": 1, "last_page": 2}]},
        {
            "operation": "select",
            "select": [{"upload_id": UPLOAD_A, "first_page": 1, "last_page": 1}],
            "split_ranges": [{"first_page": 1, "last_page": 1}],
        },
        {
            "operation": "split",
            "pages_per_document": 2,
            "split_ranges": [{"first_page": 1, "last_page": 2}],
        },
    ],
)
def test_combinacoes_invalidas_de_split_ranges_sao_recusadas(raw: dict[str, object]) -> None:
    assert errors(raw) == [()]


def test_split_ranges_permite_roundtrip_canonico_com_pages_per_document_default() -> None:
    resolved = CATALOG.resolve(
        "pdf-press", 3, {"operation": "split", "split_ranges": [{"first_page": 1, "last_page": 2}]}
    )
    assert resolved["pages_per_document"] == 1
    assert CATALOG.resolve("pdf-press", 3, resolved) == resolved


@pytest.mark.parametrize(
    ("raw", "location"),
    [
        ({"operation": "split", "split_ranges": []}, ("split_ranges",)),
        (
            {
                "operation": "split",
                "split_ranges": [{"first_page": 1, "last_page": 1}] * (MAX_OUTPUT_DOCUMENTS + 1),
            },
            ("split_ranges",),
        ),
        (
            {"operation": "split", "split_ranges": [{"first_page": 0, "last_page": 1}]},
            ("split_ranges", "0", "first_page"),
        ),
        (
            {
                "operation": "split",
                "split_ranges": [{"first_page": 1, "last_page": MAX_INPUT_PAGES + 1}],
            },
            ("split_ranges", "0", "last_page"),
        ),
        (
            {"operation": "split", "split_ranges": [{"first_page": 4, "last_page": 2}]},
            ("split_ranges", "0"),
        ),
        (
            {"operation": "split", "split_ranges": [{"first_page": 1}]},
            ("split_ranges", "0", "last_page"),
        ),
        (
            {"operation": "split", "split_ranges": [{"first_page": 1, "last_page": 2, "extra": 1}]},
            ("split_ranges", "0", "extra"),
        ),
    ],
)
def test_split_range_invalido_aponta_o_campo(
    raw: dict[str, Any], location: tuple[str, ...]
) -> None:
    assert location in errors(raw)


def test_importar_o_modelo_v3_nao_carrega_pikepdf() -> None:
    code = (
        "import sys, goblinshift.catalog.pdf_press_v3;"
        "sys.exit(1 if any(m == 'pikepdf' or m.startswith('pikepdf.') for m in sys.modules) else 0)"
    )
    result = subprocess.run([sys.executable, "-c", code], check=False)  # noqa: S603 - código fixo
    assert result.returncode == 0
