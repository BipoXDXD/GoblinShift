"""Receita downloads-detox: classificar → deduplicar → nomear/agrupar → copiar bytes.

Tudo é decidido antes da primeira cópia, para o lote acima do teto falhar sem escrever nada.
Os bytes saem idênticos aos da entrada; o reaproveitamento do objeto no storage é do worker
(ADR 020), não desta receita. Duplicata e classificação não são aviso: nenhum item ganha
`warnings` no caso normal, e a execução não vira `succeeded_with_warnings` por elas (A14).
"""

import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from typing import assert_never

from goblinshift.processing.downloads_detox.classify import (
    V1_FORMATS,
    AcceptedFormats,
    Format,
    Kind,
    Refusal,
    classify,
    extension_matches_format,
)
from goblinshift.processing.downloads_detox.naming import destination
from goblinshift.processing.downloads_detox.params import Params
from goblinshift.processing.recipe import (
    DetailValue,
    FailureCode,
    InputFile,
    ItemDuplicate,
    ItemOk,
    ItemRejected,
    ItemWarningCode,
    OutputDir,
    OutputRole,
    Progress,
    RecipeFailure,
    Report,
    ReportItem,
    ReportWarning,
    require_max_inputs,
)

RECIPE_ID = "downloads-detox"
VERSION = 1
# A v2 aceita também PDF, WebP e GIF; os parâmetros são os mesmos (ADR 067).
VERSION_2 = 2
# A v3 adiciona name_case, name_template e avisos de anomalia (ADR 077).
VERSION_3 = 3
MIB = 1024 * 1024
MAX_INPUTS = 100
# Teto do conteúdo de saída (1.7). Publicado no catálogo para a aceitação impor quando as cotas
# chegarem (A12); até lá, o lote que passar dele falha aqui com OUTPUT_LIMIT_EXCEEDED.
MAX_TOTAL_INPUT_BYTES = 480 * MIB
COPY_BLOCK_BYTES = 1 * MIB
REJECTION_CODE = "UNSUPPORTED_FORMAT"
OPAQUE_ARCHIVE_NOTE = "ZIP opaco: o Detox não abre o arquivo nem inspeciona o conteúdo"
OPAQUE_ARCHIVES_LIMIT = (
    "JAR, APK, DOCX e XLSX com extensão .zip passam como ZIP opaco; "
    "a classificação não certifica que um arquivo é inofensivo"
)
OPAQUE_DOCUMENT_NOTE = "PDF copiado sem abrir: o Detox não confere o conteúdo"
OPAQUE_DOCUMENTS_LIMIT = (
    "PDFs passam sem inspeção; para recusar JavaScript, anexos e formulários, use o PDF Press"
)


# Tipos copiados sem abrir: o item diz que o conteúdo não foi conferido.
_OPAQUE_NOTE = {Kind.ARCHIVE: OPAQUE_ARCHIVE_NOTE, Kind.DOCUMENT: OPAQUE_DOCUMENT_NOTE}


@dataclass(frozen=True)
class _Accepted:
    entry: InputFile
    fmt: Format


type _Decision = _Accepted | ItemRejected | ItemDuplicate


class DownloadsDetox:
    """Uma classe para todas as versões; a diferença entre elas são os formatos aceitos."""

    def __init__(
        self,
        accepted: AcceptedFormats = V1_FORMATS,
        max_inputs: int = MAX_INPUTS,
        max_total_bytes: int = MAX_TOTAL_INPUT_BYTES,
        *,
        report_anomalies: bool = False,
    ) -> None:
        self._accepted = accepted
        self._max_inputs = max_inputs
        self._max_total_bytes = max_total_bytes
        self._report_anomalies = report_anomalies

    def run(
        self, params: Params, inputs: Sequence[InputFile], out: OutputDir, progress: Progress
    ) -> Report:
        require_max_inputs(inputs, self._max_inputs, "arquivos")
        decisions = _decide(inputs, params, self._accepted)
        self._require_within_budget(decisions)
        items: list[ReportItem] = []
        for decision in decisions:
            items.append(_carry_out(decision, params, out, report_anomalies=self._report_anomalies))
            progress.item_done(items[-1].position)
        return Report(items, details=self._report_details())

    def _report_details(self) -> dict[str, DetailValue]:
        details: dict[str, DetailValue] = {"opaque_archives": OPAQUE_ARCHIVES_LIMIT}
        # Só a versão que aceita PDF declara o limite dele; o relatório da v1 fica como era.
        if Format.PDF in self._accepted:
            details["opaque_documents"] = OPAQUE_DOCUMENTS_LIMIT
        return details

    def _require_within_budget(self, decisions: Sequence[_Decision]) -> None:
        total = sum(d.entry.size for d in decisions if isinstance(d, _Accepted))
        if total > self._max_total_bytes:
            raise RecipeFailure(
                FailureCode.OUTPUT_LIMIT_EXCEEDED,
                f"os arquivos aceitos somam {total} bytes; o limite é {self._max_total_bytes}",
            )


def _decide(
    inputs: Sequence[InputFile], params: Params, accepted: AcceptedFormats
) -> list[_Decision]:
    """Classifica cada entrada e marca as duplicatas; só entradas aceitas viram originais."""
    first_by_content: dict[tuple[str, int], int] = {}
    decisions: list[_Decision] = []
    for entry in inputs:
        with entry.path.open("rb") as source:
            classified = classify(source, entry.original_name, accepted)
        if isinstance(classified, Refusal):
            decisions.append(ItemRejected(entry.position, REJECTION_CODE, classified.reason))
            continue
        key = (entry.sha256, entry.size)
        if params.deduplicate and key in first_by_content:
            decisions.append(ItemDuplicate(entry.position, first_by_content[key]))
            continue
        first_by_content.setdefault(key, entry.position)
        decisions.append(_Accepted(entry, classified))
    return decisions


def _carry_out(
    decision: _Decision, params: Params, out: OutputDir, *, report_anomalies: bool = False
) -> ReportItem:
    match decision:
        case _Accepted(entry, fmt):
            return _copy(entry, fmt, params, out, report_anomalies=report_anomalies)
        case ItemRejected() | ItemDuplicate():
            return decision
        case unreachable:
            assert_never(unreachable)


def _copy(
    entry: InputFile,
    fmt: Format,
    params: Params,
    out: OutputDir,
    *,
    report_anomalies: bool = False,
) -> ItemOk:
    target = destination(entry.original_name, entry.position, fmt, params)
    output = out.create(target.logical_name, OutputRole.CONTENT, entry.position, target.group)
    with entry.path.open("rb") as source, output.stream as sink:
        shutil.copyfileobj(source, sink, COPY_BLOCK_BYTES)
    warnings = _anomalies(entry, fmt) if report_anomalies else ()
    return ItemOk(entry.position, (output.name,), warnings=warnings, details=_details(fmt))


def _anomalies(entry: InputFile, fmt: Format) -> tuple[ReportWarning, ...]:
    warnings: list[ReportWarning] = []
    if not extension_matches_format(entry.original_name, fmt):
        warnings.append(
            ReportWarning(
                ItemWarningCode.DETOX_EXTENSION_MISMATCH,
                f"a extensão declarada em {entry.original_name!r} diverge do formato {fmt.value}",
            )
        )
    if fmt is Format.TXT and entry.size == 0:
        warnings.append(
            ReportWarning(
                ItemWarningCode.DETOX_EMPTY_FILE,
                "arquivo texto vazio (0 bytes)",
            )
        )
    return tuple(warnings)


def _details(fmt: Format) -> dict[str, DetailValue]:
    details: dict[str, DetailValue] = {"kind": fmt.kind.value}
    if (note := _OPAQUE_NOTE.get(fmt.kind)) is not None:
        details["note"] = note
    return details
