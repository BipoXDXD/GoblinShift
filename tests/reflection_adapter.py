"""Compatibilidade de reflexão PostgreSQL para compare_metadata nos testes."""

from collections.abc import Callable, Iterable, Mapping
from typing import Protocol, cast

import pytest

Constraint = dict[str, object]
ReflectionRows = Iterable[tuple[tuple[str | None, str], list[Constraint]]]


class CheckReflectionDialect(Protocol):
    get_multi_check_constraints: Callable[..., ReflectionRows]


def normalize_check(constraint: Constraint) -> Constraint:
    """Converte opções refletidas ao contrato do construtor, sem perder estado."""
    result = dict(constraint)
    options = cast(Mapping[str, object], result.pop("dialect_options", {}))
    for name, value in options.items():
        key = name if name.startswith("postgresql_") else f"postgresql_{name}"
        if key in result and result[key] != value:
            raise ValueError(f"Opção refletida conflitante: {key}")
        result[key] = value
    return result


def adapt_check_reflection(monkeypatch: pytest.MonkeyPatch, dialect: object) -> None:
    """Aplicar apenas ao dialect da conexão e ao escopo monkeypatch.context()."""
    original = cast(CheckReflectionDialect, dialect).get_multi_check_constraints

    def reflected(*args: object, **kwargs: object) -> ReflectionRows:
        return [
            (key, [normalize_check(constraint) for constraint in constraints])
            for key, constraints in original(*args, **kwargs)
        ]

    monkeypatch.setattr(dialect, "get_multi_check_constraints", reflected)
