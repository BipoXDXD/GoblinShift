"""Planejamento de composição para split_ranges no PDF Press v3."""

import pytest

from goblinshift.processing.pdf_press import Limits, Operation, Params, SplitRange
from goblinshift.processing.pdf_press.composition import (
    InputDocument,
    SourcePage,
    plan_documents,
)
from goblinshift.processing.recipe import FailureCode, RecipeFailure


def doc(position: int, name: str, pages: int) -> InputDocument:
    return InputDocument(position, name, None, pages)


def test_split_ranges_gera_um_documento_por_entrada_e_intervalo_sem_colisao() -> None:
    params = Params(
        operation=Operation.SPLIT,
        rotation=90,
        split_ranges=(SplitRange(1, 2), SplitRange(1, 2), SplitRange(3, None)),
    )
    inputs = [doc(0, "a.pdf", 4), doc(1, "b.pdf", 5)]

    plan = plan_documents(params, inputs, Limits())

    assert len(plan) == 6
    names = [item.logical_name for item in plan]
    assert len(set(names)) == 6
    assert [item.source_position for item in plan] == [0, 0, 0, 1, 1, 1]
    assert plan[0].pages == (SourcePage(0, 1, 90), SourcePage(0, 2, 90))
    assert plan[1].pages == (SourcePage(0, 1, 90), SourcePage(0, 2, 90))
    assert plan[2].pages == (SourcePage(0, 3, 90), SourcePage(0, 4, 90))
    assert plan[5].pages == (SourcePage(1, 3, 90), SourcePage(1, 4, 90), SourcePage(1, 5, 90))


def test_split_ranges_de_pagina_unica() -> None:
    params = Params(operation=Operation.SPLIT, split_ranges=(SplitRange(2, 2),))
    plan = plan_documents(params, [doc(0, "relatorio.pdf", 3)], Limits())
    assert len(plan) == 1
    assert plan[0].pages == (SourcePage(0, 2, 0),)
    assert plan[0].logical_name.endswith(".pdf")


@pytest.mark.parametrize(
    "ranges",
    [
        (SplitRange(4, None),),
        (SplitRange(1, 4),),
        (SplitRange(1, 2), SplitRange(3, 5)),
    ],
)
def test_split_ranges_com_pagina_inexistente_falha(ranges: tuple[SplitRange, ...]) -> None:
    params = Params(operation=Operation.SPLIT, split_ranges=ranges)
    with pytest.raises(RecipeFailure) as caught:
        plan_documents(params, [doc(0, "curto.pdf", 3)], Limits())
    assert caught.value.code is FailureCode.PDF_PAGE_NOT_FOUND


def test_split_ranges_impoe_limite_de_documentos() -> None:
    params = Params(
        operation=Operation.SPLIT,
        split_ranges=(SplitRange(1, 1), SplitRange(2, 2)),
    )
    with pytest.raises(RecipeFailure) as caught:
        plan_documents(
            params, [doc(0, "a.pdf", 2), doc(1, "b.pdf", 2)], Limits(max_output_documents=3)
        )
    assert caught.value.code is FailureCode.OUTPUT_LIMIT_EXCEEDED


def test_split_ranges_impoe_limite_de_paginas_de_saida() -> None:
    params = Params(
        operation=Operation.SPLIT,
        split_ranges=(SplitRange(1, 3), SplitRange(1, 3)),
    )
    with pytest.raises(RecipeFailure) as caught:
        plan_documents(params, [doc(0, "a.pdf", 3)], Limits(max_output_pages=5))
    assert caught.value.code is FailureCode.OUTPUT_LIMIT_EXCEEDED
