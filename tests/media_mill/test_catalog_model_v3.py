"""Parâmetros do media-mill v3 no catálogo: superconjunto da v2, sem FFmpeg nem PIL."""

import subprocess
import sys
from dataclasses import replace
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from goblinshift.catalog import CATALOG, InvalidParametersError
from goblinshift.catalog.media_mill_v3 import MediaMillV3Parameters
from goblinshift.processing import media_mill
from goblinshift.processing.media_mill import (
    AudioChannels,
    AudioFormatV2,
    ParamsV3,
    ThumbnailFormat,
    VideoQuality,
)
from goblinshift.processing.media_mill.plan import plan_from_v2, plan_from_v3
from goblinshift.processing.registry import RECIPES

DEFAULTS = {
    "audio_bitrate_kbps": 192,
    "audio_channels": "preserve",
    "audio_format": "wav",
    "audio_sample_rate_hz": None,
    "audio_stream_index": None,
    "contact_sheet": False,
    "extract_audio": True,
    "normalize_loudness": False,
    "thumbnail_count": 1,
    "thumbnail_format": "jpeg",
    "thumbnail_max_side_px": 640,
    "thumbnail_positions_pct": None,
    "transcode_video": False,
    "trim_end_ms": None,
    "trim_start_ms": 0,
    "video_max_height": 720,
    "video_quality": "balanced",
}


@st.composite
def v2_params(draw: st.DrawFn) -> dict[str, object]:
    """Parâmetros válidos da v2, com campos omitidos ao acaso (os defaults entram no catálogo)."""
    extract_audio = draw(st.booleans())
    raw: dict[str, object] = {
        "extract_audio": extract_audio,
        "thumbnail_count": draw(st.sampled_from([1, 3] if not extract_audio else [0, 1, 3])),
    }
    if extract_audio:
        audio_format = draw(st.sampled_from(["wav", "flac", "mp3", "aac", "opus"]))
        raw["audio_format"] = audio_format
        raw["audio_stream_index"] = draw(st.none() | st.integers(min_value=0, max_value=15))
        if audio_format in {"mp3", "aac", "opus"}:
            raw["audio_bitrate_kbps"] = draw(
                st.sampled_from(list(media_mill.BITRATES_KBPS[AudioFormatV2(audio_format)]))
            )
    trim_start = draw(st.integers(min_value=0, max_value=100_000))
    if trim_start > 0:
        raw["trim_start_ms"] = trim_start
    if draw(st.booleans()):
        raw["trim_end_ms"] = draw(st.integers(min_value=trim_start + 1, max_value=300_000))
    return raw


@given(v2_params())
def test_parametros_da_v2_valem_na_v3_com_o_mesmo_plano(raw: dict[str, object]) -> None:
    v2 = CATALOG.resolve("media-mill", 2, raw)
    v3 = CATALOG.resolve("media-mill", 3, v2)
    expected = replace(plan_from_v2(media_mill.params_v2_from_mapping(v2)), v3_details=True)
    assert plan_from_v3(media_mill.params_v3_from_mapping(v3)) == expected


def test_defaults_resolvidos_viram_os_params_v3_da_biblioteca() -> None:
    resolved = CATALOG.resolve("media-mill", 3, {})

    assert resolved == DEFAULTS
    assert media_mill.params_v3_from_mapping(resolved) == ParamsV3()


def test_converte_para_params_v3_da_biblioteca() -> None:
    model = MediaMillV3Parameters.model_validate(
        {
            "audio_format": "mp3",
            "audio_bitrate_kbps": 128,
            "audio_channels": "mono",
            "audio_sample_rate_hz": 44100,
            "normalize_loudness": True,
            "thumbnail_positions_pct": [15, 50, 85],
            "thumbnail_format": "webp",
            "thumbnail_max_side_px": 960,
            "contact_sheet": True,
            "transcode_video": True,
            "video_max_height": 480,
            "video_quality": "high",
            "trim_start_ms": 500,
            "trim_end_ms": 5_000,
        }
    )

    assert model.to_params() == ParamsV3(
        audio_format=AudioFormatV2.MP3,
        audio_bitrate_kbps=128,
        audio_channels=AudioChannels.MONO,
        audio_sample_rate_hz=44100,
        normalize_loudness=True,
        thumbnail_positions_pct=(15, 50, 85),
        thumbnail_format=ThumbnailFormat.WEBP,
        thumbnail_max_side_px=960,
        contact_sheet=True,
        transcode_video=True,
        video_max_height=480,
        video_quality=VideoQuality.HIGH,
        trim_start_ms=500,
        trim_end_ms=5_000,
    )


@pytest.mark.parametrize(
    ("raw", "location"),
    [
        ({"audio_format": "ogg"}, "audio_format"),
        ({"audio_bitrate_kbps": 100}, "audio_bitrate_kbps"),
        ({"audio_bitrate_kbps": True}, "audio_bitrate_kbps"),
        ({"audio_bitrate_kbps": "192"}, "audio_bitrate_kbps"),
        ({"thumbnail_count": 2}, "thumbnail_count"),
        ({"thumbnail_count": True}, "thumbnail_count"),
        ({"thumbnail_count": False}, "thumbnail_count"),
        ({"thumbnail_positions_pct": []}, "thumbnail_positions_pct"),
        ({"thumbnail_positions_pct": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]}, "thumbnail_positions_pct"),
        ({"thumbnail_positions_pct": [-1]}, "thumbnail_positions_pct.0"),
        ({"thumbnail_positions_pct": [101]}, "thumbnail_positions_pct.0"),
        ({"thumbnail_positions_pct": [True]}, "thumbnail_positions_pct.0"),
        ({"thumbnail_positions_pct": "10"}, "thumbnail_positions_pct"),
        ({"thumbnail_format": "avif"}, "thumbnail_format"),
        ({"thumbnail_max_side_px": 500}, "thumbnail_max_side_px"),
        ({"thumbnail_max_side_px": True}, "thumbnail_max_side_px"),
        ({"contact_sheet": "sim"}, "contact_sheet"),
        ({"audio_channels": "5.1"}, "audio_channels"),
        ({"audio_sample_rate_hz": 22050}, "audio_sample_rate_hz"),
        ({"audio_sample_rate_hz": True}, "audio_sample_rate_hz"),
        ({"normalize_loudness": 1}, "normalize_loudness"),
        ({"transcode_video": "sim"}, "transcode_video"),
        ({"video_max_height": 1080}, "video_max_height"),
        ({"video_max_height": True}, "video_max_height"),
        ({"video_quality": "ultra"}, "video_quality"),
        ({"trim_start_ms": -1}, "trim_start_ms"),
        ({"trim_end_ms": 0}, "trim_end_ms"),
        ({"desconhecido": 1}, "desconhecido"),
    ],
)
def test_tipo_ou_valor_errado_e_recusado_no_campo(raw: dict[str, Any], location: str) -> None:
    with pytest.raises(InvalidParametersError) as error:
        CATALOG.resolve("media-mill", 3, raw)
    assert location in [".".join(field.location) for field in error.value.errors]


@pytest.mark.parametrize(
    "raw",
    [
        {"thumbnail_positions_pct": [10, 50], "thumbnail_count": 3},
        {"thumbnail_positions_pct": [10], "thumbnail_count": 0},
        {"thumbnail_positions_pct": [50, 50]},
        {"thumbnail_positions_pct": [80, 20]},
        {"contact_sheet": True},
        {"thumbnail_count": 0, "contact_sheet": True},
        {"thumbnail_positions_pct": [50], "contact_sheet": True},
        {"thumbnail_count": 0, "thumbnail_format": "webp"},
        {"thumbnail_count": 0, "thumbnail_max_side_px": 320},
        {"audio_format": "opus", "audio_sample_rate_hz": 44100},
        {"audio_format": "mp3", "audio_bitrate_kbps": 96},
        {"audio_format": "flac", "audio_bitrate_kbps": 128},
        {"extract_audio": False, "audio_channels": "mono"},
        {"extract_audio": False, "audio_sample_rate_hz": 48000},
        {"extract_audio": False, "normalize_loudness": True},
        {"extract_audio": False, "audio_bitrate_kbps": 128},
        {"transcode_video": False, "video_max_height": 480},
        {"transcode_video": False, "video_quality": "compact"},
        {"extract_audio": False, "thumbnail_count": 0, "transcode_video": False},
        {"trim_start_ms": 2000, "trim_end_ms": 2000},
    ],
)
def test_combinacao_invalida_vira_erro_na_raiz(raw: dict[str, Any]) -> None:
    with pytest.raises(InvalidParametersError) as error:
        CATALOG.resolve("media-mill", 3, raw)
    assert [".".join(field.location) for field in error.value.errors] == [""]


def test_schema_publica_os_novos_campos_limites_e_bitrate_por_formato() -> None:
    schema = CATALOG.get_version("media-mill", 3).parameters_schema()

    assert schema["title"] == "MediaMillV3Parameters"
    assert schema["additionalProperties"] is False
    by_format = {
        rule["if"]["properties"]["audio_format"]["const"]: rule["then"]["properties"][
            "audio_bitrate_kbps"
        ]["enum"]
        for rule in schema["allOf"]
    }
    assert by_format == {
        "mp3": [128, 160, 192, 256, 320],
        "aac": [96, 128, 160, 192, 256],
        "opus": [64, 96, 128, 160, 192],
    }

    properties = schema["properties"]
    assert properties["thumbnail_count"]["enum"] == [0, 1, 3, 6, 9]
    assert properties["thumbnail_format"]["enum"] == ["jpeg", "webp", "png"]
    assert properties["thumbnail_max_side_px"]["enum"] == [320, 640, 960, 1280]
    assert properties["audio_channels"]["enum"] == ["preserve", "mono", "stereo"]
    assert properties["audio_sample_rate_hz"]["anyOf"] == [
        {"enum": [44100, 48000], "type": "integer"},
        {"type": "null"},
    ]
    assert properties["video_max_height"]["enum"] == [360, 480, 720]
    assert properties["video_quality"]["enum"] == ["compact", "balanced", "high"]
    positions_array, positions_null = properties["thumbnail_positions_pct"]["anyOf"]
    assert (positions_array["minItems"], positions_array["maxItems"]) == (1, 9)
    assert positions_array["items"] == {"maximum": 100, "minimum": 0, "type": "integer"}
    assert positions_null == {"type": "null"}


def test_versao_3_tem_implementacao_no_registro() -> None:
    assert ("media-mill", 3) in RECIPES


def test_importar_o_modelo_v3_nao_chama_ffmpeg_nem_carrega_pil() -> None:
    code = (
        "import sys, goblinshift.catalog.media_mill_v3;"
        "forbidden = ('goblinshift.processing.media_mill.recipe',"
        " 'goblinshift.processing.media_mill.commands',"
        " 'goblinshift.processing.media_mill.tools');"
        "has_pil = any(m == 'PIL' or m.startswith('PIL.') for m in sys.modules);"
        "sys.exit(1 if has_pil or any(m in sys.modules for m in forbidden) else 0)"
    )
    # Processo novo para ver o `sys.modules` limpo; o código é a constante acima, sem entrada.
    result = subprocess.run([sys.executable, "-c", code], check=False)  # noqa: S603 - código fixo
    assert result.returncode == 0
