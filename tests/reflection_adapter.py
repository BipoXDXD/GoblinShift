"""Compatibilidade de reflexão PostgreSQL para compare_metadata nos testes."""


def normalize_check(constraint):
    """Converte opções refletidas ao contrato do construtor, sem perder estado."""
    result = dict(constraint)
    options = result.pop("dialect_options", {})
    for name, value in options.items():
        key = name if name.startswith("postgresql_") else f"postgresql_{name}"
        if key in result and result[key] != value:
            raise ValueError(f"Opção refletida conflitante: {key}")
        result[key] = value
    return result


def adapt_check_reflection(monkeypatch, dialect):
    """Aplicar apenas ao dialect da conexão e ao escopo monkeypatch.context()."""
    original = dialect.get_multi_check_constraints

    def reflected(*args, **kwargs):
        return [
            (key, [normalize_check(constraint) for constraint in constraints])
            for key, constraints in original(*args, **kwargs)
        ]

    monkeypatch.setattr(dialect, "get_multi_check_constraints", reflected)
