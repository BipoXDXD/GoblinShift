"""Parâmetros e plano do Media Mill v3 (ADR 078)."""

import subprocess
import sys
from collections.abc import Mapping

import pytest

from goblinshift.processing import media_mill
from goblinshift.processing.media_mill import (
    AUDIO_SAMPLE_RATES,
    DEFAULT_THUMBNAIL_MAX_SIDE_PX,
    DEFAULT_VIDEO_MAX_HEIGHT,
    MAX_TRANSCODE_DURATION_MS,
    THUMBNAIL_COUNTS_V3,
    THUMBNAIL_MAX_SIDES,
    VIDEO_MAX_HEIGHTS,
    AudioChannels,
    AudioFormatV2,
    InvalidParametersError,
    ParamsV3,
    ThumbnailFormat,
    VideoQuality,
    params_v3_from_mapping,
)
from goblinshift.processing.media_mill.plan import MillPlan, plan_from_v3


def test_version_3_exportada_sem_quebrar_v1_e_v2() -> None:
    assert (
        media_mill.VERSION,
        media_mill.VERSION_1,
        media_mill.VERSION_2,
        media_mill.VERSION_3,
    ) == (1, 1, 2, 3)


def test_constantes_fechadas_da_v3() -> None:
    assert THUMBNAIL_COUNTS_V3 == (0, 1, 3, 6, 9)
    assert THUMBNAIL_MAX_SIDES == (320, 640, 960, 1280)
    assert AUDIO_SAMPLE_RATES == (44_100, 48_000)
    assert VIDEO_MAX_HEIGHTS == (360, 480, 720)
    assert MAX_TRANSCODE_DURATION_MS == 60_000


def test_defaults_da_v3_sao_aditivos_sobre_a_v2() -> None:
    assert params_v3_from_mapping({}) == ParamsV3(
        extract_audio=True,
        audio_format=AudioFormatV2.WAV,
        audio_stream_index=None,
        thumbnail_count=1,
        audio_bitrate_kbps=192,
        trim_start_ms=0,
        trim_end_ms=None,
        thumbnail_positions_pct=None,
        thumbnail_format=ThumbnailFormat.JPEG,
        thumbnail_max_side_px=DEFAULT_THUMBNAIL_MAX_SIDE_PX,
        contact_sheet=False,
        audio_channels=AudioChannels.PRESERVE,
        audio_sample_rate_hz=None,
        normalize_loudness=False,
        transcode_video=False,
        video_max_height=DEFAULT_VIDEO_MAX_HEIGHT,
        video_quality=VideoQuality.BALANCED,
    )


def test_plano_da_v3_ativa_v2_e_v3_details_e_posicoes_padrao() -> None:
    params = params_v3_from_mapping(
        {
            "audio_format": "mp3",
            "audio_bitrate_kbps": 128,
            "audio_channels": "mono",
            "audio_sample_rate_hz": 44100,
            "normalize_loudness": True,
            "thumbnail_count": 9,
            "thumbnail_format": "webp",
            "thumbnail_max_side_px": 960,
            "contact_sheet": True,
            "transcode_video": True,
            "video_max_height": 480,
            "video_quality": "high",
            "trim_start_ms": 200,
            "trim_end_ms": 5000,
        }
    )

    plan = plan_from_v3(params)

    assert isinstance(plan, MillPlan)
    assert plan.v2_details is True
    assert plan.v3_details is True
    assert plan.resolved_thumbnail_positions_pct() == (10, 20, 30, 40, 50, 60, 70, 80, 90)
    assert plan.thumbnail_format is ThumbnailFormat.WEBP
    assert plan.thumbnail_max_side_px == 960
    assert plan.contact_sheet is True
    assert plan.audio_channels is AudioChannels.MONO
    assert plan.audio_sample_rate_hz == 44100
    assert plan.normalize_loudness is True
    assert plan.transcode_video is True
    assert plan.video_max_height == 480
    assert plan.video_quality is VideoQuality.HIGH


def test_posicoes_customizadas_prevalecem_no_plano() -> None:
    plan = plan_from_v3(params_v3_from_mapping({"thumbnail_positions_pct": [5, 50, 95]}))
    assert plan.resolved_thumbnail_positions_pct() == (5, 50, 95)


@pytest.mark.parametrize(
    ("count", "expected"),
    [
        (0, ()),
        (1, (10,)),
        (3, (10, 50, 90)),
        (6, (10, 26, 42, 58, 74, 90)),
        (9, (10, 20, 30, 40, 50, 60, 70, 80, 90)),
    ],
)
def test_posicoes_padrao_para_cada_thumbnail_count(count: int, expected: tuple[int, ...]) -> None:
    plan = plan_from_v3(params_v3_from_mapping({"thumbnail_count": count}))
    assert plan.resolved_thumbnail_positions_pct() == expected


@pytest.mark.parametrize(
    ("raw", "field"),
    [
        # Miniaturas e posições
        ({"thumbnail_count": 2}, "thumbnail_count"),
        ({"thumbnail_count": 4}, "thumbnail_count"),
        ({"thumbnail_count": True}, "thumbnail_count"),
        ({"thumbnail_positions_pct": []}, "thumbnail_positions_pct"),
        ({"thumbnail_positions_pct": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]}, "thumbnail_positions_pct"),
        ({"thumbnail_positions_pct": [-1, 50]}, "thumbnail_positions_pct"),
        ({"thumbnail_positions_pct": [10, 101]}, "thumbnail_positions_pct"),
        ({"thumbnail_positions_pct": [10, 10]}, "thumbnail_positions_pct"),
        ({"thumbnail_positions_pct": [50, 10]}, "thumbnail_positions_pct"),
        ({"thumbnail_positions_pct": [True]}, "thumbnail_positions_pct"),
        ({"thumbnail_positions_pct": "10,50"}, "thumbnail_positions_pct"),
        ({"thumbnail_positions_pct": [10, 50], "thumbnail_count": 3}, "thumbnail_positions_pct"),
        ({"thumbnail_positions_pct": [10], "thumbnail_count": 0}, "thumbnail_positions_pct"),
        ({"thumbnail_format": "avif"}, "thumbnail_format"),
        ({"thumbnail_max_side_px": 500}, "thumbnail_max_side_px"),
        ({"thumbnail_max_side_px": True}, "thumbnail_max_side_px"),
        ({"contact_sheet": True}, "contact_sheet"),
        ({"thumbnail_count": 0, "contact_sheet": True}, "contact_sheet"),
        ({"thumbnail_positions_pct": [50], "contact_sheet": True}, "contact_sheet"),
        ({"thumbnail_count": 0, "thumbnail_format": "webp"}, "thumbnail_format"),
        ({"thumbnail_count": 0, "thumbnail_max_side_px": 320}, "thumbnail_max_side_px"),
        # Áudio
        ({"audio_format": "opus", "audio_sample_rate_hz": 44100}, "audio_sample_rate_hz"),
        ({"audio_sample_rate_hz": 22050}, "audio_sample_rate_hz"),
        ({"audio_sample_rate_hz": True}, "audio_sample_rate_hz"),
        ({"audio_channels": "5.1"}, "audio_channels"),
        ({"extract_audio": False, "audio_channels": "mono"}, "audio_channels"),
        ({"extract_audio": False, "audio_sample_rate_hz": 48000}, "audio_sample_rate_hz"),
        ({"extract_audio": False, "normalize_loudness": True}, "normalize_loudness"),
        ({"extract_audio": False, "audio_format": "mp3"}, "audio_format"),
        ({"extract_audio": False, "audio_bitrate_kbps": 128}, "audio_bitrate_kbps"),
        ({"extract_audio": False, "audio_stream_index": 0}, "audio_stream_index"),
        # Transcodificação de vídeo
        ({"video_max_height": 1080}, "video_max_height"),
        ({"video_max_height": True}, "video_max_height"),
        ({"video_quality": "ultra"}, "video_quality"),
        ({"transcode_video": False, "video_max_height": 480}, "video_max_height"),
        ({"transcode_video": False, "video_quality": "compact"}, "video_quality"),
        # Nenhuma saída ativa
        ({"extract_audio": False, "thumbnail_count": 0, "transcode_video": False}, "extract_audio"),
        # Desconhecido e trim inválido
        ({"desconhecido": 1}, "desconhecido"),
        ({"trim_start_ms": 5000, "trim_end_ms": 5000}, "trim_end_ms"),
    ],
)
def test_combinacao_invalida_da_v3_e_recusada(raw: Mapping[str, object], field: str) -> None:
    with pytest.raises(InvalidParametersError, match=field):
        params_v3_from_mapping(raw)


@pytest.mark.parametrize(
    "raw",
    [
        {"thumbnail_count": 6, "thumbnail_format": "png", "thumbnail_max_side_px": 1280},
        {"thumbnail_count": 9, "thumbnail_format": "webp", "contact_sheet": True},
        {"thumbnail_positions_pct": [0, 25, 50, 75, 100], "contact_sheet": True},
        {"thumbnail_positions_pct": [42], "thumbnail_max_side_px": 320},
        {"audio_format": "opus", "audio_sample_rate_hz": 48000, "audio_channels": "mono"},
        {"audio_format": "wav", "audio_sample_rate_hz": 48000, "normalize_loudness": True},
        {"audio_format": "flac", "audio_sample_rate_hz": 44100, "audio_channels": "stereo"},
        {
            "extract_audio": False,
            "thumbnail_count": 0,
            "transcode_video": True,
            "video_max_height": 360,
            "video_quality": "compact",
        },
        {"transcode_video": True, "video_max_height": 720, "video_quality": "high"},
    ],
)
def test_combinacao_valida_da_v3_e_aceita(raw: Mapping[str, object]) -> None:
    params_v3_from_mapping(raw)


def test_pacote_media_mill_nao_importa_pillow_nem_subprocesso_na_api() -> None:
    code = (
        "import sys, goblinshift.processing.media_mill; "
        "assert 'PIL' not in sys.modules; "
        "assert 'goblinshift.processing.media_mill.commands' not in sys.modules; "
        "assert 'goblinshift.processing.media_mill.recipe' not in sys.modules"
    )
    completed = subprocess.run(  # noqa: S603 - interpretador atual, sem shell
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, check=False
    )
    assert completed.returncode == 0, completed.stderr
