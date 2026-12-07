"""Parâmetros do Downloads Detox (docs/GoblinShiftPlan.md, 1.4).

`Params` nasce válido. A recusa de `name_prefix` explícito com `name_mode: preserve`
(ambiguidade A13) só cabe ao catálogo, que sabe o que o cliente enviou: aqui chegam os
parâmetros já resolvidos, com o default de `name_prefix` sempre presente.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from goblinshift.processing.names import has_unsafe_char

MAX_NAME_PREFIX_CHARS = 40
MAX_NAME_TEMPLATE_CHARS = 80
DEFAULT_NAME_PREFIX = "file"
_SEPARATORS = ("/", "\\")
_PLACEHOLDER_PATTERN = re.compile(r"\{([^{}]*)\}")
_ALLOWED_PLACEHOLDERS = frozenset({"index", "name", "kind"})


class InvalidParametersError(ValueError):
    """Configuração recusada antes de ler qualquer arquivo."""


class GroupBy(StrEnum):
    KIND = "kind"
    NONE = "none"


class NameMode(StrEnum):
    PRESERVE = "preserve"
    INDEXED = "indexed"


class NameCase(StrEnum):
    """Normalização de caixa/slug do nome de saída na v3."""

    PRESERVE = "preserve"
    SLUG = "slug"


@dataclass(frozen=True)
class Params:
    deduplicate: bool = True
    group_by: GroupBy = GroupBy.KIND
    name_mode: NameMode = NameMode.PRESERVE
    # Usado só em `indexed`; vira o início de um componente de caminho (`file-001.png`).
    name_prefix: str = DEFAULT_NAME_PREFIX
    name_case: NameCase = NameCase.PRESERVE
    name_template: str | None = None

    def __post_init__(self) -> None:
        _validate_name_prefix(self.name_prefix)
        if self.name_template is not None:
            _validate_name_template(self.name_template)
            if self.name_mode is NameMode.INDEXED:
                raise InvalidParametersError(
                    "name_template não pode ser usado com name_mode indexed"
                )


def _validate_name_prefix(prefix: str) -> None:
    if not prefix:
        raise InvalidParametersError("name_prefix vazio")
    if len(prefix) > MAX_NAME_PREFIX_CHARS:
        raise InvalidParametersError(f"name_prefix passa de {MAX_NAME_PREFIX_CHARS} caracteres")
    if any(separator in prefix for separator in _SEPARATORS):
        raise InvalidParametersError("name_prefix não pode ter separador de caminho")
    if has_unsafe_char(prefix):
        raise InvalidParametersError(
            "name_prefix não pode ter caractere de controle nem de formato invisível"
        )
    if prefix.startswith("."):
        # Geraria arquivo oculto (A18).
        raise InvalidParametersError("name_prefix não pode começar com ponto")


def _validate_name_template(template: str) -> None:
    if not template:
        raise InvalidParametersError("name_template vazio")
    if len(template) > MAX_NAME_TEMPLATE_CHARS:
        raise InvalidParametersError(
            f"name_template passa de {MAX_NAME_TEMPLATE_CHARS} caracteres"
        )
    if any(separator in template for separator in _SEPARATORS):
        raise InvalidParametersError("name_template não pode ter separador de caminho")
    if ".." in template:
        raise InvalidParametersError("name_template não pode conter '..'")
    if has_unsafe_char(template):
        raise InvalidParametersError(
            "name_template não pode ter caractere de controle nem de formato invisível"
        )
    if template.startswith("."):
        raise InvalidParametersError("name_template não pode começar com ponto")
    unknown = [
        match.group(1)
        for match in _PLACEHOLDER_PATTERN.finditer(template)
        if match.group(1) not in _ALLOWED_PLACEHOLDERS
    ]
    if unknown:
        raise InvalidParametersError(f"placeholders desconhecidos em name_template: {unknown}")
    remainder = _PLACEHOLDER_PATTERN.sub("", template)
    if "{" in remainder or "}" in remainder:
        raise InvalidParametersError("name_template contém chaves inválidas")


_KNOWN_OPTIONS = frozenset({"deduplicate", "group_by", "name_mode", "name_prefix"})
_KNOWN_OPTIONS_V3 = _KNOWN_OPTIONS | {"name_case", "name_template"}


def params_from_mapping(raw: Mapping[str, object]) -> Params:
    """Converte a configuração decodificada de JSON; recusa campos desconhecidos e tipos errados."""
    return _build(raw, _KNOWN_OPTIONS)


def params_v3_from_mapping(raw: Mapping[str, object]) -> Params:
    """Configuração da v3: a da v1/v2 mais normalização de caixa e modelo de nome."""
    return _build(raw, _KNOWN_OPTIONS_V3)


def _build(raw: Mapping[str, object], known: frozenset[str]) -> Params:
    unknown = sorted(set(raw) - known)
    if unknown:
        raise InvalidParametersError(f"opções desconhecidas: {unknown}")
    raw_template = raw.get("name_template")
    return Params(
        deduplicate=_boolean(raw.get("deduplicate", True), "deduplicate"),
        group_by=_enum(GroupBy, raw.get("group_by", GroupBy.KIND.value), "group_by"),
        name_mode=_enum(NameMode, raw.get("name_mode", NameMode.PRESERVE.value), "name_mode"),
        name_prefix=_string(raw.get("name_prefix", DEFAULT_NAME_PREFIX), "name_prefix"),
        name_case=_enum(NameCase, raw.get("name_case", NameCase.PRESERVE.value), "name_case"),
        name_template=None if raw_template is None else _string(raw_template, "name_template"),
    )


def _boolean(raw: object, option: str) -> bool:
    if not isinstance(raw, bool):
        raise InvalidParametersError(f"{option} deve ser booleano")
    return raw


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
