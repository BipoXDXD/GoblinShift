"""CSV Janitor: limpa tabelas sem alterar seu significado por adivinhação.

Biblioteca pura, só com a biblioteca padrão (docs/GoblinShiftPlan.md, 1.3 e fatia 2 em 3.9).
"""

from goblinshift.processing.csv_janitor.janitor import clean_table
from goblinshift.processing.csv_janitor.limits import Limits
from goblinshift.processing.csv_janitor.params import (
    MAX_COLUMN_CHARS,
    MAX_SORT_KEYS,
    CaseMode,
    CaseRule,
    Delimiter,
    Filter,
    FilterOp,
    FormulaGuard,
    InputEncoding,
    InvalidParametersError,
    Params,
    SortDirection,
    SortKey,
    params_from_mapping,
    params_v2_from_mapping,
    params_v3_from_mapping,
)
from goblinshift.processing.csv_janitor.results import (
    ColumnStats,
    ColumnTopValue,
    Counts,
    RejectionCode,
    TableCleaned,
    TableRejected,
    TableWarning,
    WarningCode,
)

__all__ = [
    "MAX_COLUMN_CHARS",
    "MAX_SORT_KEYS",
    "CaseMode",
    "CaseRule",
    "ColumnStats",
    "ColumnTopValue",
    "Counts",
    "Delimiter",
    "Filter",
    "FilterOp",
    "FormulaGuard",
    "InputEncoding",
    "InvalidParametersError",
    "Limits",
    "Params",
    "RejectionCode",
    "SortDirection",
    "SortKey",
    "TableCleaned",
    "TableRejected",
    "TableWarning",
    "WarningCode",
    "clean_table",
    "params_from_mapping",
    "params_v2_from_mapping",
    "params_v3_from_mapping",
]
