"""Comandos `gs-admin` citados nos runbooks e no README existem na CLI real."""

import argparse
import re
from pathlib import Path

from goblinshift.entrypoints.admin_cli import _argument_parser

ROOT = Path(__file__).resolve().parents[1]
RUNBOOKS_DIR = ROOT / "docs" / "runbooks"
RESTORE_RUNBOOK = RUNBOOKS_DIR / "restauracao.md"
ROLLBACK_RUNBOOK = RUNBOOKS_DIR / "rollback.md"
ADR_022 = ROOT / "docs" / "adr" / "022-backup-externo.md"
README = ROOT / "README.md"

_FENCED_BLOCK = re.compile(r"^```([^\n]*)\n(.*?)^```", re.M | re.S)
_INLINE_CODE = re.compile(r"`([^`\n]+)`")
_GS_ADMIN_CALL = re.compile(r"(?:^|[\s(`\"';|&])gs[-_]admin\b(?!\s*\(\))")
_SHELL_TERMINATOR = re.compile(r"(?:;|\&\&|\|\||\||\)|(?:^|\s)#|(?:^|\s)\d*[<>])")
_PLACEHOLDER = re.compile(r"<[^>\n]+>")
_QUOTED = re.compile(r"'[^']*'|\"[^\"]*\"")
_SHELL_INFO_STRINGS = frozenset({"", "bash", "sh", "shell"})


def _subparsers_by_name(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return dict(action.choices)
    raise AssertionError("admin_cli._argument_parser() sem subcomandos")


def _extract_code_snippets(markdown: str) -> list[str]:
    snippets: list[str] = []

    def _collect_fenced(match: re.Match[str]) -> str:
        info = match.group(1).strip().split(None, 1)[0] if match.group(1).strip() else ""
        if info in _SHELL_INFO_STRINGS:
            joined = re.sub(r"\\\n[ \t]*", " ", match.group(2))
            snippets.extend(joined.splitlines())
        return ""

    outside_fences = _FENCED_BLOCK.sub(_collect_fenced, markdown)
    snippets.extend(match.group(1) for match in _INLINE_CODE.finditer(outside_fences))
    return snippets


def _extract_gs_admin_invocations(markdown: str) -> list[tuple[str, list[str], str]]:
    invocations: list[tuple[str, list[str], str]] = []
    for snippet in _extract_code_snippets(markdown):
        for match in _GS_ADMIN_CALL.finditer(snippet):
            tail = snippet[match.end() :]
            sanitized = _PLACEHOLDER.sub("PLACEHOLDER", tail)
            sanitized = _QUOTED.sub("QUOTED", sanitized)
            cut = _SHELL_TERMINATOR.search(sanitized)
            command_tail = sanitized[: cut.start()] if cut else sanitized
            tokens = command_tail.split()
            if not tokens or tokens[0] in {"PLACEHOLDER", "QUOTED", "…", "..."}:
                continue
            subcommand = tokens[0]
            flags = [
                arg.split("=", 1)[0] for arg in tokens[1:] if arg.startswith("-") and arg != "-"
            ]
            invocations.append((subcommand, flags, snippet.strip()))
    return invocations


def test_todo_comando_do_gs_admin_citado_existe() -> None:
    parser = _argument_parser()
    subparsers = _subparsers_by_name(parser)
    doc_paths = [*sorted(RUNBOOKS_DIR.glob("*.md")), README]

    found_by_file: dict[Path, list[str]] = {}
    invalid: list[str] = []

    for path in doc_paths:
        rel = path.relative_to(ROOT)
        invocations = _extract_gs_admin_invocations(path.read_text(encoding="utf-8"))
        found_by_file[path] = [subcommand for subcommand, _, _ in invocations]
        for subcommand, flags, context in invocations:
            subparser = subparsers.get(subcommand)
            if subparser is None:
                invalid.append(f"{rel}: subcomando inexistente {subcommand!r} em {context!r}")
                continue
            known_options = subparser._option_string_actions
            for flag in flags:
                if flag not in known_options:
                    invalid.append(
                        f"{rel}: flag inexistente {flag!r} para {subcommand!r} em {context!r}"
                    )

    assert invalid == []
    assert {"find-user", "request-deletion", "orphan-files"} <= set(found_by_file[RESTORE_RUNBOOK])
    assert "orphan-files" in found_by_file[ROLLBACK_RUNBOOK]


def test_runbook_de_restauracao_existe_e_esta_linkado() -> None:
    assert RESTORE_RUNBOOK.is_file()
    assert RESTORE_RUNBOOK.read_text(encoding="utf-8").strip() != ""

    rollback_text = ROLLBACK_RUNBOOK.read_text(encoding="utf-8")
    assert "restauracao.md" in rollback_text
    assert "ainda não está escrito" not in rollback_text

    assert "restauracao.md" in ADR_022.read_text(encoding="utf-8")
    assert "docs/runbooks/restauracao.md" in README.read_text(encoding="utf-8")
