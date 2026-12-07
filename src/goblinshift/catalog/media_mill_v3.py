"""Parâmetros do media-mill v3 como modelo Pydantic estrito (ADR 078).

Superconjunto aditivo da v2: mantém todos os campos e defaults da v2 e acrescenta controles
configuráveis de miniaturas (`thumbnail_count` até 9, `thumbnail_positions_pct`,
`thumbnail_format`, `thumbnail_max_side_px`, `contact_sheet`), áudio (`audio_channels`,
`audio_sample_rate_hz`, `normalize_loudness`) e transcodificação opt-in de vídeo curto para WebM
VP9 (`transcode_video`, `video_max_height`, `video_quality`).

As regras moram em `processing.media_mill.ParamsV3`, que o validador do modelo inteiro chama, para
não haver duas fontes. O bitrate aceito por formato também sai no schema, como `allOf` de
`if`/`then` do JSON Schema padrão.

Importa só o `__init__` do pacote da receita, que não chama o FFmpeg nem carrega o PIL.
"""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, Strict, field_validator, model_validator

from goblinshift.catalog.media_mill_v2 import BitrateKbps, _bitrate_by_format
from goblinshift.processing.media_mill import (
    MAX_AUDIO_STREAM_INDEX,
    MAX_TRIM_MS,
    AudioChannels,
    AudioFormatV2,
    InvalidParametersError,
    ParamsV3,
    ThumbnailFormat,
    VideoQuality,
)

type ThumbnailCountV3 = Literal[0, 1, 3, 6, 9]
type ThumbnailMaxSidePx = Literal[320, 640, 960, 1280]
type AudioSampleRateHz = Literal[44100, 48000]
type VideoMaxHeight = Literal[360, 480, 720]


class MediaMillV3Parameters(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        frozen=True,
        title="MediaMillV3Parameters",
        json_schema_extra=_bitrate_by_format,
    )

    extract_audio: bool = True
    # Enums chegam como o texto do JSON; o modo estrito do Pydantic só aceitaria a instância.
    audio_format: Annotated[AudioFormatV2, Strict(False)] = AudioFormatV2.WAV
    audio_stream_index: Annotated[int, Field(ge=0, le=MAX_AUDIO_STREAM_INDEX)] | None = None
    thumbnail_count: ThumbnailCountV3 = 1
    audio_bitrate_kbps: BitrateKbps = 192  # DEFAULT_BITRATE_KBPS; o Literal pede o valor literal
    trim_start_ms: Annotated[int, Field(ge=0, le=MAX_TRIM_MS)] = 0
    trim_end_ms: Annotated[int, Field(ge=1, le=MAX_TRIM_MS)] | None = None
    thumbnail_positions_pct: list[Annotated[int, Field(ge=0, le=100)]] | None = Field(
        default=None, min_length=1, max_length=9
    )
    thumbnail_format: Annotated[ThumbnailFormat, Strict(False)] = ThumbnailFormat.JPEG
    thumbnail_max_side_px: ThumbnailMaxSidePx = 640
    contact_sheet: bool = False
    audio_channels: Annotated[AudioChannels, Strict(False)] = AudioChannels.PRESERVE
    audio_sample_rate_hz: AudioSampleRateHz | None = None
    normalize_loudness: bool = False
    transcode_video: bool = False
    video_max_height: VideoMaxHeight = 720
    video_quality: Annotated[VideoQuality, Strict(False)] = VideoQuality.BALANCED

    @field_validator(
        "thumbnail_count",
        "audio_bitrate_kbps",
        "thumbnail_max_side_px",
        "audio_sample_rate_hz",
        "video_max_height",
        mode="before",
    )
    @classmethod
    def _boolean_is_not_a_number(cls, value: object) -> object:
        # O Literal compara por igualdade, e `True == 1` / `False == 0` em Python; booleano não é
        # número.
        if isinstance(value, bool):
            raise ValueError("deve ser inteiro")
        return value

    @model_validator(mode="after")
    def _whole_configuration_rules(self) -> Self:
        try:
            self.to_params()
        except InvalidParametersError as error:
            raise ValueError(str(error)) from None
        return self

    def to_params(self) -> ParamsV3:
        return ParamsV3(
            extract_audio=self.extract_audio,
            audio_format=self.audio_format,
            audio_stream_index=self.audio_stream_index,
            thumbnail_count=self.thumbnail_count,
            audio_bitrate_kbps=self.audio_bitrate_kbps,
            trim_start_ms=self.trim_start_ms,
            trim_end_ms=self.trim_end_ms,
            thumbnail_positions_pct=(
                None
                if self.thumbnail_positions_pct is None
                else tuple(self.thumbnail_positions_pct)
            ),
            thumbnail_format=self.thumbnail_format,
            thumbnail_max_side_px=self.thumbnail_max_side_px,
            contact_sheet=self.contact_sheet,
            audio_channels=self.audio_channels,
            audio_sample_rate_hz=self.audio_sample_rate_hz,
            normalize_loudness=self.normalize_loudness,
            transcode_video=self.transcode_video,
            video_max_height=self.video_max_height,
            video_quality=self.video_quality,
        )
