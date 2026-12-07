"""Parâmetros do CSV Janitor (docs/GoblinShiftPlan.md, 1.3).

`Params` nasce válido: as regras que não dependem da tabela (combinações, repetições, número
de filtros) são conferidas na construção. As referências a colunas só podem ser conferidas
contra o cabeçalho de cada tabela, na limpeza.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType

from goblinshift.processing.csv_janitor.limits import Limits

MAX_FILTERS = 5
MAX_SORT_KEYS = 3
MAX_COLUMN_CHARS = 1024
_MAX_COLUMNS = Limits().columns


class InvalidParametersError(ValueError):
    """Configuração recusada antes de ler qualquer tabela."""


class Delimiter(StrEnum):
    COMMA = ","
    SEMICOLON = ";"
    TAB = "\t"


class InputEncoding(StrEnum):
    """Codificação declarada dos arquivos de entrada; a saída é sempre UTF-8."""

    UTF_8 = "utf-8"
    WINDOWS_1252 = "windows-1252"
    LATIN_1 = "latin-1"


class CaseMode(StrEnum):
    LOWER = "lower"
    UPPER = "upper"


class FilterOp(StrEnum):
    EQ = "eq"
    NE = "ne"
    CONTAINS = "contains"
    IS_EMPTY = "is_empty"


class FormulaGuard(StrEnum):
    NONE = "none"
    TAB_PREFIX = "tab_prefix"


class SortDirection(StrEnum):
    """Direção de ordenação explícita por coluna na v3."""

    ASC = "asc"
    DESC = "desc"


@dataclass(frozen=True)
class SortKey:
    """Chave de ordenação em `sort_by`: comparação textual por padrão ou `Decimal` opt-in."""

    column: str
    direction: SortDirection = SortDirection.ASC
    numeric: bool = False

    def __post_init__(self) -> None:
        _validate_column_name(self.column)


@dataclass(frozen=True)
class CaseRule:
    column: str
    mode: CaseMode


@dataclass(frozen=True)
class Filter:
    """Predicado sobre o texto de uma coluna; `value` só não existe em `is_empty`."""

    column: str
    op: FilterOp
    value: str | None = None

    def __post_init__(self) -> None:
        if self.op is FilterOp.IS_EMPTY and self.value is not None:
            raise InvalidParametersError("o filtro is_empty não usa valor")
        if self.op is not FilterOp.IS_EMPTY and self.value is None:
            raise InvalidParametersError("o filtro exige um valor")

    def matches(self, text: str) -> bool:
        match self.op:
            case FilterOp.EQ:
                return text == self.value
            case FilterOp.NE:
                return text != self.value
            case FilterOp.CONTAINS:
                return self.value is not None and self.value in text
            case FilterOp.IS_EMPTY:
                return text == ""


@dataclass(frozen=True)
class Params:
    input_delimiter: Delimiter = Delimiter.COMMA
    output_delimiter: Delimiter = Delimiter.COMMA
    trim_columns: tuple[str, ...] = ()
    case_rules: tuple[CaseRule, ...] = ()
    filters: tuple[Filter, ...] = ()
    deduplicate_by: tuple[str, ...] = ()
    # None preserva todas as colunas na ordem original; tupla vazia é inválida.
    output_columns: tuple[str, ...] | None = None
    formula_guard: FormulaGuard = FormulaGuard.NONE
    input_encoding: InputEncoding = InputEncoding.UTF_8
    output_bom: bool = False
    collapse_whitespace_columns: tuple[str, ...] = ()
    sort_by: tuple[SortKey, ...] = ()
    rename_columns: Mapping[str, str] = field(default_factory=dict)
    drop_empty_columns: bool = False
    fill_short_rows: bool = False
    deduplicate_normalized: bool = False

    def __post_init__(self) -> None:
        _require_distinct("trim_columns", self.trim_columns)
        _require_distinct("collapse_whitespace_columns", self.collapse_whitespace_columns)
        _require_distinct("case_rules", [rule.column for rule in self.case_rules])
        _require_distinct("deduplicate_by", self.deduplicate_by)
        if len(self.filters) > MAX_FILTERS:
            raise InvalidParametersError(f"no máximo {MAX_FILTERS} filtros")
        if self.output_columns is not None:
            if not self.output_columns:
                raise InvalidParametersError("output_columns vazia; omita para manter todas")
            _require_distinct("output_columns", self.output_columns)
        if self.deduplicate_normalized and not self.deduplicate_by:
            raise InvalidParametersError("deduplicate_normalized exige deduplicate_by")
        if len(self.sort_by) > MAX_SORT_KEYS:
            raise InvalidParametersError(f"no máximo {MAX_SORT_KEYS} chaves em sort_by")
        _require_distinct("sort_by", [key.column for key in self.sort_by])
        _validate_rename_columns(self.rename_columns, self.output_columns)
        object.__setattr__(self, "rename_columns", MappingProxyType(dict(self.rename_columns)))
        if "" in self.referenced_columns:
            raise InvalidParametersError("nome de coluna vazio")

    @property
    def referenced_columns(self) -> tuple[str, ...]:
        """Colunas citadas pela configuração, sem repetição, na ordem em que aparecem."""
        referenced = [
            *self.trim_columns,
            *self.collapse_whitespace_columns,
            *(rule.column for rule in self.case_rules),
            *(f.column for f in self.filters),
            *self.deduplicate_by,
            *(self.output_columns or ()),
            *(key.column for key in self.sort_by),
            *self.rename_columns.keys(),
        ]
        return tuple(dict.fromkeys(referenced))


def _validate_column_name(name: str) -> None:
    if not name:
        raise InvalidParametersError("nome de coluna vazio")
    if len(name) > MAX_COLUMN_CHARS:
        raise InvalidParametersError(f"nome de coluna passa de {MAX_COLUMN_CHARS} caracteres")


def _validate_rename_columns(
    rename_columns: Mapping[str, str], output_columns: tuple[str, ...] | None
) -> None:
    if len(rename_columns) > _MAX_COLUMNS:
        raise InvalidParametersError(f"rename_columns passa de {_MAX_COLUMNS} colunas")
    for source, target in rename_columns.items():
        _validate_column_name(source)
        _validate_column_name(target)
    if len(set(rename_columns.values())) < len(rename_columns):
        raise InvalidParametersError("rename_columns repete novos nomes")
    if output_columns is not None:
        projected = [rename_columns.get(column, column) for column in output_columns]
        if len(set(projected)) < len(projected):
            raise InvalidParametersError("rename_columns gera colisão no cabeçalho de saída")


def _require_distinct(option: str, columns: Sequence[str]) -> None:
    if len(set(columns)) < len(columns):
        raise InvalidParametersError(f"{option} repete colunas")


_KNOWN_OPTIONS = frozenset(
    {
        "input_delimiter",
        "output_delimiter",
        "trim_columns",
        "case_rules",
        "filters",
        "deduplicate_by",
        "output_columns",
        "formula_guard",
    }
)
# A v2 aceita tudo da v1 e mais estas; a v1 continua recusando-as (versão congelada, 1.6).
_KNOWN_OPTIONS_V2 = _KNOWN_OPTIONS | {
    "input_encoding",
    "output_bom",
    "collapse_whitespace_columns",
}
_KNOWN_OPTIONS_V3 = _KNOWN_OPTIONS_V2 | {
    "sort_by",
    "rename_columns",
    "drop_empty_columns",
    "fill_short_rows",
    "deduplicate_normalized",
}


def params_from_mapping(raw: Mapping[str, object]) -> Params:
    """Configuração da v1 decodificada de JSON; recusa campos desconhecidos e tipos errados."""
    return _build(raw, _KNOWN_OPTIONS)


def params_v2_from_mapping(raw: Mapping[str, object]) -> Params:
    """Configuração da v2: a da v1 mais codificação de entrada, BOM na saída e colapso."""
    return _build(raw, _KNOWN_OPTIONS_V2)


def params_v3_from_mapping(raw: Mapping[str, object]) -> Params:
    """Configuração da v3: a da v2 mais ordenação, renomeação, limpeza estrutural e dedup."""
    return _build(raw, _KNOWN_OPTIONS_V3)


def _build(raw: Mapping[str, object], known: frozenset[str]) -> Params:
    if not set(raw) <= known:
        raise InvalidParametersError("opções desconhecidas")
    output_columns = raw.get("output_columns")
    return Params(
        input_delimiter=_enum(Delimiter, raw.get("input_delimiter", ","), "input_delimiter"),
        output_delimiter=_enum(Delimiter, raw.get("output_delimiter", ","), "output_delimiter"),
        trim_columns=_strings(raw.get("trim_columns", []), "trim_columns"),
        case_rules=tuple(
            _case_rule(item) for item in _objects(raw.get("case_rules", []), "case_rules")
        ),
        filters=tuple(_filter(item) for item in _objects(raw.get("filters", []), "filters")),
        deduplicate_by=_strings(raw.get("deduplicate_by", []), "deduplicate_by"),
        output_columns=None
        if output_columns is None
        else _strings(output_columns, "output_columns"),
        formula_guard=_enum(FormulaGuard, raw.get("formula_guard", "none"), "formula_guard"),
        input_encoding=_enum(InputEncoding, raw.get("input_encoding", "utf-8"), "input_encoding"),
        output_bom=_bool(raw.get("output_bom", False), "output_bom"),
        collapse_whitespace_columns=_strings(
            raw.get("collapse_whitespace_columns", []), "collapse_whitespace_columns"
        ),
        sort_by=tuple(_sort_key(item) for item in _objects(raw.get("sort_by", []), "sort_by")),
        rename_columns=_rename_columns(raw.get("rename_columns", {})),
        drop_empty_columns=_bool(raw.get("drop_empty_columns", False), "drop_empty_columns"),
        fill_short_rows=_bool(raw.get("fill_short_rows", False), "fill_short_rows"),
        deduplicate_normalized=_bool(
            raw.get("deduplicate_normalized", False), "deduplicate_normalized"
        ),
    )


def _sort_key(raw: Mapping[str, object]) -> SortKey:
    _require_keys(raw, required={"column"}, optional={"direction", "numeric"}, option="sort_by")
    return SortKey(
        column=_string(raw["column"], "sort_by.column"),
        direction=_enum(
            SortDirection, raw.get("direction", SortDirection.ASC.value), "sort_by.direction"
        ),
        numeric=_bool(raw.get("numeric", False), "sort_by.numeric"),
    )


def _rename_columns(raw: object) -> dict[str, str]:
    if not isinstance(raw, dict):
        raise InvalidParametersError("rename_columns deve ser um objeto")
    renamed: dict[str, str] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise InvalidParametersError("rename_columns deve mapear texto para texto")
        renamed[key] = value
    return renamed


def _case_rule(raw: Mapping[str, object]) -> CaseRule:
    _require_keys(raw, required={"column", "mode"}, optional=set(), option="case_rules")
    return CaseRule(
        column=_string(raw["column"], "case_rules.column"),
        mode=_enum(CaseMode, raw["mode"], "case_rules.mode"),
    )


def _filter(raw: Mapping[str, object]) -> Filter:
    _require_keys(raw, required={"column", "op"}, optional={"value"}, option="filters")
    value = raw.get("value")
    return Filter(
        column=_string(raw["column"], "filters.column"),
        op=_enum(FilterOp, raw["op"], "filters.op"),
        value=None if value is None else _string(value, "filters.value"),
    )


def _require_keys(
    raw: Mapping[str, object], *, required: set[str], optional: set[str], option: str
) -> None:
    if not required <= set(raw) <= required | optional:
        raise InvalidParametersError(f"{option}: chaves faltando ou desconhecidas")


def _enum[E: StrEnum](kind: type[E], raw: object, option: str) -> E:
    try:
        return kind(_string(raw, option))
    except ValueError:
        allowed = [member.value for member in kind]
        raise InvalidParametersError(f"{option} deve ser um de {allowed}") from None


def _string(raw: object, option: str) -> str:
    if not isinstance(raw, str):
        raise InvalidParametersError(f"{option} deve ser texto")
    return raw


def _bool(raw: object, option: str) -> bool:
    if not isinstance(raw, bool):
        raise InvalidParametersError(f"{option} deve ser verdadeiro ou falso")
    return raw


def _strings(raw: object, option: str) -> tuple[str, ...]:
    if not isinstance(raw, list):
        raise InvalidParametersError(f"{option} deve ser uma lista de textos")
    return tuple(_string(item, option) for item in raw)


def _objects(raw: object, option: str) -> list[Mapping[str, object]]:
    if not isinstance(raw, list) or not all(isinstance(item, dict) for item in raw):
        raise InvalidParametersError(f"{option} deve ser uma lista de objetos")
    return raw
