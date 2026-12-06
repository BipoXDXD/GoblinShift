"""Previews das receitas: derivados pequenos para a interface mostrar o resultado (2.2, 3.6).

São opcionais: a receita guarda os bytes em memória enquanto processa e os grava depois de todo
o conteúdo, só enquanto cabem nos tetos de 1.7 (220 arquivos e 480 MiB somados) e no teto do
formato, que a coleta do worker também confere. O conteúdo nunca perde espaço para um preview, e
faltar espaço nunca falha a execução: o preview só não existe.

O módulo também guarda o laço por item das receitas (`process_each`) e o relatório que grava e
anexa os previews depois dele (`report_with_previews`).
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import PurePosixPath

from goblinshift.processing.recipe import (
    DetailValue,
    InputFile,
    ItemOk,
    ItemRejected,
    OutputDir,
    OutputGroup,
    OutputRole,
    Preview,
    PreviewRole,
    Progress,
    Report,
)

# Tetos por formato (2.2), pela extensão do nome: a amostra CSV e o mapa de páginas (JSON) têm no
# máximo 64 KiB; o JPEG, 512 KiB. A coleta do worker recusa a execução acima deles.
IMAGE_PREVIEW_MAX_BYTES = 512 * 1024
TABLE_PREVIEW_MAX_BYTES = 64 * 1024
PREVIEW_MAX_BYTES: Mapping[str, int] = {
    ".jpg": IMAGE_PREVIEW_MAX_BYTES,
    ".csv": TABLE_PREVIEW_MAX_BYTES,
    ".json": TABLE_PREVIEW_MAX_BYTES,
}


@dataclass(frozen=True)
class PendingPreview:
    position: int
    # Saída de conteúdo do item da qual o preview deriva.
    of: str
    logical_name: str
    content: bytes
    role: PreviewRole = "preview"


# Processa uma entrada e acrescenta à lista os previews pendentes dela.
type ProcessOne = Callable[[InputFile, list[PendingPreview]], ItemOk | ItemRejected]


@dataclass(frozen=True)
class Processed:
    """Saída do laço por item: um item por entrada, na ordem, e os previews ainda não gravados."""

    items: list[ItemOk | ItemRejected]
    pending: list[PendingPreview]


def process_each(
    inputs: Sequence[InputFile], process_one: ProcessOne, progress: Progress
) -> Processed:
    """Laço por item das receitas (CSV, Image Forge, Media Mill): processa cada entrada na ordem e
    avisa o progresso logo depois dela. A exceção de um item sobe como veio, sem progresso dele nem
    preview gravado; o teto de entradas fica com cada receita, antes do laço."""
    items: list[ItemOk | ItemRejected] = []
    pending: list[PendingPreview] = []
    for source in inputs:
        items.append(process_one(source, pending))
        progress.item_done(source.position)
    return Processed(items, pending)


def report_with_previews(
    processed: Processed, out: OutputDir, *, details: Mapping[str, DetailValue] | None = None
) -> Report:
    """Grava os previews pendentes depois de todo o conteúdo e os anexa aos itens por posição."""
    items = attach_previews(processed.items, write_previews(out, processed.pending))
    return Report(items, details=details or {})


def write_previews(
    out: OutputDir, pending: Iterable[PendingPreview]
) -> Mapping[int, tuple[Preview, ...]]:
    """Grava primeiro os previews de saída e depois `source_preview`, enquanto couber nos tetos.

    A prioridade garante que `source_preview` nunca derrube um preview de resultado no limite de
    220 arquivos nem falhe a execução quando faltar espaço.
    """
    written: dict[int, tuple[Preview, ...]] = {}
    ordered = sorted(pending, key=lambda item: 0 if item.role == "preview" else 1)
    for preview in ordered:
        size = len(preview.content)
        if size > _max_bytes(preview.logical_name) or not out.room_for(size):
            continue
        output = out.create(
            preview.logical_name, OutputRole.PREVIEW, preview.position, OutputGroup.PREVIEWS
        )
        with output.stream as stream:
            stream.write(preview.content)
        written[preview.position] = (
            *written.get(preview.position, ()),
            Preview(output.name, preview.of, role=preview.role),
        )
    return written


def _max_bytes(logical_name: str) -> int:
    extension = PurePosixPath(logical_name).suffix
    limit = PREVIEW_MAX_BYTES.get(extension)
    if limit is None:
        raise ValueError(f"preview com extensão fora da lista: {logical_name!r}")
    return limit


def attach_previews[I](items: Sequence[I], previews: Mapping[int, tuple[Preview, ...]]) -> list[I]:
    """Os itens aceitos com os previews gravados para a sua posição; os demais como vieram."""
    return [
        replace(item, previews=previews[item.position])
        if isinstance(item, ItemOk) and item.position in previews
        else item
        for item in items
    ]
