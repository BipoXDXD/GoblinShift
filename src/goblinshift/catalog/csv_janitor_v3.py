"""Parâmetros do csv-janitor v3 como modelo Pydantic estrito (ADR 077).

Adiciona ordenação por até 3 chaves (`sort_by`), renomeação de colunas (`rename_columns`),
remoção de colunas vazias (`drop_empty_columns`), preenchimento opt-in de linhas curtas
(`fill_short_rows`) e deduplicação normalizada (`deduplicate_normalized`), preservando os modelos
congelados de v1 e v2.
"""

from dataclasses import replace
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, Strict, field_validator

from goblinshift.catalog.csv_janitor_v1 import (
    MAX_COLUMNS,
    ColumnName,
    check_library_rules,
)
from goblinshift.catalog.csv_janitor_v2 import CsvJanitorV2Parameters
from goblinshift.processing.csv_janitor import (
    MAX_SORT_KEYS,
    Params,
    SortDirection,
    SortKey,
)

_STRICT = ConfigDict(extra="forbid", strict=True, frozen=True)


class SortKeyParameters(BaseModel):
    model_config = _STRICT

    column: ColumnName
    direction: Annotated[SortDirection, Strict(False)] = SortDirection.ASC
    numeric: bool = False

    def to_sort_key(self) -> SortKey:
        return SortKey(self.column, self.direction, self.numeric)


class CsvJanitorV3Parameters(CsvJanitorV2Parameters):
    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, title="CsvJanitorV3Parameters"
    )

    sort_by: list[SortKeyParameters] = Field(default_factory=list, max_length=MAX_SORT_KEYS)
    rename_columns: dict[ColumnName, ColumnName] = Field(
        default_factory=dict, max_length=MAX_COLUMNS
    )
    drop_empty_columns: bool = False
    fill_short_rows: bool = False
    deduplicate_normalized: bool = False

    @field_validator("sort_by")
    @classmethod
    def _sort_by_rules(cls, sort_by: list[SortKeyParameters]) -> list[SortKeyParameters]:
        check_library_rules(lambda: Params(sort_by=tuple(key.to_sort_key() for key in sort_by)))
        return sort_by

    @field_validator("rename_columns")
    @classmethod
    def _rename_columns_rules(cls, rename_columns: dict[str, str]) -> dict[str, str]:
        check_library_rules(lambda: Params(rename_columns=rename_columns))
        return rename_columns

    def to_params(self) -> Params:
        return replace(
            super().to_params(),
            sort_by=tuple(key.to_sort_key() for key in self.sort_by),
            rename_columns=dict(self.rename_columns),
            drop_empty_columns=self.drop_empty_columns,
            fill_short_rows=self.fill_short_rows,
            deduplicate_normalized=self.deduplicate_normalized,
        )
