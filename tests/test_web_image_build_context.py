"""O contexto da imagem web não leva os `.env` da SPA (issue #366, containers f).

`docker/web.Dockerfile.dockerignore` reinclui `web/` inteira, e o `docker/web.Dockerfile` faz
`COPY web/ ./` antes do `npm run build`: um `web/.env.local` da máquina de quem builda entraria
na camada de build, e o Vite o leria. O job `web-image` do CI prova o build real; aqui se confere
só a semântica dos padrões.

Os documentos externos importados com `?raw` precisam entrar no contexto e ser copiados para o
caminho que a SPA lê no primeiro estágio. Essa conferência também dispensa Docker.
"""

import fnmatch
import posixpath
import re
import shlex
from pathlib import Path, PurePosixPath

import pytest

ROOT = Path(__file__).resolve().parent.parent
WEB_DOCKERIGNORE = ROOT / "docker" / "web.Dockerfile.dockerignore"
WEB_DOCKERFILE = ROOT / "docker" / "web.Dockerfile"
WEB = ROOT / "web"
RAW_IMPORT = re.compile(r"""^\s*import\s+[^;\n]+\s+from\s+["']([^"']+\?raw)["']""", re.MULTILINE)


def _patterns() -> list[str]:
    lines = (line.strip() for line in WEB_DOCKERIGNORE.read_text(encoding="utf-8").splitlines())
    return [line for line in lines if line and not line.startswith("#")]


def _docker_ignored(path: str, patterns: list[str]) -> bool:
    """O último padrão que casa decide; `!` reinclui."""
    ignored = False
    for raw in patterns:
        negated = raw.startswith("!")
        pattern = raw.removeprefix("!")
        prefix = pattern.rstrip("/") + "/"
        if fnmatch.fnmatchcase(path, pattern) or path.startswith(prefix):
            ignored = not negated
    return ignored


@pytest.mark.parametrize("path", ["web/.env", "web/.env.local", "web/.env.production.local"])
def test_arquivos_env_da_spa_ficam_fora_do_contexto(path: str) -> None:
    assert _docker_ignored(path, _patterns()) is True


@pytest.mark.parametrize(
    "path",
    [
        "web/package.json",
        "web/package-lock.json",
        "web/src/main.tsx",
        "web/vendor/picomatch-4.0.7-backport4.tgz",
        "docker/nginx/templates/default.conf.template",
        "docs/legal/termos-de-uso.md",
    ],
)
def test_fontes_da_spa_e_do_nginx_seguem_no_contexto(path: str) -> None:
    assert (ROOT / path).is_file(), f"{path} não existe; o teste perderia o sentido"
    assert _docker_ignored(path, _patterns()) is False


def test_notas_internas_seguem_fora() -> None:
    assert _docker_ignored("docs/legal/notas-internas.md", _patterns()) is True


def _external_raw_imports() -> list[tuple[Path, str, Path]]:
    imports: list[tuple[Path, str, Path]] = []
    for module in sorted((WEB / "src").rglob("*")):
        if module.suffix not in {".ts", ".tsx"} or ".test." in module.name:
            continue
        if "test" in module.relative_to(WEB / "src").parts:
            continue
        for specifier in RAW_IMPORT.findall(module.read_text(encoding="utf-8")):
            if not specifier.startswith("."):
                continue
            document = (module.parent / specifier.removesuffix("?raw")).resolve()
            if document.is_relative_to(WEB):
                continue
            assert document.is_relative_to(ROOT), f"import fora do repositório: {specifier}"
            assert document.is_file(), f"documento importado ausente: {document}"
            imports.append((module, specifier, document))
    assert imports, "nenhum import externo ?raw encontrado; a verificação ficaria vazia"
    return imports


def _absolute(path: str, workdir: PurePosixPath) -> PurePosixPath:
    return PurePosixPath(posixpath.normpath(str(workdir / path)))


def _first_stage_copies() -> tuple[PurePosixPath, list[tuple[Path, PurePosixPath]]]:
    """Só o subconjunto usado antes do build: FROM, WORKDIR e COPY em forma shell."""
    stage = 0
    workdir = PurePosixPath("/")
    directories = {workdir}
    copies: list[tuple[Path, PurePosixPath]] = []
    for line in WEB_DOCKERFILE.read_text(encoding="utf-8").splitlines():
        words = shlex.split(line, comments=True)
        if not words:
            continue
        instruction, *arguments = words
        if instruction == "FROM":
            stage += 1
            if stage > 1:
                break
        elif instruction == "WORKDIR":
            [workdir_path] = arguments
            workdir = _absolute(workdir_path, workdir)
            directories.update((workdir, *workdir.parents))
        elif instruction == "RUN" and arguments[:3] == ["npm", "run", "build"]:
            return workdir, copies
        elif instruction == "COPY":
            assert not arguments[0].startswith(("--", "[")), "COPY fora do subconjunto usado"
            *sources, target = arguments
            destination = _absolute(target, workdir)
            into_directory = target.endswith("/") or len(sources) > 1 or destination in directories
            for source in sources:
                matches = sorted(ROOT.glob(source))
                assert matches, f"fonte de COPY ausente: {source}"
                for path in matches:
                    copied_to = destination
                    if path.is_dir():
                        directories.update((destination, *destination.parents))
                    else:
                        if into_directory:
                            copied_to /= path.name
                        directories.update(copied_to.parents)
                    copies.append((path, copied_to))
    raise AssertionError("RUN npm run build não encontrado no primeiro estágio")


def _copied_paths(path: Path, copies: list[tuple[Path, PurePosixPath]]) -> set[PurePosixPath]:
    destinations = set()
    for source, destination in copies:
        if source.is_dir() and path.is_relative_to(source):
            destinations.add(destination / path.relative_to(source).as_posix())
        elif path == source:
            destinations.add(destination)
    return destinations


EXTERNAL_RAW_IMPORTS = _external_raw_imports()
IMPORT_IDS = [str(document.relative_to(ROOT)) for _, _, document in EXTERNAL_RAW_IMPORTS]


@pytest.mark.parametrize(("module", "specifier", "document"), EXTERNAL_RAW_IMPORTS, ids=IMPORT_IDS)
def test_documento_externo_importado_pela_spa_entra_no_contexto(
    module: Path, specifier: str, document: Path
) -> None:
    relative = document.relative_to(ROOT).as_posix()

    assert not _docker_ignored(relative, _patterns()), (
        f"{module.relative_to(ROOT)} importa {specifier}, mas {relative} fica fora do contexto"
    )


@pytest.mark.parametrize(("module", "specifier", "document"), EXTERNAL_RAW_IMPORTS, ids=IMPORT_IDS)
def test_copy_disponibiliza_o_documento_no_caminho_importado_antes_do_build(
    module: Path, specifier: str, document: Path
) -> None:
    workdir, copies = _first_stage_copies()
    built_module = workdir / module.relative_to(WEB).as_posix()
    assert built_module in _copied_paths(module, copies), f"módulo não copiado: {built_module}"
    expected = _absolute(specifier.removesuffix("?raw"), built_module.parent)

    assert expected in _copied_paths(document, copies), (
        f"{module.relative_to(ROOT)} importa {specifier}, mas nenhum COPY disponibiliza "
        f"{document.relative_to(ROOT)} em {expected} antes do build"
    )
