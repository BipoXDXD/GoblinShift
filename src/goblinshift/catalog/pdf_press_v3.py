"""Parâmetros do pdf-press v3 como modelo Pydantic estrito (ADR 077).

Superconjunto da v2: acrescenta `split_ranges` na operação `split` (mutuamente exclusivo com
`pages_per_document` explícito), preservando rotação, compressão sem perdas e `strip_metadata`.
"""

from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, Strict, model_validator

from goblinshift.catalog.pdf_press_common import PageNumber
from goblinshift.catalog.pdf_press_v2 import PageRangeParameters, Rotation, _check
from goblinshift.processing.pdf_press import (
    DEFAULT_PAGES_PER_DOCUMENT,
    MAX_OUTPUT_DOCUMENTS,
    MAX_OUTPUT_PAGES,
    Compression,
    Operation,
    Params,
    SplitRange,
)

_STRICT = ConfigDict(extra="forbid", strict=True, frozen=True)
_ROTATING_OPERATIONS = frozenset({Operation.MERGE, Operation.SPLIT})


class SplitRangeParameters(BaseModel):
    """Intervalo inclusivo `first_page`..`last_page` aplicado a cada documento no `split`."""

    model_config = _STRICT

    first_page: PageNumber
    # Obrigatório, mesmo nulo: "até o fim" é sempre explícito.
    last_page: PageNumber | None

    @model_validator(mode="after")
    def _library_rules(self) -> Self:
        _check(self.to_range)
        return self

    def to_range(self) -> SplitRange:
        return SplitRange(self.first_page, self.last_page)


class PdfPressV3Parameters(BaseModel):
    model_config = _STRICT

    operation: Annotated[Operation, Strict(False)] = Operation.MERGE
    # Só no split sem `split_ranges`: 1 separa página a página; N, em grupos de N.
    pages_per_document: PageNumber = DEFAULT_PAGES_PER_DOCUMENT
    # Só no select, obrigatório: a ordem da lista é a ordem do PDF; repetições são preservadas.
    select: list[PageRangeParameters] | None = Field(
        default=None, min_length=1, max_length=MAX_OUTPUT_PAGES
    )
    # Só no split: intervalos livres aplicados a cada documento.
    split_ranges: list[SplitRangeParameters] | None = Field(
        default=None, min_length=1, max_length=MAX_OUTPUT_DOCUMENTS
    )
    # Só em merge e split; no select, cada intervalo tem a sua.
    rotation: Rotation = 0
    compression: Annotated[Compression, Strict(False)] = Compression.NONE
    strip_metadata: bool = True

    @model_validator(mode="after")
    def _combination_rules(self) -> Self:
        if "pages_per_document" in self.model_fields_set and self.operation is not Operation.SPLIT:
            raise ValueError("pages_per_document só se aplica à operação split")
        if self.split_ranges is not None and self.operation is not Operation.SPLIT:
            raise ValueError("split_ranges só se aplica à operação split")
        if self.split_ranges is not None and self.pages_per_document != DEFAULT_PAGES_PER_DOCUMENT:
            raise ValueError("pages_per_document e split_ranges são mutuamente exclusivos")
        if "rotation" in self.model_fields_set and self.operation not in _ROTATING_OPERATIONS:
            raise ValueError("rotation só se aplica a merge e split")
        _check(self.to_params)
        return self

    def to_params(self) -> Params:
        select = None if self.select is None else tuple(item.to_range() for item in self.select)
        split_ranges = (
            None
            if self.split_ranges is None
            else tuple(item.to_range() for item in self.split_ranges)
        )
        return Params(
            self.operation,
            self.pages_per_document,
            select,
            self.rotation,
            self.compression,
            self.strip_metadata,
            split_ranges,
        )
