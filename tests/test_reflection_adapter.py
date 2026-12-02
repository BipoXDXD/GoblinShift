import warnings
from collections.abc import Callable
from types import SimpleNamespace
from typing import cast

import pytest
from sqlalchemy import CheckConstraint, Column, Integer, MetaData, Table
from sqlalchemy.dialects.postgresql import dialect
from sqlalchemy.engine import Dialect
from sqlalchemy.engine.reflection import Inspector
from sqlalchemy.exc import ArgumentError, SAWarning
from sqlalchemy.schema import CreateTable

from tests.reflection_adapter import adapt_check_reflection, normalize_check


def reflect(constraint: dict[str, object]) -> Table:
    table = Table("sample", MetaData(), Column("amount", Integer))
    info = SimpleNamespace(check_constraints={(None, "sample"): [constraint]})
    cast(Callable[..., None], Inspector._reflect_check_constraints)(
        None, info, (None, "sample"), table, {}, None, (), {}
    )
    return table


def test_reproduces_installed_reflection_bug() -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error", SAWarning)
        with pytest.raises(SAWarning, match="dialect_options"):
            reflect(
                {
                    "name": "positive",
                    "sqltext": "amount > 0",
                    "dialect_options": {"not_valid": True},
                }
            )


@pytest.mark.parametrize("options", [{}, {"not_valid": True}, {"not_valid": False}])
def test_actual_reflection_preserves_options_without_warning(options: dict[str, bool]) -> None:
    source: dict[str, object] = {
        "name": "positive",
        "sqltext": "amount > 0",
        "comment": "keep",
        "dialect_options": options,
    }
    with warnings.catch_warnings():
        warnings.simplefilter("error", SAWarning)
        table = reflect(normalize_check(source))
    check = next(c for c in table.constraints if isinstance(c, CheckConstraint))
    assert check.name == "positive" and check.comment == "keep"
    assert str(check.sqltext) == "amount > 0"
    for key, value in options.items():
        assert check.dialect_options["postgresql"][key] is value
    assert (
        "NOT VALID"
        in str(CreateTable(table).compile(dialect=cast(Callable[[], Dialect], dialect)()))
    ) == options.get("not_valid", False)
    assert source["dialect_options"] == options


def test_conflict_is_not_silently_overwritten() -> None:
    with pytest.raises(ValueError, match="conflitante"):
        normalize_check({"postgresql_not_valid": False, "dialect_options": {"not_valid": True}})


def test_adapter_scope_and_all_constraints(monkeypatch: pytest.MonkeyPatch) -> None:
    rows: list[tuple[tuple[str | None, str], list[dict[str, object]]]] = [
        (
            (None, "sample"),
            [
                {"sqltext": "amount > 0", "dialect_options": {"not_valid": True}},
                {"sqltext": "amount < 100"},
            ],
        )
    ]
    target = SimpleNamespace(get_multi_check_constraints=lambda *a, **k: rows)
    original = target.get_multi_check_constraints
    with monkeypatch.context() as patch:
        adapt_check_reflection(patch, target)
        result = target.get_multi_check_constraints(None)
        assert result[0][1] == [
            {"sqltext": "amount > 0", "postgresql_not_valid": True},
            {"sqltext": "amount < 100"},
        ]
    assert target.get_multi_check_constraints is original
    assert rows[0][1][0]["dialect_options"] == {"not_valid": True}


def test_unsupported_option_fails_closed() -> None:
    with pytest.raises(ArgumentError, match="postgresql_no_inherit"):
        reflect(normalize_check({"sqltext": "amount > 0", "dialect_options": {"no_inherit": True}}))
