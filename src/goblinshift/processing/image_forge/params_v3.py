"""Parâmetros do Image Forge v3 (ADR 077).

Superconjunto da v2: os mesmos campos e defaults, mais saída AVIF, otimização/quantização de PNG
sem dependência GPL e busca binária determinística de tamanho-alvo (`target_max_bytes`) em saídas
com perda. Sem o PIL, para o catálogo da API poder importar.
"""

from collections.abc import Mapping
from dataclasses import dataclass, fields
from enum import StrEnum

from goblinshift.processing.image_forge.geometry import FitMode
from goblinshift.processing.image_forge.params import (
    DEFAULT_JPEG_QUALITY,
    DEFAULT_SIDE,
    MAX_JPEG_QUALITY,
    MAX_SIDE,
    MIN_JPEG_QUALITY,
    MIN_SIDE,
    WHITE,
    HexColor,
    InvalidParametersError,
)
from goblinshift.processing.image_forge.params_v2 import (
    DEFAULT_SCALE_PERCENT,
    DEFAULT_WEBP_QUALITY,
    MAX_SCALE_PERCENT,
    MAX_WEBP_QUALITY,
    MIN_SCALE_PERCENT,
    MIN_WEBP_QUALITY,
)
from goblinshift.processing.image_forge.validation import boolean, integer, require_range, string

MIN_AVIF_QUALITY = 30
MAX_AVIF_QUALITY = 95
DEFAULT_AVIF_QUALITY = 65
MIN_QUANTIZE_COLORS = 2
MAX_QUANTIZE_COLORS = 256
MIN_TARGET_MAX_BYTES = 1024
MAX_TARGET_MAX_BYTES = 50 * 1024 * 1024


class OutputFormatV3(StrEnum):
    PRESERVE = "preserve"
    JPEG = "jpeg"
    PNG = "png"
    WEBP = "webp"
    AVIF = "avif"


_WITHOUT_JPEG = frozenset({OutputFormatV3.PNG, OutputFormatV3.WEBP, OutputFormatV3.AVIF})
_WITHOUT_WEBP = frozenset({OutputFormatV3.JPEG, OutputFormatV3.PNG, OutputFormatV3.AVIF})
_WITHOUT_AVIF = frozenset({OutputFormatV3.JPEG, OutputFormatV3.PNG, OutputFormatV3.WEBP})
_WITHOUT_PNG = frozenset({OutputFormatV3.JPEG, OutputFormatV3.WEBP, OutputFormatV3.AVIF})
_WITHOUT_TARGET_BYTES = frozenset({OutputFormatV3.PRESERVE, OutputFormatV3.PNG})


@dataclass(frozen=True)
class ParamsV3:
    """Parâmetros validados do Image Forge v3."""

    max_width: int = DEFAULT_SIDE
    max_height: int = DEFAULT_SIDE
    output_format: OutputFormatV3 = OutputFormatV3.PRESERVE
    jpeg_quality: int = DEFAULT_JPEG_QUALITY
    jpeg_background: HexColor = WHITE
    make_thumbnails: bool = False
    fit: FitMode = FitMode.CONTAIN
    scale_percent: int = DEFAULT_SCALE_PERCENT
    webp_quality: int = DEFAULT_WEBP_QUALITY
    webp_lossless: bool = False
    avif_quality: int = DEFAULT_AVIF_QUALITY
    png_optimize: bool = False
    png_quantize_colors: int | None = None
    target_max_bytes: int | None = None

    def __post_init__(self) -> None:
        require_range("max_width", self.max_width, MIN_SIDE, MAX_SIDE)
        require_range("max_height", self.max_height, MIN_SIDE, MAX_SIDE)
        require_range("jpeg_quality", self.jpeg_quality, MIN_JPEG_QUALITY, MAX_JPEG_QUALITY)
        require_range("webp_quality", self.webp_quality, MIN_WEBP_QUALITY, MAX_WEBP_QUALITY)
        require_range("scale_percent", self.scale_percent, MIN_SCALE_PERCENT, MAX_SCALE_PERCENT)
        require_range("avif_quality", self.avif_quality, MIN_AVIF_QUALITY, MAX_AVIF_QUALITY)
        if self.png_quantize_colors is not None:
            require_range(
                "png_quantize_colors",
                self.png_quantize_colors,
                MIN_QUANTIZE_COLORS,
                MAX_QUANTIZE_COLORS,
            )
        if self.target_max_bytes is not None:
            require_range(
                "target_max_bytes",
                self.target_max_bytes,
                MIN_TARGET_MAX_BYTES,
                MAX_TARGET_MAX_BYTES,
            )
        if self.fit is FitMode.SCALE:
            self._require_default(
                "fit é scale", ("max_width", DEFAULT_SIDE), ("max_height", DEFAULT_SIDE)
            )
        else:
            self._require_default(
                f"fit é {self.fit.value}", ("scale_percent", DEFAULT_SCALE_PERCENT)
            )
        self._validate_format_combinations()

    def _validate_format_combinations(self) -> None:
        if self.output_format in _WITHOUT_JPEG:
            self._require_default(
                f"output_format é {self.output_format.value}",
                ("jpeg_quality", DEFAULT_JPEG_QUALITY),
                ("jpeg_background", WHITE),
            )
        if self.output_format in _WITHOUT_WEBP:
            self._require_default(
                f"output_format é {self.output_format.value}",
                ("webp_quality", DEFAULT_WEBP_QUALITY),
                ("webp_lossless", False),
            )
        if self.webp_lossless:
            self._require_default("webp_lossless é true", ("webp_quality", DEFAULT_WEBP_QUALITY))
        if self.output_format in _WITHOUT_AVIF:
            self._require_default(
                f"output_format é {self.output_format.value}",
                ("avif_quality", DEFAULT_AVIF_QUALITY),
            )
        if self.output_format in _WITHOUT_PNG:
            self._require_default(
                f"output_format é {self.output_format.value}",
                ("png_optimize", False),
                ("png_quantize_colors", None),
            )
        if self.output_format in _WITHOUT_TARGET_BYTES:
            self._require_default(
                f"output_format é {self.output_format.value}",
                ("target_max_bytes", None),
            )
        if self.output_format is OutputFormatV3.WEBP and self.webp_lossless:
            self._require_default("webp_lossless é true", ("target_max_bytes", None))

    def _require_default(self, reason: str, *options: tuple[str, object]) -> None:
        changed = [name for name, default in options if getattr(self, name) != default]
        if changed:
            raise InvalidParametersError(f"{', '.join(changed)} não vale quando {reason}")


def params_v3_from_mapping(raw: Mapping[str, object]) -> ParamsV3:
    """Converte a configuração decodificada de JSON; recusa campos desconhecidos e tipos errados."""
    unknown = sorted(set(raw) - _KNOWN_OPTIONS)
    if unknown:
        raise InvalidParametersError(f"opções desconhecidas: {unknown}")
    raw_colors = raw.get("png_quantize_colors")
    raw_target = raw.get("target_max_bytes")
    return ParamsV3(
        max_width=integer(raw.get("max_width", DEFAULT_SIDE), "max_width"),
        max_height=integer(raw.get("max_height", DEFAULT_SIDE), "max_height"),
        output_format=_choice(
            raw.get("output_format", OutputFormatV3.PRESERVE.value), "output_format", OutputFormatV3
        ),
        jpeg_quality=integer(raw.get("jpeg_quality", DEFAULT_JPEG_QUALITY), "jpeg_quality"),
        jpeg_background=HexColor.parse(
            string(raw.get("jpeg_background", str(WHITE)), "jpeg_background")
        ),
        make_thumbnails=boolean(raw.get("make_thumbnails", False), "make_thumbnails"),
        fit=_choice(raw.get("fit", FitMode.CONTAIN.value), "fit", FitMode),
        scale_percent=integer(raw.get("scale_percent", DEFAULT_SCALE_PERCENT), "scale_percent"),
        webp_quality=integer(raw.get("webp_quality", DEFAULT_WEBP_QUALITY), "webp_quality"),
        webp_lossless=boolean(raw.get("webp_lossless", False), "webp_lossless"),
        avif_quality=integer(raw.get("avif_quality", DEFAULT_AVIF_QUALITY), "avif_quality"),
        png_optimize=boolean(raw.get("png_optimize", False), "png_optimize"),
        png_quantize_colors=None
        if raw_colors is None
        else integer(raw_colors, "png_quantize_colors"),
        target_max_bytes=None if raw_target is None else integer(raw_target, "target_max_bytes"),
    )


_KNOWN_OPTIONS = frozenset(field.name for field in fields(ParamsV3))


def _choice[E: StrEnum](raw: object, option: str, enum: type[E]) -> E:
    try:
        return enum(string(raw, option))
    except ValueError:
        allowed = [member.value for member in enum]
        raise InvalidParametersError(f"{option} deve ser um de {allowed}") from None
