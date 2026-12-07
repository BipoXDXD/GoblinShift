"""Nome lógico e grupo de cada saída do Detox (1.4 e 3.6).

Daqui sai só o nome pedido. NFC, colisões (sufixo pelo índice original), nomes reservados na
raiz e o teto de 180 bytes por componente são aplicados pelo `OutputDir`.
"""

import re
import unicodedata
from dataclasses import dataclass

from goblinshift.processing.downloads_detox.classify import Format, Kind
from goblinshift.processing.downloads_detox.params import GroupBy, NameCase, NameMode, Params
from goblinshift.processing.names import extension_of, has_unsafe_char, safe_stem
from goblinshift.processing.recipe import OutputGroup

FALLBACK_STEM = "file"
_NON_SLUG = re.compile(r"[^a-z0-9]+")
_PLACEHOLDER = re.compile(r"\{(index|name|kind)\}")
_GROUP = {
    Kind.IMAGE: OutputGroup.IMAGES,
    Kind.TABLE: OutputGroup.TABLES,
    Kind.TEXT: OutputGroup.TEXT,
    Kind.ARCHIVE: OutputGroup.ARCHIVES,
    Kind.DOCUMENT: OutputGroup.DOCUMENTS,
}


@dataclass(frozen=True)
class Destination:
    logical_name: str
    group: OutputGroup | None  # None é a raiz de out/


def destination(original_name: str, position: int, fmt: Format, params: Params) -> Destination:
    group = _GROUP[fmt.kind] if params.group_by is GroupBy.KIND else None
    return Destination(_logical_name(original_name, position, fmt, params), group)


def _logical_name(original_name: str, position: int, fmt: Format, params: Params) -> str:
    if params.name_mode is NameMode.INDEXED:
        # Índice original a partir de 1, mesmo com rejeições ou duplicatas antes (1.4).
        prefix = (
            _slug(params.name_prefix, FALLBACK_STEM)
            if params.name_case is NameCase.SLUG
            else params.name_prefix
        )
        return f"{prefix}-{position + 1:03}{fmt.extension}"
    stem = safe_stem(original_name, FALLBACK_STEM)
    if params.name_case is NameCase.SLUG:
        stem = _slug(stem, FALLBACK_STEM)
    if params.name_template is not None:
        values = {"index": f"{position + 1:03}", "name": stem, "kind": fmt.kind.value}
        rendered = _PLACEHOLDER.sub(lambda match: values[match.group(1)], params.name_template)
        stem_out = (
            _slug(rendered, FALLBACK_STEM)
            if params.name_case is NameCase.SLUG
            else _sanitize_component(rendered)
        )
        ext = _output_extension(original_name, fmt, params.name_case, fallback_canonical=True)
        return stem_out + ext
    ext = _output_extension(original_name, fmt, params.name_case, fallback_canonical=False)
    return stem + ext


def _output_extension(
    original_name: str, fmt: Format, name_case: NameCase, *, fallback_canonical: bool
) -> str:
    ext = extension_of(original_name)
    if not ext and fallback_canonical:
        ext = fmt.extension
    return ext.lower() if name_case is NameCase.SLUG else ext


def _slug(text: str, fallback: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    slugged = _NON_SLUG.sub("-", ascii_text.lower()).strip("-")
    return slugged or fallback


def _sanitize_component(text: str) -> str:
    normalized = unicodedata.normalize("NFC", text)
    cleaned = "".join(
        "_" if char in ("/", "\\") or has_unsafe_char(char) else char for char in normalized
    )
    return cleaned.lstrip(".") or FALLBACK_STEM
