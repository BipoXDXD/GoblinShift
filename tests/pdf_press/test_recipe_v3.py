"""Receita pdf-press v3 de ponta a ponta: split_ranges com rotação, compressão e page-map.json."""

import io
import json

import pikepdf

from goblinshift.processing.pdf_press import (
    Compression,
    Operation,
    Params,
    SplitRange,
    params_v3_from_mapping,
)
from goblinshift.processing.recipe import ItemOk
from tests.pdf_press import samples
from tests.pdf_press.conftest import Workspace


def test_v3_split_ranges_executa_ponta_a_ponta_com_rotacao_e_page_map(work: Workspace) -> None:
    work.add("a.pdf", samples.document("a", pages=4, compress=False))
    work.add("b.pdf", samples.document("b", pages=3, compress=False))
    params = params_v3_from_mapping(
        {
            "operation": "split",
            "rotation": 90,
            "compression": "lossless",
            "strip_metadata": True,
            "split_ranges": [
                {"first_page": 1, "last_page": 2},
                {"first_page": 3, "last_page": None},
            ],
        }
    )

    report = work.run(params)

    assert report.details["operation"] == "split"
    assert report.details["documents"] == 4
    assert report.details["output_pages"] == 7
    assert report.details["compression"] == Compression.LOSSLESS.value

    item_a, item_b = report.items
    assert isinstance(item_a, ItemOk) and isinstance(item_b, ItemOk)
    assert item_a.outputs[0] == "page-map.json"
    assert len(item_a.outputs) == 3  # page-map.json + 2 intervalos
    assert len(item_b.outputs) == 2
    assert item_a.counts["pages"] == 4
    assert item_a.counts["output_pages"] == 4
    assert item_b.counts["pages"] == 3
    assert item_b.counts["output_pages"] == 3

    a_r1, a_r2 = item_a.outputs[1], item_a.outputs[2]
    b_r1, b_r2 = item_b.outputs[0], item_b.outputs[1]
    assert samples.markers(work.read(a_r1)) == ["a:1", "a:2"]
    assert samples.markers(work.read(a_r2)) == ["a:3", "a:4"]
    assert samples.markers(work.read(b_r1)) == ["b:1", "b:2"]
    assert samples.markers(work.read(b_r2)) == ["b:3"]

    with pikepdf.open(io.BytesIO(work.read(a_r1))) as pdf:
        assert [int(page.obj.Rotate) for page in pdf.pages] == [90, 90]

    page_map = json.loads(work.read("page-map.json").decode())
    assert page_map["operation"] == "split"
    assert [doc["path"] for doc in page_map["documents"]] == [a_r1, a_r2, b_r1, b_r2]
    assert page_map["documents"][0]["pages"] == [
        {"input_position": 0, "page_number": 1, "rotation": 90},
        {"input_position": 0, "page_number": 2, "rotation": 90},
    ]


def test_v3_split_ranges_subconjunto_conta_apenas_paginas_emitidas(work: Workspace) -> None:
    work.add("a.pdf", samples.document("a", pages=5))
    params = Params(
        operation=Operation.SPLIT,
        split_ranges=(SplitRange(2, 3), SplitRange(2, 2)),
    )

    report = work.run(params)

    (item,) = report.items
    assert isinstance(item, ItemOk)
    assert item.counts == {"pages": 5, "output_pages": 3}
    assert report.details == {"operation": "split", "documents": 2, "output_pages": 3}
