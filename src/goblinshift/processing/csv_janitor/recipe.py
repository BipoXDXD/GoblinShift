"""Receita csv-janitor: `clean_table` sobre o contrato de 3.2, a mesma classe em toda versão.

Cada tabela aceita vira um CSV com nome derivado do original; cada tabela recusada vira
`ItemRejected` com o código da biblioteca. Rejeitar todas não é falha da receita: o relatório
completo volta ao executor, e o worker decide `failed` com `NO_VALID_OUTPUTS` na publicação
(docs/GoblinShiftPlan.md, 3.5), sem perder o motivo de cada rejeição.
"""

import json
from collections.abc import Sequence
from dataclasses import asdict
from typing import assert_never

from goblinshift.processing.csv_janitor.janitor import clean_table, shortened_column_name
from goblinshift.processing.csv_janitor.limits import Limits
from goblinshift.processing.csv_janitor.params import Params
from goblinshift.processing.csv_janitor.preview import table_preview
from goblinshift.processing.csv_janitor.results import (
    ColumnStats,
    TableCleaned,
    TableRejected,
    TableWarning,
    WarningCode,
)
from goblinshift.processing.names import safe_stem
from goblinshift.processing.previews import PendingPreview, process_each, report_with_previews
from goblinshift.processing.recipe import (
    DetailValue,
    InputFile,
    ItemOk,
    ItemRejected,
    OutputDir,
    OutputRole,
    Progress,
    Report,
    ReportWarning,
    require_max_inputs,
)

RECIPE_ID = "csv-janitor"
VERSION = 1
VERSION_2 = 2
VERSION_3 = 3
MAX_TABLES = 5
OUTPUT_EXTENSION = ".csv"
FALLBACK_STEM = "tabela"
MAX_COLUMN_STATS_JSON_BYTES = 32 * 1024


class CsvJanitor:
    def __init__(
        self,
        limits: Limits | None = None,
        max_tables: int = MAX_TABLES,
        *,
        include_column_stats: bool = False,
    ) -> None:
        self._limits = limits or Limits()
        self._max_tables = max_tables
        self._include_column_stats = include_column_stats

    def run(
        self, params: Params, inputs: Sequence[InputFile], out: OutputDir, progress: Progress
    ) -> Report:
        require_max_inputs(inputs, self._max_tables, "tabelas")
        processed = process_each(
            inputs, lambda table, pending: self._clean_one(table, params, out, pending), progress
        )
        return report_with_previews(processed, out)

    def _clean_one(
        self, table: InputFile, params: Params, out: OutputDir, pending: list[PendingPreview]
    ) -> ItemOk | ItemRejected:
        with table.path.open("rb") as source:
            # Um byte além do limite basta para a biblioteca rejeitar a tabela pelo tamanho.
            data = source.read(self._limits.table_bytes + 1)
        match clean_table(data, params, self._limits):
            case TableCleaned() as cleaned:
                output = out.create(
                    output_name(table.original_name), OutputRole.CONTENT, table.position
                )
                with output.stream as stream:
                    stream.write(cleaned.content)
                sample = table_preview(cleaned.content, params.output_delimiter, self._limits)
                if sample is not None:
                    pending.append(PendingPreview(table.position, output.name, output.name, sample))
                counts = asdict(cleaned.counts)
                if params.fill_short_rows or cleaned.filled_short_rows_count > 0:
                    counts["filled_short_rows"] = cleaned.filled_short_rows_count
                details: dict[str, DetailValue] = {}
                if self._include_column_stats:
                    details["column_stats_json"] = _serialize_column_stats(cleaned.column_stats)
                return ItemOk(
                    position=table.position,
                    outputs=(output.name,),
                    warnings=tuple(_report_warning(w, cleaned) for w in cleaned.warnings),
                    counts=counts,
                    details=details,
                )
            case TableRejected() as rejected:
                return ItemRejected(table.position, rejected.code, rejected.reason)
            case unreachable:
                assert_never(unreachable)


def _report_warning(warning: TableWarning, cleaned: TableCleaned) -> ReportWarning:
    columns = (
        tuple((shortened_column_name(name), count) for name, count in cleaned.formula_cells.items())
        if warning.code is WarningCode.FORMULA_CELLS
        else ()
    )
    return ReportWarning(warning.code, warning.detail, columns)


def _serialize_column_stats(stats: tuple[ColumnStats, ...]) -> str:
    # Constrói o JSON de forma incremental dentro do teto exato de bytes UTF-8 (O(n)).
    parts: list[str] = []
    # 2 bytes para `[` e `]`
    used_bytes = 2
    for stat in stats:
        entry = {
            "column": shortened_column_name(stat.column),
            "non_empty_count": stat.non_empty_count,
            "empty_count": stat.empty_count,
            "distinct_count": stat.distinct_count,
            "top_values": [
                {"value": top.value, "count": top.count} for top in stat.top_values
            ],
        }
        serialized = json.dumps(entry, ensure_ascii=False, separators=(",", ":"))
        item_bytes = len(serialized.encode("utf-8")) + (1 if parts else 0)
        if used_bytes + item_bytes > MAX_COLUMN_STATS_JSON_BYTES:
            break
        parts.append(serialized)
        used_bytes += item_bytes
    return f"[{','.join(parts)}]"


def output_name(original_name: str) -> str:
    """Radical seguro do nome original (`names.safe_stem`) com `.csv`."""
    return safe_stem(original_name, FALLBACK_STEM) + OUTPUT_EXTENSION
