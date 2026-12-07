"""Limpeza de uma tabela pelo CSV Janitor (docs/GoblinShiftPlan.md, 1.3).

Ordem fixa: ler estrutura → normalizar colunas selecionadas (aparar → colapsar → caixa) →
filtrar → deduplicar → selecionar/ordenar colunas → serializar. Todo campo é texto; nada é
inferido.
"""

import re
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from goblinshift.processing.csv_janitor.limits import Limits
from goblinshift.processing.csv_janitor.params import (
    CaseMode,
    FormulaGuard,
    Params,
    SortDirection,
    SortKey,
)
from goblinshift.processing.csv_janitor.reading import read_table
from goblinshift.processing.csv_janitor.results import (
    ColumnStats,
    ColumnTopValue,
    Counts,
    RejectionCode,
    TableCleaned,
    TableRejected,
    TableRejectionError,
    TableWarning,
    WarningCode,
)
from goblinshift.processing.csv_janitor.writing import serialize_record

# Começos que uma planilha pode interpretar como fórmula, inclusive as formas de largura total
# de = + - @ (U+FF1D, U+FF0B, U+FF0D, U+FF20), escritas por escape para não se confundirem.
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n", "\uff1d", "\uff0b", "\uff0d", "\uff20")
FORMULA_GUARD_PREFIX = "\t"
# Teto de cada nome de coluna citado nos avisos, o mesmo de `runs/formula_cells.py`, que este
# pacote não pode importar (import-linter): sem ele, cabeçalhos longos estouram o relatório.
WARNING_COLUMN_NAME_CHARS = 120
STAT_TOP_VALUES = 5
STAT_VALUE_MAX_CHARS = 80
_ELLIPSIS = "…"
# Marca de UTF-8 que o Excel exige para não abrir a saída como Windows-1252.
UTF8_BOM = "\ufeff".encode()
# Espaço Unicode que não quebre a linha: as quebras de `str.splitlines()` (CR, LF, VT, FF, FS,
# GS, RS, NEL, LS, PS) e o US, separador de registro, ficam dentro do campo.
_INTERNAL_WHITESPACE = re.compile(r"[^\S\r\n\x0b\x0c\x1c-\x1f\x85\u2028\u2029]+")

_CASE: Mapping[CaseMode, Callable[[str], str]] = {
    # Operações Unicode do Python fixado, sem depender do locale do servidor.
    CaseMode.LOWER: str.lower,
    CaseMode.UPPER: str.upper,
}


@dataclass(frozen=True)
class _Record:
    position: int  # índice do registro lógico na entrada, a partir de 1
    fields: tuple[str, ...]


def clean_table(
    data: bytes, params: Params, limits: Limits | None = None
) -> TableCleaned | TableRejected:
    """Limpa uma tabela inteira ou a rejeita inteira; nunca devolve parte dela."""
    try:
        return _clean(data, params, limits or Limits())
    except TableRejectionError as rejection:
        return TableRejected(rejection.code, rejection.reason)


def _clean(data: bytes, params: Params, limits: Limits) -> TableCleaned:
    table = read_table(
        data,
        params.input_delimiter,
        limits,
        params.input_encoding,
        fill_short_rows=params.fill_short_rows,
    )
    column = _index_columns(table.header, params)
    normalize = _normalizer(params, column)
    records = [_Record(n, normalize(fields)) for n, fields in enumerate(table.records, start=1)]
    kept = [
        record
        for record in records
        if all(f.matches(record.fields[column[f.column]]) for f in params.filters)
    ]
    survivors = _deduplicate(
        kept,
        [column[name] for name in params.deduplicate_by],
        normalized=params.deduplicate_normalized,
    )
    ordered = _sort_records(survivors, params.sort_by, column)
    output_header = params.output_columns or table.header
    projection = [column[name] for name in output_header]
    output = [_Record(r.position, tuple(r.fields[i] for i in projection)) for r in ordered]
    output_header, output = _maybe_drop_empty_columns(
        output_header, output, enabled=params.drop_empty_columns
    )
    output_header = _maybe_rename_columns(output_header, params.rename_columns)
    column_stats = _compute_column_stats(output_header, output)
    formula_cells = _count_formula_cells(output_header, output)
    # O nome da coluna também é uma célula da planilha.
    formula_header = tuple(name for name in output_header if looks_like_formula(name))
    if params.formula_guard is FormulaGuard.TAB_PREFIX:
        output_header = tuple(map(_guard, output_header))
        output = [_Record(r.position, tuple(map(_guard, r.fields))) for r in output]
    counts = Counts(
        records_read=len(records),
        filtered_out=len(records) - len(kept),
        duplicates_removed=len(kept) - len(survivors),
        written=len(survivors),
        blank_lines_ignored=table.blank_lines_ignored,
    )
    return TableCleaned(
        content=_serialize(output_header, output, params, limits),
        counts=counts,
        formula_cells=formula_cells,
        formula_header=formula_header,
        warnings=(
            *_short_rows_warnings(table.filled_short_rows_count),
            *_filter_warnings(counts),
            *_formula_warnings(formula_cells, formula_header, params.formula_guard),
        ),
        filled_short_rows_count=table.filled_short_rows_count,
        column_stats=column_stats,
    )


def _index_columns(header: tuple[str, ...], params: Params) -> Mapping[str, int]:
    """Confere todas as referências contra o cabeçalho antes de transformar qualquer registro."""
    column = {name: index for index, name in enumerate(header)}
    missing = [name for name in params.referenced_columns if name not in column]
    if missing:
        raise TableRejectionError(
            RejectionCode.CSV_STRUCTURE_INVALID, f"colunas inexistentes no cabeçalho: {missing}"
        )
    return column


def _normalizer(
    params: Params, column: Mapping[str, int]
) -> Callable[[tuple[str, ...]], tuple[str, ...]]:
    steps: dict[int, list[Callable[[str], str]]] = {}
    for name in params.trim_columns:
        # Só os espaços das pontas (qualquer espaço Unicode); os internos ficam.
        steps.setdefault(column[name], []).append(str.strip)
    for name in params.collapse_whitespace_columns:
        steps.setdefault(column[name], []).append(_collapse_whitespace)
    for rule in params.case_rules:
        steps.setdefault(column[rule.column], []).append(_CASE[rule.mode])

    def normalize(fields: tuple[str, ...]) -> tuple[str, ...]:
        result = list(fields)
        for index, transforms in steps.items():
            for transform in transforms:
                result[index] = transform(result[index])
        return tuple(result)

    return normalize


def _collapse_whitespace(value: str) -> str:
    return _INTERNAL_WHITESPACE.sub(" ", value)


def _deduplicate(
    records: list[_Record], key: Sequence[int], *, normalized: bool = False
) -> list[_Record]:
    """Preserva a primeira ocorrência de cada tupla de valores, na ordem original."""
    if not key:
        return records
    seen: set[tuple[str, ...]] = set()
    survivors = []
    for record in records:
        values = tuple(
            record.fields[i].strip().casefold() if normalized else record.fields[i] for i in key
        )
        if values not in seen:
            seen.add(values)
            survivors.append(record)
    return survivors


def _sort_records(
    records: list[_Record], sort_by: tuple[SortKey, ...], column: Mapping[str, int]
) -> list[_Record]:
    if not sort_by:
        return records
    ordered = list(records)
    for key in reversed(sort_by):
        col = column[key.column]
        reverse = key.direction is SortDirection.DESC
        if key.numeric:
            ordered = _sort_numeric(ordered, col, reverse=reverse)
        else:
            ordered.sort(key=lambda record: record.fields[col], reverse=reverse)
    return ordered


def _sort_numeric(records: list[_Record], col: int, *, reverse: bool) -> list[_Record]:
    valid: list[tuple[Decimal, _Record]] = []
    invalid: list[_Record] = []
    for record in records:
        parsed = _parse_decimal(record.fields[col])
        if parsed is None:
            invalid.append(record)
        else:
            valid.append((parsed, record))
    valid.sort(key=lambda pair: pair[0], reverse=reverse)
    return [record for _, record in valid] + invalid


def _parse_decimal(raw: str) -> Decimal | None:
    stripped = raw.strip()
    if not stripped:
        return None
    try:
        value = Decimal(stripped)
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


def _maybe_drop_empty_columns(
    header: tuple[str, ...], records: list[_Record], *, enabled: bool
) -> tuple[tuple[str, ...], list[_Record]]:
    if not enabled or not records:
        return header, records
    keep = [i for i in range(len(header)) if any(r.fields[i] != "" for r in records)]
    if not keep:
        raise TableRejectionError(
            RejectionCode.CSV_STRUCTURE_INVALID,
            "todas as colunas ficaram vazias após drop_empty_columns",
        )
    return (
        tuple(header[i] for i in keep),
        [_Record(r.position, tuple(r.fields[i] for i in keep)) for r in records],
    )


def _maybe_rename_columns(
    header: tuple[str, ...], rename_columns: Mapping[str, str]
) -> tuple[str, ...]:
    if not rename_columns:
        return header
    renamed = tuple(rename_columns.get(name, name) for name in header)
    if len(set(renamed)) < len(renamed):
        repeated = sorted({name for name in renamed if renamed.count(name) > 1})
        raise TableRejectionError(
            RejectionCode.CSV_STRUCTURE_INVALID,
            f"rename_columns gera cabeçalho repetido: {repeated}",
        )
    return renamed


def _compute_column_stats(header: Sequence[str], records: list[_Record]) -> tuple[ColumnStats, ...]:
    stats: list[ColumnStats] = []
    for index, name in enumerate(header):
        non_empty = Counter(r.fields[index] for r in records if r.fields[index] != "")
        non_empty_count = non_empty.total()
        ranked = sorted(non_empty.items(), key=lambda pair: (-pair[1], pair[0]))[:STAT_TOP_VALUES]
        stats.append(
            ColumnStats(
                column=name,
                non_empty_count=non_empty_count,
                empty_count=len(records) - non_empty_count,
                distinct_count=len(non_empty),
                top_values=tuple(
                    ColumnTopValue(_truncate_stat_value(value), count) for value, count in ranked
                ),
            )
        )
    return tuple(stats)


def _truncate_stat_value(value: str) -> str:
    if len(value) <= STAT_VALUE_MAX_CHARS:
        return value
    return value[: STAT_VALUE_MAX_CHARS - len(_ELLIPSIS)] + _ELLIPSIS


def _count_formula_cells(header: Sequence[str], records: list[_Record]) -> Mapping[str, int]:
    counts = {
        name: sum(looks_like_formula(record.fields[i]) for record in records)
        for i, name in enumerate(header)
    }
    return {name: count for name, count in counts.items() if count}


def looks_like_formula(value: str) -> bool:
    # Planilhas que aparam espaços na importação (LibreOffice com "Trim spaces") avaliam ` =1+1`.
    # Só `lstrip()` apagaria `\t`, `\r` e `\n`, que também são prefixos; por isso as duas checagens.
    return value.startswith(FORMULA_PREFIXES) or value.lstrip().startswith(FORMULA_PREFIXES)


def _guard(value: str) -> str:
    return FORMULA_GUARD_PREFIX + value if looks_like_formula(value) else value


def _serialize(
    header: Sequence[str], records: list[_Record], params: Params, limits: Limits
) -> bytes:
    # O BOM vem antes do cabeçalho já protegido: o prefixo tab fica dentro das aspas, logo após.
    lines = [UTF8_BOM] if params.output_bom else []
    lines.append(_encode(header, "o cabeçalho", params, limits))
    lines += [_encode(r.fields, f"o registro {r.position}", params, limits) for r in records]
    content = b"".join(lines)
    if len(content) > limits.table_bytes:
        raise TableRejectionError(
            RejectionCode.FIELD_LIMIT_EXCEEDED,
            f"na saída, a tabela passa de {limits.table_bytes} bytes",
        )
    return content


def _encode(fields: Sequence[str], position: str, params: Params, limits: Limits) -> bytes:
    """Os limites valem também para a saída: caixa e prefixo podem aumentar o texto (ß → SS)."""
    for column, value in enumerate(fields, start=1):
        size = len(value.encode())
        if size > limits.field_bytes:
            raise TableRejectionError(
                RejectionCode.FIELD_LIMIT_EXCEEDED,
                f"na saída, {position}, campo {column}: {size} bytes; "
                f"o limite é {limits.field_bytes}",
            )
    line = serialize_record(fields, params.output_delimiter).encode()
    if len(line) > limits.record_bytes:
        raise TableRejectionError(
            RejectionCode.FIELD_LIMIT_EXCEEDED,
            f"na saída, {position} passa de {limits.record_bytes} bytes",
        )
    return line


def _short_rows_warnings(filled_count: int) -> tuple[TableWarning, ...]:
    if not filled_count:
        return ()
    return (
        TableWarning(
            WarningCode.SHORT_ROWS_FILLED,
            f"{filled_count} registro(s) curto(s) receberam preenchimento até o cabeçalho",
        ),
    )


def _filter_warnings(counts: Counts) -> tuple[TableWarning, ...]:
    if not counts.records_read or counts.written:
        return ()
    return (
        TableWarning(
            WarningCode.ALL_RECORDS_FILTERED,
            f"os filtros removeram os {counts.records_read} registros; a saída tem só o cabeçalho",
        ),
    )


def _formula_warnings(
    formula_cells: Mapping[str, int], formula_header: Sequence[str], guard: FormulaGuard
) -> tuple[TableWarning, ...]:
    treatment = (
        "receberam o prefixo tab dentro de aspas"
        if guard is FormulaGuard.TAB_PREFIX
        else "foram preservados sem alteração"
    )
    warnings = []
    if formula_header:
        warnings.append(
            TableWarning(
                WarningCode.FORMULA_HEADER,
                f"nomes de coluna que uma planilha pode interpretar como fórmula "
                f"({', '.join(map(_quoted, formula_header))}) {treatment}.",
            )
        )
    if formula_cells:
        per_column = ", ".join(f"{_quoted(name)}: {count}" for name, count in formula_cells.items())
        warnings.append(
            TableWarning(
                WarningCode.FORMULA_CELLS,
                f"valores que uma planilha pode interpretar como fórmula ({per_column}) "
                f"{treatment}. O início com '-' gera muitos falsos positivos (números "
                "negativos). Um CSV válido não é seguro para qualquer planilha.",
            )
        )
    return tuple(warnings)


def _quoted(name: str) -> str:
    return repr(shortened_column_name(name))


def shortened_column_name(name: str) -> str:
    """Nome de coluna como os avisos o citam: no máximo `WARNING_COLUMN_NAME_CHARS` caracteres."""
    if len(name) <= WARNING_COLUMN_NAME_CHARS:
        return name
    if not name.strip():
        # Só espaços continua só espaços: vazio tem rótulo próprio na tela (runs/formula_cells.py).
        return name[:WARNING_COLUMN_NAME_CHARS]
    return name[: WARNING_COLUMN_NAME_CHARS - len(_ELLIPSIS)] + _ELLIPSIS
