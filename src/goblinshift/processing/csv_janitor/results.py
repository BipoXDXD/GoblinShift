"""O que a limpeza de uma tabela devolve: a tabela limpa ou a rejeição dela inteira."""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum


class RejectionCode(StrEnum):
    """Códigos do catálogo (docs/GoblinShiftPlan.md, 1.6) usados pelo CSV Janitor."""

    # Arquivo que não é UTF-8.
    UNSUPPORTED_FORMAT = "UNSUPPORTED_FORMAT"
    # Aspas ambíguas, número irregular de campos, cabeçalho inválido, coluna inexistente.
    CSV_STRUCTURE_INVALID = "CSV_STRUCTURE_INVALID"
    # Qualquer limite de 1.7, na entrada ou na saída: tabela, registros, colunas, registro, campo.
    FIELD_LIMIT_EXCEEDED = "FIELD_LIMIT_EXCEEDED"


class TableRejectionError(Exception):
    """Interrompe a limpeza; `clean_table` a converte em `TableRejected`."""

    def __init__(self, code: RejectionCode, reason: str) -> None:
        super().__init__(f"{code}: {reason}")
        self.code = code
        self.reason = reason


@dataclass(frozen=True)
class TableRejected:
    code: RejectionCode
    reason: str


@dataclass(frozen=True)
class Counts:
    """Contagens de registros lógicos; cabeçalho e linhas vazias ignoradas ficam fora delas.

    Fecha sempre: `records_read == filtered_out + duplicates_removed + written`.
    """

    records_read: int
    filtered_out: int
    duplicates_removed: int
    written: int
    blank_lines_ignored: int


class WarningCode(StrEnum):
    ALL_RECORDS_FILTERED = "CSV_ALL_RECORDS_FILTERED"
    FORMULA_CELLS = "CSV_FORMULA_CELLS"
    FORMULA_HEADER = "CSV_FORMULA_HEADER"
    SHORT_ROWS_FILLED = "CSV_SHORT_ROWS_FILLED"


@dataclass(frozen=True)
class TableWarning:
    code: WarningCode
    detail: str


@dataclass(frozen=True)
class ColumnTopValue:
    """Um dos valores mais frequentes da coluna de saída, já truncado com segurança."""

    value: str
    count: int


@dataclass(frozen=True)
class ColumnStats:
    """Estatísticas descritivas de uma coluna de saída da v3."""

    column: str
    non_empty_count: int
    empty_count: int
    distinct_count: int
    top_values: tuple[ColumnTopValue, ...]


@dataclass(frozen=True)
class TableCleaned:
    content: bytes
    counts: Counts
    # Células de saída que uma planilha pode interpretar como fórmula, por coluna de saída.
    formula_cells: Mapping[str, int]
    # Colunas de saída cujo nome uma planilha pode interpretar como fórmula, sem o prefixo.
    formula_header: tuple[str, ...]
    warnings: tuple[TableWarning, ...]
    filled_short_rows_count: int = 0
    column_stats: tuple[ColumnStats, ...] = ()
