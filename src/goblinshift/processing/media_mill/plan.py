"""O plano interno do Media Mill: tudo o que o pipeline precisa, sem o FFmpeg.

`_Mill` (em `recipe.py`) roda um `MillPlan`; v1, v2 e v3 são adapters finos que montam o plano a
partir dos parâmetros de cada versão. A variação entre versões é dado (formato, bitrate, trecho,
opções de v3), não algoritmo: por isso um plano congelado e `match` sobre os enums, sem hierarquia
de classes.
"""

from dataclasses import dataclass

from goblinshift.processing.media_mill.params import Params
from goblinshift.processing.media_mill.params_v2 import (
    DEFAULT_BITRATE_KBPS,
    AudioFormatV2,
    ParamsV2,
)
from goblinshift.processing.media_mill.params_v3 import (
    DEFAULT_THUMBNAIL_MAX_SIDE_PX,
    DEFAULT_VIDEO_MAX_HEIGHT,
    AudioChannels,
    ParamsV3,
    ThumbnailFormat,
    VideoQuality,
)

_THUMBNAIL_POSITIONS_BY_COUNT: dict[int, tuple[int, ...]] = {
    0: (),
    1: (10,),
    3: (10, 50, 90),
    6: (10, 26, 42, 58, 74, 90),
    9: (10, 20, 30, 40, 50, 60, 70, 80, 90),
}


@dataclass(frozen=True)
class MillPlan:
    extract_audio: bool
    audio_format: AudioFormatV2
    audio_bitrate_kbps: int
    audio_stream_index: int | None
    thumbnail_count: int
    trim_start_ms: int
    trim_end_ms: int | None  # None: até o fim do vídeo
    # A v1 está congelada (1.6): os `details` dela não ganham taxa de saída, bitrate nem trecho.
    v2_details: bool = False
    v3_details: bool = False
    thumbnail_positions_pct: tuple[int, ...] | None = None
    thumbnail_format: ThumbnailFormat = ThumbnailFormat.JPEG
    thumbnail_max_side_px: int = DEFAULT_THUMBNAIL_MAX_SIDE_PX
    contact_sheet: bool = False
    audio_channels: AudioChannels = AudioChannels.PRESERVE
    audio_sample_rate_hz: int | None = None
    normalize_loudness: bool = False
    transcode_video: bool = False
    video_max_height: int = DEFAULT_VIDEO_MAX_HEIGHT
    video_quality: VideoQuality = VideoQuality.BALANCED

    @property
    def trimmed(self) -> bool:
        return self.trim_start_ms > 0 or self.trim_end_ms is not None

    def resolved_thumbnail_positions_pct(self) -> tuple[int, ...]:
        if self.thumbnail_positions_pct is not None:
            return self.thumbnail_positions_pct
        return _THUMBNAIL_POSITIONS_BY_COUNT[self.thumbnail_count]


def plan_from_v1(params: Params) -> MillPlan:
    return MillPlan(
        extract_audio=params.extract_audio,
        audio_format=AudioFormatV2(params.audio_format.value),
        audio_bitrate_kbps=DEFAULT_BITRATE_KBPS,
        audio_stream_index=params.audio_stream_index,
        thumbnail_count=params.thumbnail_count,
        trim_start_ms=0,
        trim_end_ms=None,
    )


def plan_from_v2(params: ParamsV2) -> MillPlan:
    return MillPlan(
        extract_audio=params.extract_audio,
        audio_format=params.audio_format,
        audio_bitrate_kbps=params.audio_bitrate_kbps,
        audio_stream_index=params.audio_stream_index,
        thumbnail_count=params.thumbnail_count,
        trim_start_ms=params.trim_start_ms,
        trim_end_ms=params.trim_end_ms,
        v2_details=True,
    )


def plan_from_v3(params: ParamsV3) -> MillPlan:
    return MillPlan(
        extract_audio=params.extract_audio,
        audio_format=params.audio_format,
        audio_bitrate_kbps=params.audio_bitrate_kbps,
        audio_stream_index=params.audio_stream_index,
        thumbnail_count=params.thumbnail_count,
        trim_start_ms=params.trim_start_ms,
        trim_end_ms=params.trim_end_ms,
        v2_details=True,
        v3_details=True,
        thumbnail_positions_pct=params.thumbnail_positions_pct,
        thumbnail_format=params.thumbnail_format,
        thumbnail_max_side_px=params.thumbnail_max_side_px,
        contact_sheet=params.contact_sheet,
        audio_channels=params.audio_channels,
        audio_sample_rate_hz=params.audio_sample_rate_hz,
        normalize_loudness=params.normalize_loudness,
        transcode_video=params.transcode_video,
        video_max_height=params.video_max_height,
        video_quality=params.video_quality,
    )
