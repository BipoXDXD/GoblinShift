"""Lint OWASP da spec OpenAPI com Spectral no job `contract` (#442)."""

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
CI = ROOT / ".github" / "workflows" / "ci.yml"
SPECTRAL_DIR = ROOT / "tools" / "spectral"
PACKAGE_JSON = SPECTRAL_DIR / "package.json"
PACKAGE_LOCK = SPECTRAL_DIR / "package-lock.json"
RULESET = SPECTRAL_DIR / ".spectral.yaml"
SCRIPT = ROOT / "scripts" / "openapi-owasp.sh"
SPEC = ROOT / "web" / "openapi" / "openapi.json"
REQUIRED_PACKAGES = ("@stoplight/spectral-cli", "@stoplight/spectral-owasp-ruleset")
EXACT_SEMVER = re.compile(r"^\d+\.\d+\.\d+$")
PINNED_ACTION = re.compile(r"^[a-z0-9-]+/[a-z0-9_.-]+@[0-9a-f]{40}$")
SCRIPT_TIMEOUT_S = 30

FAKE_SPECTRAL = """#!/usr/bin/env bash
printf '%s\\0' "$@" > "$FAKE_SPECTRAL_LOG"
exit "${FAKE_SPECTRAL_STATUS:-0}"
"""


def _contract_steps() -> list[dict[str, Any]]:
    workflow: dict[str, Any] = yaml.safe_load(CI.read_text(encoding="utf-8"))
    steps: list[dict[str, Any]] = workflow["jobs"]["contract"]["steps"]
    return steps


def _run_script(
    *args: str,
    spectral_bin: Path | None = None,
    fake_log: Path | None = None,
    fake_status: int = 0,
) -> subprocess.CompletedProcess[str]:
    env = {"PATH": os.environ["PATH"]}
    if spectral_bin is not None:
        env["SPECTRAL_BIN"] = str(spectral_bin)
    if fake_log is not None:
        env["FAKE_SPECTRAL_LOG"] = str(fake_log)
        env["FAKE_SPECTRAL_STATUS"] = str(fake_status)
    return subprocess.run(  # noqa: S603 - script do próprio repositório
        ["bash", str(SCRIPT), *args],  # noqa: S607 - bash do PATH
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=SCRIPT_TIMEOUT_S,
        cwd=ROOT,
    )


def _fake_spectral(tmp_path: Path) -> tuple[Path, Path]:
    fake_bin = tmp_path / "spectral"
    fake_bin.write_text(FAKE_SPECTRAL, encoding="utf-8")
    fake_bin.chmod(0o755)
    log = tmp_path / "spectral.log"
    return fake_bin, log


def test_package_json_fixa_versoes_exatas_e_private() -> None:
    data: dict[str, Any] = json.loads(PACKAGE_JSON.read_text(encoding="utf-8"))
    assert data.get("private") is True
    all_deps: dict[str, str] = {
        **data.get("dependencies", {}),
        **data.get("devDependencies", {}),
    }
    for pkg in REQUIRED_PACKAGES:
        assert pkg in all_deps, f"{pkg} ausente em {PACKAGE_JSON}"
        assert EXACT_SEMVER.fullmatch(all_deps[pkg]), (
            f"{pkg} deve usar versão exata: {all_deps[pkg]}"
        )


def test_package_lock_existe_e_bate_com_package_json() -> None:
    pkg_data: dict[str, Any] = json.loads(PACKAGE_JSON.read_text(encoding="utf-8"))
    lock_data: dict[str, Any] = json.loads(PACKAGE_LOCK.read_text(encoding="utf-8"))
    assert lock_data.get("lockfileVersion", 0) >= 2
    packages: dict[str, Any] = lock_data["packages"]
    declared = {
        **pkg_data.get("dependencies", {}),
        **pkg_data.get("devDependencies", {}),
    }
    for pkg in REQUIRED_PACKAGES:
        entry = packages.get(f"node_modules/{pkg}")
        assert isinstance(entry, dict), f"{pkg} ausente em {PACKAGE_LOCK}"
        assert entry.get("version") == declared[pkg]


def test_spectral_yaml_estende_owasp_e_justifica_cada_override() -> None:
    text = RULESET.read_text(encoding="utf-8")
    config: dict[str, Any] = yaml.safe_load(text)
    extends = config.get("extends")
    if isinstance(extends, str):
        extends = [extends]
    assert extends == ["@stoplight/spectral-owasp-ruleset"]

    rules: dict[str, Any] = config.get("rules", {})
    assert rules, "esperava justificativas explícitas documentadas para as exceções de contrato"
    lines = text.splitlines()
    for rule_name in rules:
        idx = next(
            i for i, line in enumerate(lines) if re.match(rf"^\s+{re.escape(rule_name)}\s*:", line)
        )
        assert idx > 0 and lines[idx - 1].lstrip().startswith("#"), (
            f"regra {rule_name!r} sem comentário justificativo logo acima"
        )


def test_script_existe_e_e_executavel() -> None:
    assert SCRIPT.is_file()
    assert os.access(SCRIPT, os.X_OK)


def test_script_passa_ruleset_e_fail_severity_error_ao_spectral(tmp_path: Path) -> None:
    fake_bin, log = _fake_spectral(tmp_path)
    result = _run_script("web/openapi/openapi.json", spectral_bin=fake_bin, fake_log=log)
    assert result.returncode == 0, result.stderr
    args = log.read_text(encoding="utf-8").split("\0")[:-1]
    assert args == [
        "lint",
        "--ruleset",
        str(RULESET),
        "--fail-severity=error",
        "web/openapi/openapi.json",
    ]


def test_script_propaga_falha_do_spectral(tmp_path: Path) -> None:
    fake_bin, log = _fake_spectral(tmp_path)
    result = _run_script(
        "web/openapi/openapi.json", spectral_bin=fake_bin, fake_log=log, fake_status=1
    )
    assert result.returncode == 1


def test_script_recusa_arquivo_inexistente_ou_argumentos_extras(tmp_path: Path) -> None:
    fake_bin, log = _fake_spectral(tmp_path)
    missing = _run_script("nao-existe.json", spectral_bin=fake_bin, fake_log=log)
    extra = _run_script("web/openapi/openapi.json", "extra", spectral_bin=fake_bin, fake_log=log)
    assert missing.returncode == 2
    assert extra.returncode == 2
    assert not log.exists()


def test_script_falha_fechado_se_spectral_nao_estiver_instalado(tmp_path: Path) -> None:
    result = _run_script("web/openapi/openapi.json", spectral_bin=tmp_path / "ausente")
    assert result.returncode != 0
    assert "spectral" in result.stderr.lower()


def test_job_contract_instala_spectral_e_roda_lint_sem_continue_on_error() -> None:
    steps = _contract_steps()

    setup_node = next(
        (s for s in steps if s.get("uses", "").startswith("actions/setup-node@")), None
    )
    assert setup_node is not None
    uses_ref = setup_node["uses"].split("#", 1)[0].strip()
    assert PINNED_ACTION.fullmatch(uses_ref), setup_node["uses"]
    assert setup_node.get("with", {}).get("node-version-file") == "web/.nvmrc"

    install_step = next(
        (s for s in steps if "npm --prefix tools/spectral ci" in s.get("run", "")), None
    )
    assert install_step is not None
    assert "--ignore-scripts" in install_step["run"]

    lint_step = next((s for s in steps if "./scripts/openapi-owasp.sh" in s.get("run", "")), None)
    assert lint_step is not None
    assert "web/openapi/openapi.json" in lint_step["run"]
    timeout = lint_step.get("timeout-minutes")
    assert isinstance(timeout, int) and timeout > 0
    assert "if" not in lint_step
    assert "continue-on-error" not in lint_step

    assert any("openapi-breaking.sh" in s.get("run", "") for s in steps)
