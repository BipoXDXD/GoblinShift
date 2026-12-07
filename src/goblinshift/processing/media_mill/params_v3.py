"""Parâmetros do Media Mill v3: miniaturas, contact sheet, áudio v3 e WebM VP9 (ADR 078).

Superconjunto aditivo da v2: mantém todos os campos e defaults da v2 e acrescenta controles
configuráveis de miniaturas (`thumbnail_count` até 9, `thumbnail_positions_pct`,
`thumbnail_format`, `thumbnail_max_side_px`, `contact_sheet`), áudio (`audio_channels`,
`audio_sample_rate_hz`, `normalize_loudness`) e transcodificação opt-in de vídeo curto para WebM
VP9 (`transcode_video`, `video_max_height`, `video_quality`).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields
from enum import StrEnum

from goblinshift.processing.media_mill.params import DEFAULT_THUMBNAIL_COUNT
from goblinshift.processing.media_mill.params_v2 import (
    BITRATES_KBPS,
    DEFAULT_BITRATE_KBPS,
    LOSSY,
    MAX_TRIM_MS,
    AudioFormatV2,
)
from goblinshift.processing.media_mill.validation import (
    MAX_AUDIO_STREAM_INDEX,
    InvalidParametersError,
    boolean,
    choice,
    integer,
    is_not_integer,
    is_stream_index,
    optional_integer,
)


class ThumbnailFormat(StrEnum):
    JPEG = "jpeg"
    WEBP = "webp"
    PNG = "png"


class AudioChannels(StrEnum):
    PRESERVE = "preserve"
    MONO = "mono"
    STEREO = "stereo"


class VideoQuality(StrEnum):
    COMPACT = "compact"
    BALANCED = "balanced"
    HIGH = "high"


THUMBNAIL_COUNTS_V3 = (0, 1, 3, 6, 9)
THUMBNAIL_MAX_SIDES = (320, 640, 960, 1280)
DEFAULT_THUMBNAIL_MAX_SIDE_PX = 640
MAX_CUSTOM_THUMBNAILS = 9
AUDIO_SAMPLE_RATES = (44_100, 48_000)
OPUS_SAMPLE_RATE_HZ = 48_000
VIDEO_MAX_HEIGHTS = (360, 480, 720)
DEFAULT_VIDEO_MAX_HEIGHT = 720
MAX_TRANSCODE_DURATION_MS = 60_000


@dataclass(frozen=True)
class ParamsV3:
    extract_audio: bool = True
    audio_format: AudioFormatV2 = AudioFormatV2.WAV
    audio_stream_index: int | None = None
    thumbnail_count: int = DEFAULT_THUMBNAIL_COUNT
    audio_bitrate_kbps: int = DEFAULT_BITRATE_KBPS
    trim_start_ms: int = 0
    trim_end_ms: int | None = None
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

    def __post_init__(self) -> None:
        self._validate_thumbnails()
        self._validate_trim()
        self._validate_audio()
        self._validate_video()
        if (
            not self.extract_audio
            and self.effective_thumbnail_count == 0
            and not self.transcode_video
        ):
            raise InvalidParametersError(
                "peça ao menos uma saída: extract_audio, miniaturas ou transcode_video"
            )

    @property
    def effective_thumbnail_count(self) -> int:
        if self.thumbnail_positions_pct is not None:
            return len(self.thumbnail_positions_pct)
        return self.thumbnail_count

    def _validate_thumbnails(self) -> None:
        if is_not_integer(self.thumbnail_count) or self.thumbnail_count not in THUMBNAIL_COUNTS_V3:
            raise InvalidParametersError(
                f"thumbnail_count deve ser um de {THUMBNAIL_COUNTS_V3}"
            )
        if self.thumbnail_positions_pct is not None:
            _validate_positions_pct(self.thumbnail_positions_pct)
            if self.thumbnail_count != DEFAULT_THUMBNAIL_COUNT:
                raise InvalidParametersError(
                    "thumbnail_positions_pct não pode ser combinado com thumbnail_count != 1"
                )
        if (
            is_not_integer(self.thumbnail_max_side_px)
            or self.thumbnail_max_side_px not in THUMBNAIL_MAX_SIDES
        ):
            raise InvalidParametersError(
                f"thumbnail_max_side_px deve ser um de {THUMBNAIL_MAX_SIDES}"
            )
        if self.effective_thumbnail_count == 0:
            self._require_defaults(
                "miniaturas estão desativadas",
                ("thumbnail_format", ThumbnailFormat.JPEG),
                ("thumbnail_max_side_px", DEFAULT_THUMBNAIL_MAX_SIDE_PX),
                ("contact_sheet", False),
            )
        elif self.contact_sheet and self.effective_thumbnail_count < 2:
            raise InvalidParametersError("contact_sheet exige ao menos 2 miniaturas")

    def _validate_trim(self) -> None:
        _require_trim_ms("trim_start_ms", self.trim_start_ms, 0)
        if self.trim_end_ms is not None:
            _require_trim_ms("trim_end_ms", self.trim_end_ms, 1)
            if self.trim_end_ms <= self.trim_start_ms:
                raise InvalidParametersError("trim_end_ms deve ser maior que trim_start_ms")

    def _validate_audio(self) -> None:
        if self.audio_stream_index is not None and not is_stream_index(self.audio_stream_index):
            raise InvalidParametersError(
                f"audio_stream_index deve estar entre 0 e {MAX_AUDIO_STREAM_INDEX}"
            )
        if is_not_integer(self.audio_bitrate_kbps):
            raise InvalidParametersError("audio_bitrate_kbps deve ser inteiro")
        if self.audio_sample_rate_hz is not None and (
            is_not_integer(self.audio_sample_rate_hz)
            or self.audio_sample_rate_hz not in AUDIO_SAMPLE_RATES
        ):
            raise InvalidParametersError(
                f"audio_sample_rate_hz deve ser um de {AUDIO_SAMPLE_RATES}"
            )
        if not self.extract_audio:
            self._require_defaults(
                "extract_audio é false",
                ("audio_format", AudioFormatV2.WAV),
                ("audio_stream_index", None),
                ("audio_bitrate_kbps", DEFAULT_BITRATE_KBPS),
                ("audio_channels", AudioChannels.PRESERVE),
                ("audio_sample_rate_hz", None),
                ("normalize_loudness", False),
            )
            return
        if self.audio_format in LOSSY:
            allowed = BITRATES_KBPS[self.audio_format]
            if self.audio_bitrate_kbps not in allowed:
                raise InvalidParametersError(
                    f"audio_bitrate_kbps deve ser um de {list(allowed)} "
                    f"com audio_format {self.audio_format.value}"
                )
        elif self.audio_bitrate_kbps != DEFAULT_BITRATE_KBPS:
            raise InvalidParametersError(
                f"audio_bitrate_kbps só vale com áudio com perda; "
                f"audio_format é {self.audio_format.value}"
            )
        if (
            self.audio_format is AudioFormatV2.OPUS
            and self.audio_sample_rate_hz is not None
            and self.audio_sample_rate_hz != OPUS_SAMPLE_RATE_HZ
        ):
            raise InvalidParametersError(
                "audio_sample_rate_hz 44100 não vale com audio_format opus; Opus opera a 48000 Hz"
            )

    def _validate_video(self) -> None:
        if is_not_integer(self.video_max_height) or self.video_max_height not in VIDEO_MAX_HEIGHTS:
            raise InvalidParametersError(
                f"video_max_height deve ser um de {VIDEO_MAX_HEIGHTS}"
            )
        if not self.transcode_video:
            self._require_defaults(
                "transcode_video é false",
                ("video_max_height", DEFAULT_VIDEO_MAX_HEIGHT),
                ("video_quality", VideoQuality.BALANCED),
            )

    def _require_defaults(self, reason: str, *options: tuple[str, object]) -> None:
        changed = [name for name, default in options if getattr(self, name) != default]
        if changed:
            raise InvalidParametersError(f"{', '.join(changed)} não vale quando {reason}")


def params_v3_from_mapping(raw: Mapping[str, object]) -> ParamsV3:
    """Converte a configuração decodificada de JSON; recusa campos desconhecidos e tipos errados."""
    unknown = sorted(set(raw) - _KNOWN_OPTIONS)
    if unknown:
        raise InvalidParametersError(f"opções desconhecidas: {unknown}")
    return ParamsV3(
        extract_audio=boolean(raw.get("extract_audio", True), "extract_audio"),
        audio_format=choice(
            raw.get("audio_format", AudioFormatV2.WAV.value), "audio_format", AudioFormatV2
        ),
        audio_stream_index=optional_integer(raw.get("audio_stream_index"), "audio_stream_index"),
        thumbnail_count=integer(
            raw.get("thumbnail_count", DEFAULT_THUMBNAIL_COUNT), "thumbnail_count"
        ),
        audio_bitrate_kbps=integer(
            raw.get("audio_bitrate_kbps", DEFAULT_BITRATE_KBPS), "audio_bitrate_kbps"
        ),
        trim_start_ms=integer(raw.get("trim_start_ms", 0), "trim_start_ms"),
        trim_end_ms=optional_integer(raw.get("trim_end_ms"), "trim_end_ms"),
        thumbnail_positions_pct=_positions_pct(raw.get("thumbnail_positions_pct")),
        thumbnail_format=choice(
            raw.get("thumbnail_format", ThumbnailFormat.JPEG.value),
            "thumbnail_format",
            ThumbnailFormat,
        ),
        thumbnail_max_side_px=integer(
            raw.get("thumbnail_max_side_px", DEFAULT_THUMBNAIL_MAX_SIDE_PX),
            "thumbnail_max_side_px",
        ),
        contact_sheet=boolean(raw.get("contact_sheet", False), "contact_sheet"),
        audio_channels=choice(
            raw.get("audio_channels", AudioChannels.PRESERVE.value),
            "audio_channels",
            AudioChannels,
        ),
        audio_sample_rate_hz=optional_integer(
            raw.get("audio_sample_rate_hz"), "audio_sample_rate_hz"
        ),
        normalize_loudness=boolean(raw.get("normalize_loudness", False), "normalize_loudness"),
        transcode_video=boolean(raw.get("transcode_video", False), "transcode_video"),
        video_max_height=integer(
            raw.get("video_max_height", DEFAULT_VIDEO_MAX_HEIGHT), "video_max_height"
        ),
        video_quality=choice(
            raw.get("video_quality", VideoQuality.BALANCED.value),
            "video_quality",
            VideoQuality,
        ),
    )


_KNOWN_OPTIONS = frozenset(field.name for field in fields(ParamsV3))


def _positions_pct(raw: object) -> tuple[int, ...] | None:
    if raw is None:
        return None
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes, bytearray)):
        raise InvalidParametersError("thumbnail_positions_pct deve ser uma lista de inteiros")
    return tuple(integer(entry, "thumbnail_positions_pct") for entry in raw)


def _validate_positions_pct(positions: tuple[int, ...]) -> None:
    if not 1 <= len(positions) <= MAX_CUSTOM_THUMBNAILS:
        raise InvalidParametersError(
            f"thumbnail_positions_pct deve ter entre 1 e {MAX_CUSTOM_THUMBNAILS} posições"
        )
    previous = -1
    for value in positions:
        if is_not_integer(value) or not 0 <= value <= 100:
            raise InvalidParametersError(
                "thumbnail_positions_pct deve conter inteiros entre 0 e 100"
            )
        if value <= previous:
            raise InvalidParametersError(
                "thumbnail_positions_pct deve ser estritamente crescente"
            )
        previous = value


def _require_trim_ms(option: str, value: int, minimum: int) -> None:
    if is_not_integer(value):
        raise InvalidParametersError(f"{option} deve ser inteiro")
    if not minimum <= value <= MAX_TRIM_MS:
        raise InvalidParametersError(f"{option} deve estar entre {minimum} e {MAX_TRIM_MS}")
