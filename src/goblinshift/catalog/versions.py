"""Versões de receita, estado, limites efetivos e resolução de parâmetros (1.6 e 1.7).

Montagem do contrato HTTP (fica para a API): o corpo de `POST /runs` e o de presets é um
`allOf` com os campos comuns (`input_upload_ids`, ou `name` nos presets) e um `oneOf` com o
`variant_schema()` de cada versão não retirada, e leva `unevaluatedProperties: false` nesse nível,
porque só ali o JSON Schema 2020-12 enxerga as propriedades avaliadas pelas duas partes. O
`discriminator.propertyName` é `recipe_id`; como duas versões da mesma receita compartilham esse
valor, o `mapping` aponta cada `recipe_id` para um `oneOf` das versões dela, distinguidas pela
`const` de `recipe_version`. O catálogo HTTP não copia schemas: referencia a variante por
`(recipe_id, recipe_version)`.
"""

import copy
import dataclasses
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ValidationError

from goblinshift.catalog.csv_janitor_v1 import CsvJanitorV1Parameters
from goblinshift.catalog.csv_janitor_v2 import CsvJanitorV2Parameters
from goblinshift.catalog.csv_janitor_v3 import CsvJanitorV3Parameters
from goblinshift.catalog.downloads_detox_v1 import DownloadsDetoxV1Parameters
from goblinshift.catalog.downloads_detox_v2 import DownloadsDetoxV2Parameters
from goblinshift.catalog.downloads_detox_v3 import DownloadsDetoxV3Parameters
from goblinshift.catalog.image_forge_v1 import ImageForgeV1Parameters
from goblinshift.catalog.image_forge_v2 import ImageForgeV2Parameters
from goblinshift.catalog.image_forge_v3 import ImageForgeV3Parameters
from goblinshift.catalog.media_mill_v1 import MediaMillV1Parameters
from goblinshift.catalog.media_mill_v2 import MediaMillV2Parameters
from goblinshift.catalog.media_mill_v3 import MediaMillV3Parameters
from goblinshift.catalog.pdf_press_common import upload_references
from goblinshift.catalog.pdf_press_v1 import PdfPressV1Parameters
from goblinshift.catalog.pdf_press_v2 import PdfPressV2Parameters
from goblinshift.catalog.pdf_press_v3 import PdfPressV3Parameters
from goblinshift.catalog.references import UploadReference, no_upload_references
from goblinshift.processing import downloads_detox, image_forge, media_mill, pdf_press
from goblinshift.processing.csv_janitor import Limits
from goblinshift.processing.csv_janitor import recipe as csv_janitor

MIB = 1024 * 1024
# 1.7: teto do arquivo comum (ADR 062). Toda versão declara `max_input_bytes` e a aceitação o
# aplica a cada entrada pelo tamanho guardado, nunca pelo nome: o envio dá 256 MiB a um nome
# terminado em .mp4, e só a versão que declara esse teto (Media Mill) aceita a entrada maior
# (ADR 036). O teste do catálogo confere que o valor é o mesmo `MAX_FILE_BYTES` de `files.limits`.
COMMON_MAX_INPUT_BYTES = 50 * MIB


class VersionStatus(StrEnum):
    CURRENT = "current"
    DEPRECATED = "deprecated"
    RETIRED = "retired"


class UnknownRecipeVersionError(LookupError):
    pass


class RecipeVersionRetiredError(Exception):
    """`RECIPE_VERSION_RETIRED`: o histórico continua legível, mas nada novo usa a versão."""


@dataclass(frozen=True)
class FieldError:
    # Uma parte por nível, como `("filters", "0", "value")`; vazio é o objeto inteiro. Partes,
    # não texto com pontos: uma chave do cliente pode conter ponto.
    location: tuple[str, ...]
    message: str
    # Tipo do erro de validação (`extra_forbidden`, `enum`...); regra da própria receita é
    # `value_error`.
    code: str = "value_error"

    def __str__(self) -> str:
        return f"{'.'.join(self.location) or '<raiz>'}: {self.message}"


class InvalidParametersError(ValueError):
    """`VALIDATION_FAILED`, com um erro por campo."""

    def __init__(self, errors: Iterable[FieldError]) -> None:
        self.errors = tuple(errors)
        super().__init__("; ".join(map(str, self.errors)))


def _field_errors(error: ValidationError) -> list[FieldError]:
    return [
        FieldError(tuple(str(part) for part in detail["loc"]), detail["msg"], detail["type"])
        for detail in error.errors()
    ]


def _sorted_keys(value: object) -> object:
    if isinstance(value, dict):
        return {key: _sorted_keys(value[key]) for key in sorted(value)}
    if isinstance(value, list):
        return [_sorted_keys(item) for item in value]
    return value


# Ids do catálogo e chaves de ajuste pronto (`csv-janitor`, `web-1600`); a API usa o mesmo formato
# no caminho e nos filtros.
SLUG_PATTERN = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"


@dataclass(frozen=True)
class SystemPreset:
    """Ajuste pronto de uma versão (D2): dado do produto, só leitura, fora de `/presets`.

    `parameters` é parcial; o resto vem dos defaults da versão ao resolver.
    """

    key: str
    name: str
    parameters: Mapping[str, object]

    def __post_init__(self) -> None:
        if re.fullmatch(SLUG_PATTERN, self.key) is None:
            raise ValueError(f"chave de ajuste pronto fora do formato: {self.key!r}")


@dataclass(frozen=True)
class RecipeVersion:
    recipe_id: str
    version: int
    status: VersionStatus
    parameters_model: type[BaseModel]
    limits: Mapping[str, int]
    # Uploads citados nos parâmetros já resolvidos; a aceitação exige que estejam entre as
    # entradas da execução (1.5: a seleção refere-se só aos uploads da execução).
    upload_references: Callable[[Mapping[str, object]], tuple[UploadReference, ...]] = field(
        default=no_upload_references
    )
    # Data de desligamento (header `Sunset`, RFC 8594): obrigatória em `deprecated`, que continua
    # aceita por pelo menos 90 dias (1.6); a retirada pode guardar a data em que saiu.
    sunset_at: datetime | None = None
    # Ajustes prontos publicados em `GET /catalog`; validados pelo modelo da versão no import.
    system_presets: tuple[SystemPreset, ...] = ()

    def __post_init__(self) -> None:
        if self.sunset_at is not None and self.sunset_at.tzinfo is None:
            raise ValueError("sunset_at precisa de fuso horário")
        if self.status is VersionStatus.DEPRECATED and self.sunset_at is None:
            raise ValueError("versão deprecated exige sunset_at")
        if self.status is VersionStatus.CURRENT and self.sunset_at is not None:
            raise ValueError("versão current não tem sunset_at")
        self._check_system_presets()

    def _check_system_presets(self) -> None:
        keys = [preset.key for preset in self.system_presets]
        if len(set(keys)) != len(keys):
            raise ValueError("chave de ajuste pronto repetida")
        names = [preset.name for preset in self.system_presets]
        if len(set(names)) != len(names):
            raise ValueError("nome de ajuste pronto repetido")
        # `InvalidParametersError` sobe como está: o import do catálogo falha com o erro por campo.
        for preset in self.system_presets:
            self.resolve(preset.parameters)

    def resolve(self, raw_params: object) -> dict[str, object]:
        """Parâmetros validados com os defaults da versão, em forma canônica.

        Chaves ordenadas em todos os níveis e listas na ordem recebida: é a forma que entra no
        hash de idempotência (1.6) e no `job.json` do executor.
        """
        try:
            model = self.parameters_model.model_validate(raw_params)
        except ValidationError as error:
            raise InvalidParametersError(_field_errors(error)) from None
        canonical = _sorted_keys(model.model_dump(mode="json"))
        if not isinstance(canonical, dict):
            raise TypeError("modelo de parâmetros não serializou como objeto")
        return canonical

    def parameters_schema(self) -> dict[str, Any]:
        """JSON Schema dos parâmetros, autocontido (sem `$ref`), para embutir em outro schema."""
        return _inline_refs(self.parameters_model.model_json_schema())

    def variant_schema(self) -> dict[str, Any]:
        return {
            "title": f"{self.recipe_id} v{self.version}",
            "type": "object",
            "properties": {
                "recipe_id": {"const": self.recipe_id},
                "recipe_version": {"const": self.version},
                "parameters": self.parameters_schema(),
            },
            "required": ["recipe_id", "recipe_version", "parameters"],
        }


def frozen_view(version: RecipeVersion) -> dict[str, object]:
    """O que não muda dentro de uma versão publicada (1.6): schema e defaults.

    É o conteúdo dos snapshots de `tests/catalog/congeladas/`. `status`, `limits` e `sunset_at`
    ficam de fora: mudam sem versão nova (os limites de 1.7 são fixados na Run, na aceitação).
    """
    return {"variant_schema": version.variant_schema(), "defaults": version.resolve({})}


class Catalog:
    def __init__(self, versions: Iterable[RecipeVersion]) -> None:
        self._versions = {(v.recipe_id, v.version): v for v in versions}

    def list_versions(self) -> tuple[RecipeVersion, ...]:
        return tuple(self._versions.values())

    def get_version(self, recipe_id: str, version: int) -> RecipeVersion:
        """Inclui versões retiradas, para o histórico continuar legível."""
        try:
            return self._versions[recipe_id, version]
        except KeyError:
            raise UnknownRecipeVersionError(f"{recipe_id} v{version}") from None

    def resolve(self, recipe_id: str, version: int, raw_params: object) -> dict[str, object]:
        recipe_version = self.get_version(recipe_id, version)
        if recipe_version.status is VersionStatus.RETIRED:
            raise RecipeVersionRetiredError(f"{recipe_id} v{version}")
        return recipe_version.resolve(raw_params)


_TABLE_LIMITS = Limits()
_CSV_JANITOR_LIMITS: Mapping[str, int] = {
    "max_inputs": csv_janitor.MAX_TABLES,
    # O teto da tabela, que o executor aplica (D8, ADR 062): limite operacional, fora da
    # versão. Com o comum, um CSV acima dele subia inteiro para ser rejeitado na execução.
    "max_input_bytes": _TABLE_LIMITS.table_bytes,
    **dataclasses.asdict(_TABLE_LIMITS),
}

_DEPRECATION_NOTICE = timedelta(days=90)


def sunset_after_merge(merged_on: date) -> datetime:
    """Primeiro dia do mês seguinte a (merge + 90 dias), à meia-noite UTC: a regra de 1.6."""
    last_day = merged_on + _DEPRECATION_NOTICE
    year, month = (
        (last_day.year + 1, 1) if last_day.month == 12 else (last_day.year, last_day.month + 1)
    )
    return datetime(year, month, 1, tzinfo=UTC)


# Último dia de merge da v2/v3 para o qual o Sunset abaixo vale (ADR 067 e ADR 077).
CSV_JANITOR_V2_MERGE_DEADLINE = date(2026, 12, 31)
CSV_JANITOR_V1_SUNSET = sunset_after_merge(CSV_JANITOR_V2_MERGE_DEADLINE)
CSV_JANITOR_V3_MERGE_DEADLINE = date(2027, 1, 31)
CSV_JANITOR_V2_SUNSET = sunset_after_merge(CSV_JANITOR_V3_MERGE_DEADLINE)

CSV_JANITOR_V1 = RecipeVersion(
    recipe_id=csv_janitor.RECIPE_ID,
    version=csv_janitor.VERSION,
    status=VersionStatus.DEPRECATED,
    parameters_model=CsvJanitorV1Parameters,
    limits=_CSV_JANITOR_LIMITS,
    sunset_at=CSV_JANITOR_V1_SUNSET,
)

CSV_JANITOR_V2 = RecipeVersion(
    recipe_id=csv_janitor.RECIPE_ID,
    version=csv_janitor.VERSION_2,
    status=VersionStatus.DEPRECATED,
    parameters_model=CsvJanitorV2Parameters,
    limits=_CSV_JANITOR_LIMITS,
    sunset_at=CSV_JANITOR_V2_SUNSET,
)

CSV_JANITOR_V3 = RecipeVersion(
    recipe_id=csv_janitor.RECIPE_ID,
    version=csv_janitor.VERSION_3,
    status=VersionStatus.CURRENT,
    parameters_model=CsvJanitorV3Parameters,
    limits=_CSV_JANITOR_LIMITS,
)

_IMAGE_LIMITS = image_forge.Limits()

# Prazo de merge da v2/v3 (ADR 066/067 e ADR 077).
IMAGE_FORGE_V2_MERGE_DEADLINE = date(2026, 12, 31)
IMAGE_FORGE_V1_SUNSET = sunset_after_merge(IMAGE_FORGE_V2_MERGE_DEADLINE)
IMAGE_FORGE_V3_MERGE_DEADLINE = date(2027, 1, 31)
IMAGE_FORGE_V2_SUNSET = sunset_after_merge(IMAGE_FORGE_V3_MERGE_DEADLINE)

IMAGE_FORGE_V1 = RecipeVersion(
    recipe_id=image_forge.RECIPE_ID,
    version=image_forge.VERSION,
    status=VersionStatus.DEPRECATED,
    sunset_at=IMAGE_FORGE_V1_SUNSET,
    parameters_model=ImageForgeV1Parameters,
    limits={
        "max_inputs": image_forge.MAX_INPUTS,
        "max_input_bytes": COMMON_MAX_INPUT_BYTES,
        "max_pixels": _IMAGE_LIMITS.max_pixels,
        "max_axis_px": _IMAGE_LIMITS.max_axis,
        "thumbnail_box_px": _IMAGE_LIMITS.thumbnail_box,
    },
)

_IMAGE_FORGE_PRESETS = (
    SystemPreset(
        "web-1600",
        "Web 1600",
        {
            "fit": "contain",
            "max_width": 1600,
            "max_height": 1600,
            "output_format": "webp",
            "webp_quality": 80,
        },
    ),
    SystemPreset(
        "email-1024",
        "E-mail 1024",
        {
            "fit": "contain",
            "max_width": 1024,
            "max_height": 1024,
            "output_format": "jpeg",
            "jpeg_quality": 80,
        },
    ),
    SystemPreset(
        "redes-1080",
        "Redes 1080",
        {
            "fit": "cover",
            "max_width": 1080,
            "max_height": 1080,
            "output_format": "jpeg",
            "jpeg_quality": 85,
        },
    ),
)

# A Bancada abre presets/execuções v1 e v2 no formulário v3 (superconjunto).
IMAGE_FORGE_V2 = RecipeVersion(
    recipe_id=image_forge.RECIPE_ID,
    version=image_forge.VERSION_2,
    status=VersionStatus.DEPRECATED,
    sunset_at=IMAGE_FORGE_V2_SUNSET,
    parameters_model=ImageForgeV2Parameters,
    limits=IMAGE_FORGE_V1.limits,
    system_presets=_IMAGE_FORGE_PRESETS,
)

IMAGE_FORGE_V3 = RecipeVersion(
    recipe_id=image_forge.RECIPE_ID,
    version=image_forge.VERSION_3,
    status=VersionStatus.CURRENT,
    parameters_model=ImageForgeV3Parameters,
    limits=IMAGE_FORGE_V1.limits,
    system_presets=(
        *_IMAGE_FORGE_PRESETS,
        SystemPreset(
            "avif-web-1600",
            "AVIF 1600",
            {
                "fit": "contain",
                "max_width": 1600,
                "max_height": 1600,
                "output_format": "avif",
                "avif_quality": 65,
            },
        ),
    ),
)

# O teto do lote fica abaixo dos 480 MiB de conteúdo de saída (1.7): o Detox copia cada entrada
# aceita. A aceitação o impõe (`max_total_input_bytes` → 422) antes de reservar o teto de saída.
_DOWNLOADS_DETOX_LIMITS: Mapping[str, int] = {
    "max_inputs": downloads_detox.MAX_INPUTS,
    "max_input_bytes": COMMON_MAX_INPUT_BYTES,
    "max_total_input_bytes": downloads_detox.MAX_TOTAL_INPUT_BYTES,
}

# Prazo de merge das v2/v3 (ADR 067 e ADR 077).
DOWNLOADS_DETOX_V2_MERGE_DEADLINE = date(2026, 12, 31)
DOWNLOADS_DETOX_V1_SUNSET = sunset_after_merge(DOWNLOADS_DETOX_V2_MERGE_DEADLINE)
DOWNLOADS_DETOX_V3_MERGE_DEADLINE = date(2027, 1, 31)
DOWNLOADS_DETOX_V2_SUNSET = sunset_after_merge(DOWNLOADS_DETOX_V3_MERGE_DEADLINE)

DOWNLOADS_DETOX_V1 = RecipeVersion(
    recipe_id=downloads_detox.RECIPE_ID,
    version=downloads_detox.VERSION,
    status=VersionStatus.DEPRECATED,
    parameters_model=DownloadsDetoxV1Parameters,
    limits=_DOWNLOADS_DETOX_LIMITS,
    sunset_at=DOWNLOADS_DETOX_V1_SUNSET,
)

# Mesmo schema e mesmos defaults da v1; a semântica nova (PDF, WebP e GIF) mora no registro.
DOWNLOADS_DETOX_V2 = RecipeVersion(
    recipe_id=downloads_detox.RECIPE_ID,
    version=downloads_detox.VERSION_2,
    status=VersionStatus.DEPRECATED,
    parameters_model=DownloadsDetoxV2Parameters,
    limits=_DOWNLOADS_DETOX_LIMITS,
    sunset_at=DOWNLOADS_DETOX_V2_SUNSET,
)

DOWNLOADS_DETOX_V3 = RecipeVersion(
    recipe_id=downloads_detox.RECIPE_ID,
    version=downloads_detox.VERSION_3,
    status=VersionStatus.CURRENT,
    parameters_model=DownloadsDetoxV3Parameters,
    limits=_DOWNLOADS_DETOX_LIMITS,
)

_MEDIA_LIMITS = media_mill.Limits()

# As versões v1 e v2 publicam os mesmos limites; a v3 acrescenta o teto de transcodificação VP9.
_MEDIA_MILL_LIMITS: dict[str, int] = {
    "max_inputs": media_mill.MAX_INPUTS,
    "max_input_bytes": media_mill.MAX_INPUT_BYTES,
    "max_total_input_bytes": media_mill.MAX_TOTAL_INPUT_BYTES,
    "max_duration_s": _MEDIA_LIMITS.max_duration_s,
    "max_long_side_px": _MEDIA_LIMITS.max_long_side_px,
    "max_short_side_px": _MEDIA_LIMITS.max_short_side_px,
    "max_fps": _MEDIA_LIMITS.max_fps,
    "max_audio_sample_rate_hz": _MEDIA_LIMITS.max_sample_rate_hz,
    "max_audio_channels": _MEDIA_LIMITS.max_channels,
    "thumbnail_max_side_px": _MEDIA_LIMITS.thumbnail_max_side_px,
}
_MEDIA_MILL_V3_LIMITS: dict[str, int] = {
    **_MEDIA_MILL_LIMITS,
    "max_video_transcode_s": media_mill.MAX_TRANSCODE_DURATION_MS // 1000,
}

# Prazo de merge da v2/v3 (ADR 063/067 e ADR 078).
MEDIA_MILL_V2_MERGE_DEADLINE = date(2026, 12, 31)
MEDIA_MILL_V1_SUNSET = sunset_after_merge(MEDIA_MILL_V2_MERGE_DEADLINE)
MEDIA_MILL_V3_MERGE_DEADLINE = date(2027, 1, 31)
MEDIA_MILL_V2_SUNSET = sunset_after_merge(MEDIA_MILL_V3_MERGE_DEADLINE)

# `max_input_bytes` sobe o teto por arquivo do comum para os 256 MiB de vídeo (1.7, ADR 036).
MEDIA_MILL_V1 = RecipeVersion(
    recipe_id=media_mill.RECIPE_ID,
    version=media_mill.VERSION,
    status=VersionStatus.DEPRECATED,
    sunset_at=MEDIA_MILL_V1_SUNSET,
    parameters_model=MediaMillV1Parameters,
    limits=dict(_MEDIA_MILL_LIMITS),
)

# ADR 063: superconjunto da v1 (áudio com perda e trecho), com os mesmos limites.
MEDIA_MILL_V2 = RecipeVersion(
    recipe_id=media_mill.RECIPE_ID,
    version=media_mill.VERSION_2,
    status=VersionStatus.DEPRECATED,
    sunset_at=MEDIA_MILL_V2_SUNSET,
    parameters_model=MediaMillV2Parameters,
    limits=dict(_MEDIA_MILL_LIMITS),
)

_MEDIA_MILL_V3_PRESETS = (
    SystemPreset(
        "podcast-mp3-mono",
        "Podcast MP3 mono",
        {
            "extract_audio": True,
            "audio_format": "mp3",
            "audio_bitrate_kbps": 128,
            "audio_channels": "mono",
            "normalize_loudness": True,
            "thumbnail_count": 0,
        },
    ),
    SystemPreset(
        "storyboard-3x3-webp",
        "Grade 3x3 WebP",
        {
            "extract_audio": False,
            "thumbnail_count": 9,
            "thumbnail_format": "webp",
            "thumbnail_max_side_px": 640,
            "contact_sheet": True,
        },
    ),
    SystemPreset(
        "clip-webm-720p",
        "Clipe WebM 720p",
        {
            "extract_audio": False,
            "thumbnail_count": 0,
            "transcode_video": True,
            "video_max_height": 720,
            "video_quality": "balanced",
        },
    ),
    SystemPreset(
        "audio-lossless-flac",
        "Áudio FLAC sem perdas",
        {
            "extract_audio": True,
            "audio_format": "flac",
            "thumbnail_count": 0,
        },
    ),
)

# ADR 078: superconjunto da v2 (miniaturas configuráveis, contact sheet, áudio v3 e WebM VP9).
MEDIA_MILL_V3 = RecipeVersion(
    recipe_id=media_mill.RECIPE_ID,
    version=media_mill.VERSION_3,
    status=VersionStatus.CURRENT,
    parameters_model=MediaMillV3Parameters,
    limits=dict(_MEDIA_MILL_V3_LIMITS),
    system_presets=_MEDIA_MILL_V3_PRESETS,
)

# ADR 035. O teto do lote é imposto na aceitação, como no Detox; páginas e documentos só se
# conhecem depois de abrir os PDFs, e o executor os impõe.
_PDF_PRESS_LIMITS: Mapping[str, int] = {
    "max_inputs": pdf_press.MAX_INPUTS,
    # PDF é arquivo comum para o envio (32 MiB); o lote soma até 256 MiB.
    "max_input_bytes": COMMON_MAX_INPUT_BYTES,
    "max_total_input_bytes": pdf_press.MAX_TOTAL_INPUT_BYTES,
    "max_input_pages": pdf_press.MAX_INPUT_PAGES,
    "max_output_pages": pdf_press.MAX_OUTPUT_PAGES,
    "max_output_documents": pdf_press.MAX_OUTPUT_DOCUMENTS,
}

# Último dia de merge da v2/v3 (ADR 070 e ADR 077).
PDF_PRESS_V2_MERGE_DEADLINE = date(2026, 12, 31)
PDF_PRESS_V1_SUNSET = sunset_after_merge(PDF_PRESS_V2_MERGE_DEADLINE)
PDF_PRESS_V3_MERGE_DEADLINE = date(2027, 1, 31)
PDF_PRESS_V2_SUNSET = sunset_after_merge(PDF_PRESS_V3_MERGE_DEADLINE)

PDF_PRESS_V1 = RecipeVersion(
    recipe_id=pdf_press.RECIPE_ID,
    version=pdf_press.VERSION,
    status=VersionStatus.DEPRECATED,
    parameters_model=PdfPressV1Parameters,
    limits=_PDF_PRESS_LIMITS,
    upload_references=upload_references,
    sunset_at=PDF_PRESS_V1_SUNSET,
)

# Intervalos, rotação, compressão sem perdas e strip_metadata (ADR 070).
PDF_PRESS_V2 = RecipeVersion(
    recipe_id=pdf_press.RECIPE_ID,
    version=pdf_press.VERSION_2,
    status=VersionStatus.DEPRECATED,
    parameters_model=PdfPressV2Parameters,
    limits=_PDF_PRESS_LIMITS,
    upload_references=upload_references,
    sunset_at=PDF_PRESS_V2_SUNSET,
)

# Múltiplos intervalos no split (`split_ranges`, ADR 077).
PDF_PRESS_V3 = RecipeVersion(
    recipe_id=pdf_press.RECIPE_ID,
    version=pdf_press.VERSION_3,
    status=VersionStatus.CURRENT,
    parameters_model=PdfPressV3Parameters,
    limits=_PDF_PRESS_LIMITS,
    upload_references=upload_references,
)

CATALOG = Catalog(
    [
        CSV_JANITOR_V1,
        CSV_JANITOR_V2,
        CSV_JANITOR_V3,
        IMAGE_FORGE_V1,
        IMAGE_FORGE_V2,
        IMAGE_FORGE_V3,
        DOWNLOADS_DETOX_V1,
        DOWNLOADS_DETOX_V2,
        DOWNLOADS_DETOX_V3,
        PDF_PRESS_V1,
        PDF_PRESS_V2,
        PDF_PRESS_V3,
        MEDIA_MILL_V1,
        MEDIA_MILL_V2,
        MEDIA_MILL_V3,
    ]
)


def _inline_refs(schema: dict[str, Any]) -> dict[str, Any]:
    """Troca cada `{"$ref": "#/$defs/X"}` pela definição, para o schema poder ser embutido."""
    definitions = schema.pop("$defs", {})

    def inline(node: object) -> object:
        if isinstance(node, dict):
            if "$ref" in node:
                name = node["$ref"].removeprefix("#/$defs/")
                siblings = {k: v for k, v in node.items() if k != "$ref"}
                return inline({**copy.deepcopy(definitions[name]), **siblings})
            return {key: inline(item) for key, item in node.items()}
        if isinstance(node, list):
            return [inline(item) for item in node]
        return node

    inlined = inline(schema)
    if not isinstance(inlined, dict):
        raise TypeError("schema de parâmetros não é objeto")
    return inlined
