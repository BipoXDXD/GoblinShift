"""Coleta do que o executor deixou em `out/` (docs/GoblinShiftPlan.md, 3.6 e 1.7).

O executor é código que processa conteúdo do usuário: o que ele escreve é dado não confiável.
A coleta só aceita arquivos regulares em `out/` ou num único nível de subpasta com nome de
`OutputGroup` (lista fechada, ADR 019), sem symlinks nem hardlinks, conta quantidade e bytes
enquanto lê, e confere o `report.json` contra um schema próprio. Na raiz, `manifest.json` e
`<recipe_id>.zip` (fatia 5) ficam fora do orçamento de conteúdo, cada um com o seu teto de 1.7, e
vêm juntos ou não vêm: o executor anterior à fatia 5, fixado em Runs aceitas antes do deploy, não
empacota. Cada arquivo de conteúdo precisa estar citado no relatório pelo caminho relativo a
`out/` ("images/a.jpg"), e cada citação precisa existir.

A coleta roda depois que o executor terminou, mas não conta com isso: a varredura confere cada
arquivo com `lstat` e a leitura desce de novo de `out/` por `dir_fd`, sem seguir link em nenhum
nível (`out/`, grupo, arquivo), e confere o inode aberto contra o da varredura. Um `out/`, grupo
ou arquivo trocado depois do `lstat` é recusado em vez de lido.

Cada arquivo aceito sai com o SHA-256 que o worker calculou; manifesto e ZIP precisam bater com
eles (`package_check`). Ler tudo isso leva tempo (o ZIP chega a 512 MiB): `heartbeat` é chamado a
cada bloco lido, para o coordenador renovar o lease.

O que do relatório vai para o banco e para a API sai em tipo próprio (parse, don't validate): o
`code` de cada rejeição, só do catálogo de 1.6 (`ItemRejectionCode`), e o `summary`, só com as
chaves conhecidas e com os valores que os próprios itens dão. Sem essa conferência, um executor
comprometido gravaria texto arbitrário em `run_input.error_code` e em `run.summary`.

Duas classes de recusa:
- `OutputLimitError`: teto de 1.7 estourado, falha determinística (repetir daria o mesmo);
- `CollectionError`: executor fora do contrato (link, diretório, relatório inválido), tratado
  como infraestrutura, com retentativa.
"""

import errno
import hashlib
import os
import stat
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import BinaryIO

from goblinshift.processing.executor.report_file import REPORT_MAX_BYTES, REPORT_SCHEMA_VERSION
from goblinshift.processing.names import has_unsafe_char
from goblinshift.processing.output_dir import (
    DEFAULT_MAX_BYTES,
    DEFAULT_MAX_FILES,
    MAX_COMPONENT_BYTES,
    MAX_PATH_BYTES,
)
from goblinshift.processing.packaging import (
    MANIFEST_NAME,
    REPORT_NAME,
    PackageLimits,
    package_name_for,
)
from goblinshift.processing.previews import PREVIEW_MAX_BYTES
from goblinshift.processing.recipe import (
    ITEM_COUNT_NAME,
    MAX_ITEM_COUNTS,
    ItemNoticeCode,
    ItemRejectionCode,
    ItemWarningCode,
    OutputGroup,
    Preview,
    PreviewRole,
)
from goblinshift.processing.regular_file import NotRegularFileError, open_regular
from goblinshift.runs.comparison import ImageComparison, ItemComparison, comparison_from_report
from goblinshift.runs.formula_cells import FormulaCells
from goblinshift.runs.lifecycle import ErrorCode, PublishOutcome
from goblinshift.runs.worker.package_check import (
    ManifestInput,
    PackageError,
    verify_manifest,
    verify_zip,
)
from goblinshift.runs.worker.strict_json import parse_strict_json

_PACKAGE_LIMITS = PackageLimits()
_PREVIEWS_PREFIX = f"{OutputGroup.PREVIEWS.value}/"
_JPEG_EXTENSION = ".jpg"
_CSV_EXTENSION = ".csv"
_JSON_EXTENSION = ".json"
_JPEG_MAGIC = b"\xff\xd8\xff"
READ_CHUNK_BYTES = 1024 * 1024
_ITEM_OK = "ok"
_ITEM_REJECTED = "rejected"
_ITEM_DUPLICATE = "duplicate"
_GROUPS = frozenset(group.value for group in OutputGroup)
_SUMMARY_REQUIRED_KEYS = frozenset({"inputs", "ok", "rejected", "outputs"})
# `duplicates` entrou na fatia 5; o executor anterior, fixado em Runs antigas, não o escreve.
_SUMMARY_KEYS = _SUMMARY_REQUIRED_KEYS | {"duplicates"}
_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
# Link no caminho: ELOOP (Linux; o arquivo final em qualquer um) ou ENOTDIR (diretório, no macOS).
_SWAPPED_ERRNOS = frozenset({errno.ELOOP, errno.ENOTDIR})


class CollectionError(Exception):
    """`out/` fora do contrato do executor."""


class OutputLimitError(Exception):
    def __init__(self, code: ErrorCode, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


@dataclass(frozen=True)
class OutputLimits:
    """Tetos de 1.7: 220 arquivos de conteúdo, 480 MiB somados, 8 MiB por relatório ou manifesto
    e 512 MiB para o ZIP."""

    max_files: int = DEFAULT_MAX_FILES
    max_bytes: int = DEFAULT_MAX_BYTES
    report_max_bytes: int = REPORT_MAX_BYTES
    manifest_max_bytes: int = _PACKAGE_LIMITS.manifest_max_bytes
    package_max_bytes: int = _PACKAGE_LIMITS.package_max_bytes


@dataclass(frozen=True)
class FileIdentity:
    """Dispositivo e inode que o `lstat` da varredura viu: a leitura confere o arquivo aberto."""

    device: int
    inode: int


@dataclass(frozen=True)
class OutputFile:
    name: str
    path: Path
    size: int
    sha256: bytes  # calculado pelo worker ao ler o arquivo, não declarado pelo executor
    identity: FileIdentity


@dataclass(frozen=True)
class _Found:
    """Arquivo regular de out/ ainda não lido: nome, caminho, tamanho e identidade do `lstat`."""

    name: str
    path: Path
    size: int
    identity: FileIdentity


@dataclass(frozen=True)
class ReportItem:
    position: int
    accepted: bool
    outputs: tuple[str, ...]
    # Código da rejeição (catálogo de 1.6); `None` para item aceito.
    code: ItemRejectionCode | None
    # Códigos dos avisos do item, na ordem do relatório; o `detail` fica só no relatório.
    warnings: tuple[ItemWarningCode, ...] = ()
    # Só na duplicata do Detox: posição da primeira ocorrência, que é um item aceito com saídas.
    duplicate_of: int | None = None
    counts: Mapping[str, int] = field(default_factory=dict)
    # Previews declarados em `previews/` pelo item
    previews: tuple[Preview, ...] = ()
    notices: tuple[ItemNoticeCode, ...] = ()
    # Contagem por coluna de CSV_FORMULA_CELLS, já com os tetos; `None` sem o aviso ou sem colunas.
    formula_cells: FormulaCells | None = None
    # Antes e depois do item, só em item `ok`; `None` quando a receita não dá ou foge da forma.
    comparison: ItemComparison | None = None

    @property
    def has_warnings(self) -> bool:
        return bool(self.warnings)


@dataclass(frozen=True)
class ReportSummary:
    """Contagens do relatório, iguais às que os itens dão; vão para `run.summary`."""

    inputs: int
    ok: int
    rejected: int
    duplicates: int
    outputs: int

    @classmethod
    def of(cls, items: tuple[ReportItem, ...]) -> ReportSummary:
        rejected = sum(1 for item in items if not item.accepted)
        duplicates = sum(1 for item in items if item.duplicate_of is not None)
        return cls(
            inputs=len(items),
            ok=len(items) - rejected - duplicates,
            rejected=rejected,
            duplicates=duplicates,
            outputs=sum(len(item.outputs) for item in items),
        )

    def as_json(self) -> dict[str, int]:
        return asdict(self)


@dataclass(frozen=True)
class ParsedReport:
    items: tuple[ReportItem, ...]
    has_global_warnings: bool
    summary: ReportSummary

    @property
    def outcome(self) -> PublishOutcome:
        if not any(item.accepted for item in self.items):
            return PublishOutcome.NO_VALID_OUTPUTS
        if self.has_global_warnings or any(
            not item.accepted or item.has_warnings for item in self.items
        ):
            return PublishOutcome.SUCCEEDED_WITH_WARNINGS
        return PublishOutcome.SUCCEEDED


@dataclass(frozen=True)
class CollectedPreview:
    file: OutputFile
    # Nome da saída de conteúdo de que o preview deriva.
    of: str
    role: PreviewRole = "preview"


@dataclass(frozen=True)
class Collected:
    # Conteúdo na ordem do relatório (entrada, depois saída dentro da entrada).
    outputs: tuple[OutputFile, ...]
    report_file: OutputFile
    report: ParsedReport
    # Os dois juntos, ou nenhum (executor anterior à fatia 5).
    manifest_file: OutputFile | None = None
    package_file: OutputFile | None = None
    # Fora do manifesto e do pacote; publicados com o papel `preview`.
    previews: tuple[CollectedPreview, ...] = ()


DEFAULT_LIMITS = OutputLimits()


def _no_heartbeat() -> None:
    return None


def collect_outputs(
    out_dir: Path,
    input_count: int,
    limits: OutputLimits = DEFAULT_LIMITS,
    *,
    recipe_id: str,
    heartbeat: Callable[[], None] = _no_heartbeat,
) -> Collected:
    """`recipe_id` é o da Run, não o do relatório: dá o único nome aceito para o pacote."""
    package_name = package_name_for(recipe_id)
    files = _scan(out_dir, limits, frozenset({REPORT_NAME, MANIFEST_NAME, package_name}))
    manifest, package = _package_files(
        files.pop(MANIFEST_NAME, None), files.pop(package_name, None), limits
    )
    report_found = files.pop(REPORT_NAME, None)
    if report_found is None:
        raise CollectionError(f"{REPORT_NAME} ausente em out/")
    if report_found.size > limits.report_max_bytes:
        raise OutputLimitError(
            ErrorCode.REPORT_LIMIT_EXCEEDED,
            f"relatório com {report_found.size} bytes; o teto é {limits.report_max_bytes}",
        )
    report_data = _read_no_follow(report_found, limits.report_max_bytes)
    report = parse_report(report_data, input_count, recipe_id=recipe_id)
    cited = [name for item in report.items for name in item.outputs]
    cited_previews = [preview for item in report.items for preview in item.previews]
    all_cited = cited + [preview.path for preview in cited_previews]
    if len(set(all_cited)) != len(all_cited) or set(all_cited) != set(files):
        raise CollectionError("os arquivos de out/ não batem com as saídas citadas no relatório")
    outputs = tuple(_digested(files[name], heartbeat) for name in cited)
    report = _with_output_sizes(report, {output.name: output for output in outputs})
    previews = tuple(
        CollectedPreview(
            _checked_preview(files[preview.path], preview.role), preview.of, preview.role
        )
        for preview in cited_previews
    )
    report_file = _from_bytes(report_found, report_data)
    if manifest is None or package is None:
        return Collected(outputs, report_file, report, previews=previews)
    manifest_data = _read_no_follow(manifest, limits.manifest_max_bytes)
    manifest_file = _from_bytes(manifest, manifest_data)
    try:
        verify_manifest(manifest_data, outputs, _manifest_inputs(report), recipe_id)
        package_file = _verified_package(package, [*outputs, manifest_file, report_file], heartbeat)
    except PackageError as error:
        raise CollectionError(str(error)) from error
    return Collected(outputs, report_file, report, manifest_file, package_file, previews)


def _with_output_sizes(report: ParsedReport, outputs: Mapping[str, OutputFile]) -> ParsedReport:
    """Completa a comparação de imagem com o tamanho da primeira saída do item (`images/`).

    O nome, e não a posição, liga a saída ao item: a lista de saídas é achatada entre itens. O
    tamanho já foi medido pelo worker na leitura; as miniaturas não entram.
    """
    return replace(report, items=tuple(_with_output_size(item, outputs) for item in report.items))


def _with_output_size(item: ReportItem, outputs: Mapping[str, OutputFile]) -> ReportItem:
    if not isinstance(item.comparison, ImageComparison) or not item.outputs:
        return item
    size = outputs[item.outputs[0]].size
    return replace(item, comparison=replace(item.comparison, bytes_after=size))


def _verified_package(
    package: _Found, expected: list[OutputFile], heartbeat: Callable[[], None]
) -> OutputFile:
    """SHA-256 e verificação do ZIP no mesmo descritor, aberto uma vez pelo caminho seguro.

    O hash é o que a cópia para o storage confere: se a verificação reabrisse pelo caminho, o
    sandbox poria um B válido no lugar só durante ela e devolveria o A (mesmo inode) para a cópia.
    Reescrever o próprio inode entre o hash e a verificação ainda escaparia; o executor já terminou
    aqui, e isto é defesa em profundidade.
    """
    with _open_found(package) as source:
        package_file = _digest_open(package, source, heartbeat)
        verify_zip(source, expected, heartbeat)
    return package_file


def _checked_preview(found: _Found, role: PreviewRole = "preview") -> OutputFile:
    """Só os formatos que as receitas geram, com tipo e tamanho conferidos pelo worker.

    O preview de imagem (e `source_preview`) é servido com o tipo real (`image/jpeg`): por isso
    precisa começar como JPEG; a amostra CSV e o mapa de páginas (JSON), servidos como bytes
    opacos, só precisam ser UTF-8 sem NUL e, o mapa, um objeto JSON estrito.
    """
    extension = PurePosixPath(found.name).suffix
    if role == "source_preview" and extension != _JPEG_EXTENSION:
        raise CollectionError(f"source_preview deve ser JPEG: {found.name!r}")
    limit = PREVIEW_MAX_BYTES.get(extension)
    if limit is None:
        raise CollectionError(f"preview com extensão fora da lista: {found.name!r}")
    if found.size > limit:
        raise CollectionError(f"preview acima de {limit} bytes: {found.name!r}")
    data = _read_no_follow(found, limit)
    if extension == _JPEG_EXTENSION and not data.startswith(_JPEG_MAGIC):
        raise CollectionError(f"preview que não é JPEG: {found.name!r}")
    if extension == _CSV_EXTENSION and not _is_plain_utf8(data):
        raise CollectionError(f"preview CSV fora de UTF-8 ou com NUL: {found.name!r}")
    if extension == _JSON_EXTENSION and not _is_json_object(data):
        raise CollectionError(f"preview JSON que não é objeto JSON aceito: {found.name!r}")
    return _from_bytes(found, data)


def _is_json_object(data: bytes) -> bool:
    try:
        return isinstance(parse_strict_json(data), dict)
    except ValueError:
        return False


def _is_plain_utf8(data: bytes) -> bool:
    try:
        return "\0" not in data.decode("utf-8")
    except UnicodeDecodeError:
        return False


def _manifest_inputs(report: ParsedReport) -> list[ManifestInput]:
    return [
        ManifestInput(
            item.position,
            _status_of(item),
            item.outputs,
            None if item.code is None else item.code.value,
            item.duplicate_of,
        )
        for item in report.items
    ]


def _status_of(item: ReportItem) -> str:
    if not item.accepted:
        return _ITEM_REJECTED
    return _ITEM_OK if item.duplicate_of is None else _ITEM_DUPLICATE


def _digested(found: _Found, heartbeat: Callable[[], None]) -> OutputFile:
    """Lê o arquivo sem seguir symlink, calculando o SHA-256; nunca além do tamanho do `lstat`."""
    with _open_found(found) as source:
        return _digest_open(found, source, heartbeat)


def _digest_open(found: _Found, source: BinaryIO, heartbeat: Callable[[], None]) -> OutputFile:
    """SHA-256 de `source`, já aberto por `_open_found`, do byte em que está até o fim."""
    digest = hashlib.sha256()
    size = 0
    while size <= found.size and (chunk := source.read(READ_CHUNK_BYTES)):
        heartbeat()
        size += len(chunk)
        digest.update(chunk)
    if size != found.size:
        raise CollectionError(f"out/ mudou durante a coleta: {found.name!r}")
    return OutputFile(found.name, found.path, size, digest.digest(), found.identity)


def _from_bytes(found: _Found, data: bytes) -> OutputFile:
    return OutputFile(
        found.name, found.path, len(data), hashlib.sha256(data).digest(), found.identity
    )


def _package_files(
    manifest: _Found | None, package: _Found | None, limits: OutputLimits
) -> tuple[_Found | None, _Found | None]:
    if (manifest is None) != (package is None):
        raise CollectionError(f"{MANIFEST_NAME} e o pacote vêm juntos em out/, ou nenhum dos dois")
    if manifest is not None and manifest.size > limits.manifest_max_bytes:
        raise OutputLimitError(
            ErrorCode.REPORT_LIMIT_EXCEEDED,
            f"manifesto com {manifest.size} bytes; o teto é {limits.manifest_max_bytes}",
        )
    if package is not None and package.size > limits.package_max_bytes:
        raise OutputLimitError(
            ErrorCode.OUTPUT_LIMIT_EXCEEDED,
            f"pacote com {package.size} bytes; o teto é {limits.package_max_bytes}",
        )
    return manifest, package


def parse_report(data: bytes, input_count: int, *, recipe_id: str) -> ParsedReport:
    """Confere o `report.json` contra o schema 1 documentado no pacote do executor.

    `recipe_id` é o da Run: diz como ler `counts` e `details` de cada item para a comparação.
    """
    try:
        raw = parse_strict_json(data)
    except ValueError as error:
        raise CollectionError(f"relatório não é JSON aceito: {error}") from None
    document = _mapping(raw, "relatório")
    if document.get("schema_version") != REPORT_SCHEMA_VERSION:
        raise CollectionError("relatório com schema_version desconhecida")
    items = tuple(_item(raw_item, recipe_id) for raw_item in _list(document.get("items"), "items"))
    if [item.position for item in items] != list(range(input_count)):
        raise CollectionError(f"relatório deve ter as posições 0..{input_count - 1}, na ordem")
    _require_duplicates_of_earlier_outputs(items)
    summary = _summary(document.get("summary"), items)
    warnings = _list(document.get("warnings"), "warnings")
    return ParsedReport(items, bool(warnings), summary)


def _summary(raw: object, items: tuple[ReportItem, ...]) -> ReportSummary:
    """O `summary` do relatório só passa se disser exatamente o que os itens dizem."""
    summary = _mapping(raw, "summary")
    if not _SUMMARY_REQUIRED_KEYS <= summary.keys() <= _SUMMARY_KEYS:
        raise CollectionError("summary com chaves fora do schema 1")
    expected = ReportSummary.of(items)
    reported = {key: _int(value, f"summary.{key}") for key, value in summary.items()}
    if {"duplicates": 0} | reported != expected.as_json():
        raise CollectionError("summary não confere com os itens do relatório")
    return expected


def _scan(out_dir: Path, limits: OutputLimits, outside_budget: frozenset[str]) -> dict[str, _Found]:
    """Arquivos de out/ pelo caminho relativo; os nomes de `outside_budget`, só na raiz, não
    contam nos tetos de conteúdo."""
    try:
        info = out_dir.lstat()
    except FileNotFoundError:
        raise CollectionError("out/ ausente") from None
    if not stat.S_ISDIR(info.st_mode):
        raise CollectionError("out/ não é diretório regular")
    budget = _ContentBudget(limits)
    files: dict[str, _Found] = {}
    with os.scandir(out_dir) as entries:
        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                files.update(_scan_group(entry, budget))
                continue
            output = _regular_file(entry, entry.name)
            files[output.name] = output
            if output.name not in outside_budget:
                budget.spend(output)
    return files


def _scan_group(directory: os.DirEntry[str], budget: _ContentBudget) -> dict[str, _Found]:
    """Um grupo da lista fechada; dentro dele, só arquivos regulares (nenhum segundo nível)."""
    if directory.name not in _GROUPS:
        raise CollectionError(f"out/ contém subpasta fora da lista de grupos: {directory.name!r}")
    files: dict[str, _Found] = {}
    with os.scandir(directory.path) as entries:
        for entry in entries:
            output = _regular_file(entry, f"{directory.name}/{entry.name}")
            files[output.name] = output
            budget.spend(output)
    return files


class _ContentBudget:
    """Tetos de conteúdo, conferidos a cada arquivo: um diretório com milhões de entradas não é
    lido inteiro."""

    def __init__(self, limits: OutputLimits) -> None:
        self._limits = limits
        self._files = 0
        self._bytes = 0

    def spend(self, output: _Found) -> None:
        self._files += 1
        self._bytes += output.size
        if self._files > self._limits.max_files:
            raise OutputLimitError(
                ErrorCode.OUTPUT_LIMIT_EXCEEDED, f"mais de {self._limits.max_files} arquivos"
            )
        if self._bytes > self._limits.max_bytes:
            raise OutputLimitError(
                ErrorCode.OUTPUT_LIMIT_EXCEEDED, f"saídas acima de {self._limits.max_bytes} bytes"
            )


def _regular_file(entry: os.DirEntry[str], name: str) -> _Found:
    _require_output_name(entry.name, name)
    info = entry.stat(follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode):
        raise CollectionError(f"out/ contém algo que não é arquivo regular: {name!r}")
    if info.st_nlink != 1:
        raise CollectionError(f"out/ contém hardlink: {name!r}")
    return _Found(name, Path(entry.path), info.st_size, FileIdentity(info.st_dev, info.st_ino))


def _require_output_name(component: str, name: str) -> None:
    """As regras de 3.6 que o `OutputDir` aplica, conferidas de novo no que o executor deixou."""
    try:
        size = len(component.encode("utf-8"))
    except UnicodeEncodeError:
        raise CollectionError(f"out/ contém nome que não é UTF-8: {name!r}") from None
    if size > MAX_COMPONENT_BYTES or len(name.encode()) > MAX_PATH_BYTES:
        raise CollectionError(f"out/ contém nome longo demais: {name!r}")
    if unicodedata.normalize("NFC", component) != component:
        raise CollectionError(f"out/ contém nome fora de NFC: {name!r}")
    if "\\" in component:
        raise CollectionError(f"out/ contém nome com barra invertida: {name!r}")
    if has_unsafe_char(component):
        raise CollectionError(f"out/ contém nome com caractere de controle ou formato: {name!r}")


def open_collected(output: OutputFile) -> BinaryIO:
    """Reabre uma saída já coletada, com as mesmas garantias da leitura da coleta."""
    return _open_verified(output.name, output.path, output.identity)


def _open_found(found: _Found) -> BinaryIO:
    return _open_verified(found.name, found.path, found.identity)


def _open_verified(name: str, path: Path, identity: FileIdentity) -> BinaryIO:
    """Abre o arquivo que o `lstat` da varredura viu, descendo de out/ por `dir_fd`.

    Nenhum nível segue link (`out/`, grupo, arquivo) e o arquivo aberto precisa ter o inode da
    varredura. Um FIFO no lugar do arquivo é recusado sem bloquear a thread do worker. Link,
    FIFO, diretório que virou arquivo e inode diferente viram `CollectionError`; nenhum
    descritor sobra.
    """
    try:
        directory_fd = _open_parent_directory(name, path)
        try:
            source = open_regular(PurePosixPath(name).name, dir_fd=directory_fd)
        finally:
            os.close(directory_fd)
    except NotRegularFileError:
        raise CollectionError(f"out/ mudou durante a coleta: {name!r} não é regular") from None
    except OSError as error:
        if error.errno not in _SWAPPED_ERRNOS:
            raise
        raise CollectionError(f"out/ mudou durante a coleta: caminho de {name!r} trocado") from None
    try:
        info = os.fstat(source.fileno())
        if FileIdentity(info.st_dev, info.st_ino) != identity:
            raise CollectionError(f"out/ mudou durante a coleta: {name!r} é outro arquivo")
    except BaseException:
        source.close()
        raise
    return source


def _open_parent_directory(name: str, path: Path) -> int:
    """Descritor do diretório que contém a saída: out/ ou o grupo, abertos sem seguir link.

    O de out/ fecha assim que o do grupo abre: quem chama recebe um só descritor.
    """
    root_fd = os.open(path.parents[name.count("/")], _DIRECTORY_FLAGS)
    group = PurePosixPath(name).parent.name
    if not group:
        return root_fd
    try:
        return os.open(group, _DIRECTORY_FLAGS, dir_fd=root_fd)
    finally:
        os.close(root_fd)


def _read_no_follow(found: _Found, max_bytes: int) -> bytes:
    with _open_found(found) as source:
        data = source.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise OutputLimitError(
            ErrorCode.REPORT_LIMIT_EXCEEDED, "relatório ou manifesto cresceu além do teto"
        )
    return data


def _item(raw: object, recipe_id: str) -> ReportItem:
    item = _mapping(raw, "item")
    position = _int(item.get("position"), "item.position")
    status = item.get("status")
    if status == _ITEM_OK:
        outputs = tuple(_text(name, "item.outputs[]") for name in _list(item.get("outputs"), "o"))
        raw_warnings = _list(item.get("warnings"), "item.warnings")
        warnings = tuple(_warning_code(w) for w in raw_warnings)
        counts = _counts(item.get("counts", {}))
        previews = _previews(item.get("previews", []), outputs)
        # Opcional: o executor anterior não escreve notas.
        notices = tuple(_notice_code(n) for n in _list(item.get("notices", []), "item.notices"))
        return ReportItem(
            position,
            True,
            outputs,
            None,
            warnings,
            counts=counts,
            previews=previews,
            notices=notices,
            formula_cells=_formula_cells(raw_warnings),
            comparison=_comparison(recipe_id, counts, item.get("details", {})),
        )
    if status == _ITEM_REJECTED:
        return ReportItem(position, False, (), _rejection_code(item.get("code")))
    if status == _ITEM_DUPLICATE:
        # Aceito, sem saídas e sem aviso: é o comportamento pedido pelo parâmetro do Detox (1.4).
        duplicate_of = _int(item.get("duplicate_of"), "item.duplicate_of")
        return ReportItem(position, True, (), None, duplicate_of=duplicate_of)
    raise CollectionError(f"item com status desconhecido: {status!r}")


def _comparison(
    recipe_id: str, counts: Mapping[str, int], details: object
) -> ItemComparison | None:
    """A comparação é exibição: `details` fora da forma vira ausência, não `CollectionError`."""
    if not isinstance(details, dict):
        return None
    return comparison_from_report(recipe_id, counts, details)


def _previews(raw: object, outputs: tuple[str, ...]) -> tuple[Preview, ...]:
    """Cada preview em `previews/` e derivado de uma saída do próprio item."""
    previews = []
    for entry in _list(raw, "item.previews"):
        preview = _mapping(entry, "item.previews[]")
        path = _text(preview.get("path"), "item.previews[].path")
        of = _text(preview.get("of"), "item.previews[].of")
        raw_role = preview.get("role", "preview")
        if raw_role not in ("preview", "source_preview"):
            raise CollectionError(f"papel de preview fora da lista: {raw_role!r}")
        role: PreviewRole = "source_preview" if raw_role == "source_preview" else "preview"
        if not path.startswith(_PREVIEWS_PREFIX) or of not in outputs:
            raise CollectionError(f"preview fora de previews/ ou de saída alheia: {path!r}")
        previews.append(Preview(path, of, role))
    return tuple(previews)


def _notice_code(raw: object) -> ItemNoticeCode:
    if not isinstance(raw, str) or raw not in ItemNoticeCode:
        raise CollectionError("item.notices: nota fora do catálogo de códigos")
    return ItemNoticeCode(raw)


def _warning_code(raw: object) -> ItemWarningCode:
    code = raw.get("code") if isinstance(raw, dict) else None
    if not isinstance(code, str) or code not in ItemWarningCode:
        raise CollectionError("item.warnings: aviso fora do catálogo de códigos")
    return ItemWarningCode(code)


def _formula_cells(warnings: list[object]) -> FormulaCells | None:
    """As colunas do aviso de fórmula; o executor anterior não as escreve, e isso não é erro."""
    for warning in warnings:
        entry = _mapping(warning, "item.warnings[]")
        if entry.get("code") == ItemWarningCode.CSV_FORMULA_CELLS and "columns" in entry:
            return FormulaCells.of(_formula_columns(entry["columns"]))
    return None


def _formula_columns(raw: object) -> list[tuple[str, int]]:
    columns = _list(raw, "item.warnings[].columns")
    if not columns:
        raise CollectionError("item.warnings[].columns vazia")
    parsed = []
    for column in columns:
        entry = _mapping(column, "item.warnings[].columns[]")
        # Vazio é aceito: a coluna de cabeçalho vazio também tem contagem (`FormulaCells.of`).
        name = entry.get("name")
        if not isinstance(name, str):
            raise CollectionError("item.warnings[].columns[].name deve ser texto")
        cells = _int(entry.get("cells"), "item.warnings[].columns[].cells")
        if cells < 1:
            raise CollectionError("item.warnings[].columns[].cells abaixo de 1")
        parsed.append((name, cells))
    return parsed


def _counts(raw: object) -> dict[str, int]:
    counts = _mapping(raw, "item.counts")
    if len(counts) > MAX_ITEM_COUNTS:
        raise CollectionError(f"item.counts com mais de {MAX_ITEM_COUNTS} contagens")
    parsed: dict[str, int] = {}
    for name, value in counts.items():
        if ITEM_COUNT_NAME.fullmatch(name) is None:
            raise CollectionError("item.counts com nome de contagem fora do formato")
        parsed[name] = _int(value, "item.counts[]")
        if parsed[name] < 0:
            raise CollectionError("item.counts com contagem negativa")
    return parsed


def _rejection_code(raw: object) -> ItemRejectionCode:
    if not isinstance(raw, str) or raw not in ItemRejectionCode:
        raise CollectionError("item.code fora do catálogo de rejeições")
    return ItemRejectionCode(raw)


def _require_duplicates_of_earlier_outputs(items: tuple[ReportItem, ...]) -> None:
    for item in items:
        if item.duplicate_of is None:
            continue
        original = items[item.duplicate_of] if 0 <= item.duplicate_of < item.position else None
        if original is None or not original.outputs:
            raise CollectionError(
                f"item {item.position}: duplicate_of deve apontar para um item anterior com saídas"
            )


def _mapping(raw: object, where: str) -> dict[str, object]:
    if not isinstance(raw, dict):
        raise CollectionError(f"{where} deve ser objeto")
    return raw


def _list(raw: object, where: str) -> list[object]:
    if not isinstance(raw, list):
        raise CollectionError(f"{where} deve ser lista")
    return raw


def _int(raw: object, where: str) -> int:
    if not isinstance(raw, int) or isinstance(raw, bool):
        raise CollectionError(f"{where} deve ser inteiro")
    return raw


def _text(raw: object, where: str) -> str:
    if not isinstance(raw, str) or not raw:
        raise CollectionError(f"{where} deve ser texto não vazio")
    return raw
