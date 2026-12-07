"""Parâmetros e plano do Image Forge v3: superconjunto da v2 com AVIF, PNG e target_max_bytes."""

from collections.abc import Mapping
from dataclasses import replace

import pytest

from goblinshift.processing import image_forge
from goblinshift.processing.image_forge import (
    InvalidParametersError,
    OutputFormatV2,
    OutputFormatV3,
    ParamsV2,
    ParamsV3,
    params_v3_from_mapping,
)
from goblinshift.processing.image_forge.geometry import FitMode
from goblinshift.processing.image_forge.inspection import V2_FORMATS
from goblinshift.processing.image_forge.params import HexColor
from goblinshift.processing.image_forge.params_v3 import (
    DEFAULT_AVIF_QUALITY,
    MAX_AVIF_QUALITY,
    MAX_QUANTIZE_COLORS,
    MAX_TARGET_MAX_BYTES,
    MIN_AVIF_QUALITY,
    MIN_QUANTIZE_COLORS,
    MIN_TARGET_MAX_BYTES,
)
from goblinshift.processing.image_forge.plan import plan_from_v2, plan_from_v3


def test_version_3_exportada_sem_mudar_v1_ou_v2() -> None:
    assert (
        image_forge.VERSION,
        image_forge.VERSION_1,
        image_forge.VERSION_2,
        image_forge.VERSION_3,
    ) == (1, 1, 2, 3)


def test_defaults_da_v3_sao_os_da_v2_mais_os_novos() -> None:
    params = params_v3_from_mapping({})
    assert params == ParamsV3()
    assert params.avif_quality == DEFAULT_AVIF_QUALITY == 65
    assert params.png_optimize is False
    assert params.png_quantize_colors is None
    assert params.target_max_bytes is None
    assert params.output_format is OutputFormatV3.PRESERVE


def test_plano_da_v3_compatibiliza_com_v2_nos_defaults() -> None:
    v2 = ParamsV2(
        fit=FitMode.COVER,
        max_width=1080,
        max_height=1080,
        output_format=OutputFormatV2.WEBP,
        webp_quality=90,
        make_thumbnails=True,
    )
    v3 = ParamsV3(
        fit=FitMode.COVER,
        max_width=1080,
        max_height=1080,
        output_format=OutputFormatV3.WEBP,
        webp_quality=90,
        make_thumbnails=True,
    )
    expected = replace(plan_from_v2(v2), output=OutputFormatV3.WEBP)
    assert plan_from_v3(v3) == expected
    assert plan_from_v3(v3).formats == V2_FORMATS


@pytest.mark.parametrize(
    ("raw", "field"),
    [
        # avif_quality só vale com preserve ou avif
        ({"output_format": "jpeg", "avif_quality": 70}, "avif_quality"),
        ({"output_format": "png", "avif_quality": 70}, "avif_quality"),
        ({"output_format": "webp", "avif_quality": 70}, "avif_quality"),
        # png_optimize / png_quantize_colors só valem com preserve ou png
        ({"output_format": "jpeg", "png_optimize": True}, "png_optimize"),
        ({"output_format": "webp", "png_optimize": True}, "png_optimize"),
        ({"output_format": "avif", "png_optimize": True}, "png_optimize"),
        ({"output_format": "jpeg", "png_quantize_colors": 64}, "png_quantize_colors"),
        ({"output_format": "webp", "png_quantize_colors": 64}, "png_quantize_colors"),
        ({"output_format": "avif", "png_quantize_colors": 64}, "png_quantize_colors"),
        # jpeg / webp não valem com avif
        ({"output_format": "avif", "jpeg_quality": 90}, "jpeg_quality"),
        ({"output_format": "avif", "jpeg_background": "#000000"}, "jpeg_background"),
        ({"output_format": "avif", "webp_quality": 90}, "webp_quality"),
        ({"output_format": "avif", "webp_lossless": True}, "webp_lossless"),
        # target_max_bytes só vale com jpeg, webp com perda, avif
        ({"output_format": "preserve", "target_max_bytes": 4096}, "target_max_bytes"),
        ({"output_format": "png", "target_max_bytes": 4096}, "target_max_bytes"),
        (
            {"output_format": "webp", "webp_lossless": True, "target_max_bytes": 4096},
            "target_max_bytes",
        ),
    ],
)
def test_combinacao_invalida_da_v3_e_recusada(raw: Mapping[str, object], field: str) -> None:
    with pytest.raises(InvalidParametersError, match=field):
        params_v3_from_mapping(raw)


@pytest.mark.parametrize(
    "raw",
    [
        {"output_format": "avif", "avif_quality": MIN_AVIF_QUALITY},
        {"output_format": "avif", "avif_quality": MAX_AVIF_QUALITY},
        {"output_format": "preserve", "avif_quality": 75, "png_optimize": True},
        {"output_format": "png", "png_optimize": True, "png_quantize_colors": MIN_QUANTIZE_COLORS},
        {"output_format": "png", "png_quantize_colors": MAX_QUANTIZE_COLORS},
        {"output_format": "jpeg", "target_max_bytes": MIN_TARGET_MAX_BYTES},
        {"output_format": "webp", "target_max_bytes": MAX_TARGET_MAX_BYTES},
        {"output_format": "avif", "target_max_bytes": 50_000},
        # Forma resolvida pelo catálogo com defaults explícitos continua válida
        {
            "output_format": "png",
            "jpeg_quality": 85,
            "jpeg_background": "#FFFFFF",
            "webp_quality": 80,
            "webp_lossless": False,
            "avif_quality": 65,
            "png_optimize": True,
            "png_quantize_colors": None,
            "target_max_bytes": None,
        },
    ],
)
def test_combinacao_valida_da_v3_e_aceita(raw: Mapping[str, object]) -> None:
    params_v3_from_mapping(raw)


@pytest.mark.parametrize(
    ("raw", "field"),
    [
        ({"output_format": "avif", "avif_quality": MIN_AVIF_QUALITY - 1}, "avif_quality"),
        ({"output_format": "avif", "avif_quality": MAX_AVIF_QUALITY + 1}, "avif_quality"),
        ({"output_format": "avif", "avif_quality": True}, "avif_quality"),
        ({"output_format": "png", "png_optimize": "true"}, "png_optimize"),
        (
            {"output_format": "png", "png_quantize_colors": MIN_QUANTIZE_COLORS - 1},
            "png_quantize_colors",
        ),
        (
            {"output_format": "png", "png_quantize_colors": MAX_QUANTIZE_COLORS + 1},
            "png_quantize_colors",
        ),
        ({"output_format": "png", "png_quantize_colors": True}, "png_quantize_colors"),
        (
            {"output_format": "jpeg", "target_max_bytes": MIN_TARGET_MAX_BYTES - 1},
            "target_max_bytes",
        ),
        (
            {"output_format": "jpeg", "target_max_bytes": MAX_TARGET_MAX_BYTES + 1},
            "target_max_bytes",
        ),
        ({"output_format": "jpeg", "target_max_bytes": False}, "target_max_bytes"),
        ({"unknown": 1}, "desconhecidas"),
    ],
)
def test_valor_fora_da_faixa_ou_tipo_errado_na_v3(raw: Mapping[str, object], field: str) -> None:
    with pytest.raises(InvalidParametersError, match=field):
        params_v3_from_mapping(raw)


def test_params_v3_aceita_hex_color() -> None:
    params = ParamsV3(output_format=OutputFormatV3.JPEG, jpeg_background=HexColor(10, 20, 30))
    assert params.jpeg_background == HexColor(10, 20, 30)
