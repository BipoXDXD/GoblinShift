"""Receita media-mill, versões 1, 2 e 3 (docs/GoblinShiftPlan.md, 1.5; ADR 036, 063, 078).

Por vídeo: assinatura → ffprobe → allowlist e limites → áudio, miniaturas/contact sheet e
transcodificação WebM VP9 no rascunho → cópia para `out/`. Tudo o que um vídeo produz fica no
rascunho até o último passo dar certo: um vídeo recusado no meio não deixa saída órfã em `out/`,
que a coleta do worker recusaria por não estar no relatório.

Um vídeo recusado vira `ItemRejected` e o lote continua (1.1). Cada vídeo tem prazo próprio
(`CallTimeouts.video_s`): passar dele recusa só aquele vídeo, e o resto do orçamento fica para os
outros. Esgotar o orçamento da execução é falha da execução inteira (`RESOURCE_LIMIT_EXCEEDED`), e
a cópia para `out/` fica fora da tradução de erros: um `ENOSPC` ou `OUTPUT_LIMIT_EXCEEDED` derruba
a execução em vez de virar rejeição.

As três versões rodam o mesmo pipeline, `_Mill`, sobre um `MillPlan` (`plan.py`): um conserto de
segurança vale para todas de uma vez. `MediaMillV1`, `MediaMillV2` e `MediaMillV3` só montam o
plano.
"""

import io
import math
import shutil
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from goblinshift.processing.media_mill.commands import (
    VIDEO_CRF,
    AudioEncoding,
    Box,
    LoudnormMetrics,
    Source,
    audio_argv,
    encoding_for,
    last_frame_before_argv,
    probe_argv,
    read_log,
    thumbnail_argv,
    transcode_video_argv,
)
from goblinshift.processing.media_mill.limits import MAX_INPUTS, Limits
from goblinshift.processing.media_mill.params import Params
from goblinshift.processing.media_mill.params_v2 import LOSSY, ParamsV2
from goblinshift.processing.media_mill.params_v3 import (
    MAX_TRANSCODE_DURATION_MS,
    AudioChannels,
    ParamsV3,
    ThumbnailFormat,
)
from goblinshift.processing.media_mill.plan import (
    MillPlan,
    plan_from_v1,
    plan_from_v2,
    plan_from_v3,
)
from goblinshift.processing.media_mill.probe import (
    Inspected,
    inspect,
    parse_probe,
    require_audio_within_duration,
    require_dimensions_within,
    require_observed_frame_rate,
)
from goblinshift.processing.media_mill.rejection import MediaRejected, RejectionCode
from goblinshift.processing.media_mill.signature import HEADER_BYTES, detect_container
from goblinshift.processing.media_mill.tools import (
    CHILD_FILE_SIZE_BYTES,
    DEFAULT_BUDGET_S,
    MIB,
    Outcome,
    TimeBudget,
    Tools,
    ToolTimeoutError,
    budget_exhausted,
    run_tool,
)
from goblinshift.processing.names import safe_stem
from goblinshift.processing.previews import PendingPreview, process_each, report_with_previews
from goblinshift.processing.recipe import (
    DetailValue,
    InputFile,
    ItemNoticeCode,
    ItemOk,
    ItemRejected,
    ItemWarningCode,
    OutputDir,
    OutputGroup,
    OutputRole,
    Progress,
    Report,
    ReportWarning,
    require_max_inputs,
)

FALLBACK_STEM = "video"
AUDIO_BIT_DEPTH = 16
COPY_CHUNK_BYTES = 1024 * 1024
# A saída do ffprobe descreve no máximo 16 faixas: alguns KiB. Acima disto, não é vídeo comum.
PROBE_OUTPUT_MAX_BYTES = 1024 * 1024
# O áudio sai cortado, em amostras, na duração aceita mais esta margem: um quadro que começa depois
# da duração aceita recusa o vídeo, e a margem garante que, se a faixa passa dela, o corte ainda o
# registra.
AUDIO_CUT_MARGIN_S = 1.0
MS_PER_S = 1000
PREVIEW_MAX_SIDE_PX = 640
THUMBNAIL_JPEG_QUALITY = 90
THUMBNAIL_WEBP_QUALITY = 85
THUMBNAIL_WEBP_METHOD = 4
THUMBNAIL_PNG_COMPRESS_LEVEL = 6
_THUMBNAIL_EXTENSIONS: dict[ThumbnailFormat, str] = {
    ThumbnailFormat.JPEG: ".jpg",
    ThumbnailFormat.WEBP: ".webp",
    ThumbnailFormat.PNG: ".png",
}


@dataclass(frozen=True)
class CallTimeouts:
    """Teto de cada chamada e de cada vídeo (s); todos descontam também do orçamento da execução.

    Passar do teto da chamada recusa só aquele vídeo (`MEDIA_TOO_LARGE`): um GOP enorme, com um
    keyframe só em 300 s de 1080p60, faz a busca precisa da miniatura decodificar milhares de
    quadros. `video_s` corta a soma em 180 s, para um vídeo hostil deixar orçamento para os outros
    (ADR 036, ADR 078). Esgotar o orçamento da execução falha a execução inteira
    (`RESOURCE_LIMIT_EXCEEDED`).
    """

    probe_s: float = 20
    audio_s: float = 60
    thumbnail_s: float = 60
    transcode_s: float = 120.0
    video_s: float = 180


@dataclass(frozen=True)
class _Settings:
    limits: Limits
    max_inputs: int
    tools: Tools | None
    budget_s: float
    clock: Callable[[], float]
    timeouts: CallTimeouts


class MediaMillV1:
    def __init__(
        self,
        limits: Limits | None = None,
        max_inputs: int = MAX_INPUTS,
        tools: Tools | None = None,
        budget_s: float = DEFAULT_BUDGET_S,
        clock: Callable[[], float] = time.monotonic,
        timeouts: CallTimeouts | None = None,
    ) -> None:
        self._settings = _Settings(
            limits or Limits(), max_inputs, tools, budget_s, clock, timeouts or CallTimeouts()
        )

    def run(
        self, params: Params, inputs: Sequence[InputFile], out: OutputDir, progress: Progress
    ) -> Report:
        return _mill_all(plan_from_v1(params), inputs, out, progress, self._settings)


class MediaMillV2:
    def __init__(
        self,
        limits: Limits | None = None,
        max_inputs: int = MAX_INPUTS,
        tools: Tools | None = None,
        budget_s: float = DEFAULT_BUDGET_S,
        clock: Callable[[], float] = time.monotonic,
        timeouts: CallTimeouts | None = None,
    ) -> None:
        self._settings = _Settings(
            limits or Limits(), max_inputs, tools, budget_s, clock, timeouts or CallTimeouts()
        )

    def run(
        self, params: ParamsV2, inputs: Sequence[InputFile], out: OutputDir, progress: Progress
    ) -> Report:
        return _mill_all(plan_from_v2(params), inputs, out, progress, self._settings)


class MediaMillV3:
    def __init__(
        self,
        limits: Limits | None = None,
        max_inputs: int = MAX_INPUTS,
        tools: Tools | None = None,
        budget_s: float = DEFAULT_BUDGET_S,
        clock: Callable[[], float] = time.monotonic,
        timeouts: CallTimeouts | None = None,
    ) -> None:
        self._settings = _Settings(
            limits or Limits(), max_inputs, tools, budget_s, clock, timeouts or CallTimeouts()
        )

    def run(
        self, params: ParamsV3, inputs: Sequence[InputFile], out: OutputDir, progress: Progress
    ) -> Report:
        return _mill_all(plan_from_v3(params), inputs, out, progress, self._settings)


def _mill_all(
    plan: MillPlan,
    inputs: Sequence[InputFile],
    out: OutputDir,
    progress: Progress,
    settings: _Settings,
) -> Report:
    """O pipeline das três versões sobre o plano."""
    require_max_inputs(inputs, settings.max_inputs, "vídeos")
    tools = settings.tools or Tools.discover()
    budget = TimeBudget(settings.budget_s, settings.clock)
    # O diretório de rascunho vem de `tempfile.tempdir`, que o executor aponta para a área de
    # trabalho da tentativa (a raiz do container é somente leitura).
    with tempfile.TemporaryDirectory(prefix="media-mill-") as scratch:

        def mill_one(source: InputFile, pending: list[PendingPreview]) -> ItemOk | ItemRejected:
            work = Path(scratch, f"{source.position:04}")
            # Prazo próprio de cada vídeo, criado aqui: um vídeo hostil não gasta o dos outros.
            video = TimeBudget(settings.timeouts.video_s, settings.clock)
            runner = _Runner(tools, budget, settings.timeouts, work, video=video)
            return _Mill(runner, settings.limits, plan).process(source, out, pending)

        processed = process_each(inputs, mill_one, progress)
    details: dict[str, DetailValue] = {
        "audio_bit_depth": AUDIO_BIT_DEPTH,
        "thumbnail_max_side_px": (
            plan.thumbnail_max_side_px if plan.v3_details else settings.limits.thumbnail_max_side_px
        ),
    }
    # Fora do `with`: os previews são gravados depois que o rascunho sai.
    return report_with_previews(processed, out, details=details)


@dataclass(frozen=True)
class _Window:
    """Trecho efetivo do vídeo, em segundos do contêiner."""

    start_s: float
    end_s: float
    # Sem fim pedido, ou fim ajustado à duração: o áudio é cortado na duração mais a margem e
    # conferido contra ela, como na v1.
    to_end: bool
    clamped: bool  # o fim pedido passava da duração


@dataclass(frozen=True)
class _Audio:
    path: Path
    encoding: AudioEncoding
    channels: int
    already_mono: bool = False
    loudnorm: LoudnormMetrics | None = None


@dataclass(frozen=True)
class _Thumbnail:
    label: str  # "10", "50", "90" etc. (por cento da duração)
    path: Path
    jpeg_path: Path
    requested_s: float
    effective_s: float
    before_target: bool  # nenhum quadro em ou depois do alvo: usado o último anterior


@dataclass(frozen=True)
class _ContactSheet:
    path: Path
    cols: int
    rows: int
    width: int
    height: int


@dataclass(frozen=True)
class _TranscodedVideo:
    path: Path
    box: Box
    has_audio: bool


@dataclass
class _Converted:
    media: Inspected
    window: _Window
    audio: _Audio | None = None
    thumbnails: list[_Thumbnail] = field(default_factory=list)
    thumbnail_box: Box | None = None
    contact_sheet: _ContactSheet | None = None
    video: _TranscodedVideo | None = None


class _Runner:
    """Roda as ferramentas de um vídeo no rascunho dele, com o teto da chamada, o prazo do vídeo e
    o orçamento da execução."""

    def __init__(
        self,
        tools: Tools,
        budget: TimeBudget,
        timeouts: CallTimeouts,
        work: Path,
        *,
        video: TimeBudget,
    ) -> None:
        self.tools = tools
        self.timeouts = timeouts
        self.work = work
        self._budget = budget
        self._video = video

    def run(self, argv: Sequence[str], *, cap_s: float, name: str) -> Outcome:
        video_remaining = self._video.remaining()
        if video_remaining <= 0:
            raise self._video_too_long()
        limit = min(cap_s, video_remaining)
        timeout_s = self._budget.timeout(limit)
        try:
            outcome = run_tool(argv, timeout_s=timeout_s, scratch=self.work, name=name)
        except ToolTimeoutError:
            # Quem cortou o prazo decide: o orçamento da execução, o prazo do vídeo ou a etapa.
            if timeout_s < limit:
                raise budget_exhausted() from None
            if limit < cap_s:
                raise self._video_too_long() from None
            raise MediaRejected(
                RejectionCode.MEDIA_TOO_LARGE,
                f"processar este vídeo passou de {cap_s:g} s numa etapa ({name})",
            ) from None
        # Saída ou log acima do `RLIMIT_FSIZE` (milhões de quadros minúsculos no `showinfo`) é
        # tamanho, não dano: a recusa vem antes de quem chamou olhar `succeeded`.
        if outcome.file_size_exceeded:
            raise MediaRejected(
                RejectionCode.MEDIA_TOO_LARGE,
                f"processar este vídeo gravou mais de {CHILD_FILE_SIZE_BYTES // MIB} MiB "
                f"numa etapa ({name})",
            )
        return outcome

    def _video_too_long(self) -> MediaRejected:
        return MediaRejected(
            RejectionCode.MEDIA_TOO_LARGE,
            f"processar este vídeo passou de {self.timeouts.video_s:g} s no total",
        )


class _Mill:
    """Um vídeo: inspeção e conversões no rascunho próprio, depois a cópia para `out/`."""

    def __init__(self, runner: _Runner, limits: Limits, plan: MillPlan) -> None:
        self._runner = runner
        self._tools = runner.tools
        self._timeouts = runner.timeouts
        self._work = runner.work
        self._limits = limits
        self._plan = plan

    def process(
        self, source: InputFile, out: OutputDir, pending: list[PendingPreview]
    ) -> ItemOk | ItemRejected:
        self._work.mkdir()
        try:
            try:
                converted = self._convert(source)
            except MediaRejected as rejection:
                return ItemRejected(source.position, rejection.code, rejection.reason)
            return _publish(converted, source, self._plan, out, pending)
        finally:
            shutil.rmtree(self._work)

    def _convert(self, source: InputFile) -> _Converted:
        media_source = Source(source.path, detect_container(_header(source.path)))
        media = self._inspect(media_source)
        window = _window(self._plan, media)
        if self._plan.transcode_video:
            effective_ms = _ms(window.end_s - window.start_s)
            if effective_ms > MAX_TRANSCODE_DURATION_MS:
                raise MediaRejected(
                    RejectionCode.VIDEO_TRANSCODE_TOO_LONG,
                    f"a transcodificação aceita até {MAX_TRANSCODE_DURATION_MS // MS_PER_S} s; "
                    f"o trecho efetivo tem {effective_ms / MS_PER_S:.3f} s",
                )
        converted = _Converted(media, window)
        if self._plan.extract_audio and media.audio is not None:
            converted.audio = self._extract_audio(media_source, media, window)
        positions = self._plan.resolved_thumbnail_positions_pct()
        if positions:
            max_side = (
                self._plan.thumbnail_max_side_px
                if self._plan.v3_details
                else self._limits.thumbnail_max_side_px
            )
            converted.thumbnail_box = _fit(media, max_side)
            span_s = self._thumbnail_span_s(media, window)
            converted.thumbnails = [
                self._thumbnail(
                    media_source,
                    pct,
                    window.start_s + (pct / 100) * span_s,
                    converted.thumbnail_box,
                )
                for pct in positions
            ]
            if self._plan.contact_sheet:
                converted.contact_sheet = self._build_contact_sheet(
                    converted.thumbnails, converted.thumbnail_box
                )
        if self._plan.transcode_video:
            converted.video = self._transcode_video(media_source, media, window)
        return converted

    def _thumbnail_span_s(self, media: Inspected, window: _Window) -> float:
        """Do início do trecho ao fim dele na faixa de vídeo; sem quadro no trecho, 0.

        Os instantes das miniaturas são `início + p·(fim_vídeo - início)`. Sem fim pedido, o fim é
        o da faixa de vídeo, como na v1. Com o trecho começando depois do último quadro, os
        alvos caem no início e a miniatura usa o último quadro anterior, com aviso.
        """
        video_end_s = media.video_duration_s
        if self._plan.trim_end_ms is not None:
            video_end_s = min(window.end_s, video_end_s)
        return max(0.0, video_end_s - window.start_s)

    def _inspect(self, source: Source) -> Inspected:
        outcome = self._runner.run(
            probe_argv(self._tools.ffprobe, source), cap_s=self._timeouts.probe_s, name="probe"
        )
        if not outcome.succeeded:
            raise _damaged("o ffprobe não conseguiu ler o arquivo")
        with outcome.stdout.open("rb") as stdout:
            data = stdout.read(PROBE_OUTPUT_MAX_BYTES + 1)
        if len(data) > PROBE_OUTPUT_MAX_BYTES:
            raise _damaged("a descrição do arquivo é grande demais para um vídeo")
        return inspect(parse_probe(data), source.container, self._plan, self._limits)

    def _extract_audio(self, source: Source, media: Inspected, window: _Window) -> _Audio:
        audio = media.audio
        if audio is None:
            raise ValueError("extração sem faixa de áudio escolhida")
        rate = audio.sample_rate
        encoding = encoding_for(
            self._plan.audio_format,
            self._plan.audio_bitrate_kbps,
            rate,
            target_sample_rate_hz=self._plan.audio_sample_rate_hz,
        )
        out_channels, already_mono = _resolve_audio_channels(
            audio.channels, self._plan.audio_channels
        )
        target = self._work / f"audio{encoding.extension}"
        # Inteiros calculados de valores já validados (duração e taxa do probe, trecho em ms
        # inteiros), nunca de texto. As amostras contam na taxa da fonte, antes da reamostragem.
        start_sample = self._plan.trim_start_ms * rate // MS_PER_S
        cut_samples = math.ceil((media.duration_s + AUDIO_CUT_MARGIN_S) * rate)
        if not window.to_end and self._plan.trim_end_ms is not None:
            cut_samples = min(-(-self._plan.trim_end_ms * rate // MS_PER_S), cut_samples)
        argv = audio_argv(
            self._tools.ffmpeg,
            source,
            stream_order=audio.order,
            channels=out_channels,
            encoding=encoding,
            start_sample=start_sample,
            cut_samples=cut_samples,
            normalize_loudness=self._plan.normalize_loudness,
            target=target,
        )
        outcome = self._runner.run(argv, cap_s=self._timeouts.audio_s, name="audio")
        log = read_log(outcome.log)
        # Faixa que acaba antes do trecho: nada passa pelo corte, e isso não é dano.
        if start_sample > 0 and log.audio_samples == 0 and not log.has_errors:
            raise MediaRejected(
                RejectionCode.TRIM_OUT_OF_RANGE, "o trecho começa depois do fim da faixa de áudio"
            )
        if not outcome.succeeded or log.has_errors or not _non_empty(target):
            raise _damaged("a faixa de áudio está danificada ou truncada")
        if window.to_end:
            # Dano antes de tamanho: o corte termina a leitura, e o que ela leu já é a faixa toda
            # ou passa da duração (sucesso parcial nunca). O `asetpts` zera os instantes no início
            # do trecho, então a conta é contra o que resta da duração.
            require_audio_within_duration(
                media.duration_s - window.start_s,
                last_start_s=log.last_audio_s,
                last_start_by_samples_s=log.last_audio_by_samples_s,
                samples=log.audio_samples,
                cut_samples=cut_samples - start_sample,
            )
        return _Audio(
            path=target,
            encoding=encoding,
            channels=out_channels,
            already_mono=already_mono,
            loudnorm=log.loudnorm if self._plan.normalize_loudness else None,
        )

    def _thumbnail(self, source: Source, pct: int, requested_s: float, box: Box) -> _Thumbnail:
        label = str(pct)
        at_target = self._work / f"thumbnail-{label}.jpg"
        outcome = self._runner.run(
            thumbnail_argv(self._tools.ffmpeg, source, at_s=requested_s, box=box, target=at_target),
            cap_s=self._timeouts.thumbnail_s,
            name=f"thumbnail-{label}",
        )
        log = read_log(outcome.log)
        # O cabeçalho pode declarar 320x240 e trocar para 4K no meio: vale o quadro decodificado.
        require_dimensions_within(log.max_long_side_px, log.max_short_side_px, self._limits)
        if outcome.succeeded and log.first_frame_s is not None and _non_empty(at_target):
            if log.has_errors:
                raise _damaged("o vídeo está danificado perto do ponto da miniatura")
            jpeg_path = at_target
            effective_s = requested_s + log.first_frame_s
            before_target = False
        else:
            jpeg_path, effective_s = self._last_frame_before(source, label, requested_s, box)
            before_target = True
        out_path = self._convert_thumbnail_format(jpeg_path, label)
        return _Thumbnail(label, out_path, jpeg_path, requested_s, effective_s, before_target)

    def _convert_thumbnail_format(self, jpeg_path: Path, label: str) -> Path:
        fmt = self._plan.thumbnail_format
        if fmt is ThumbnailFormat.JPEG:
            return jpeg_path
        ext = _THUMBNAIL_EXTENSIONS[fmt]
        target = self._work / f"thumbnail-{label}{ext}"
        with Image.open(jpeg_path) as image:
            _save_pillow_thumbnail(image, fmt, target)
        return target

    def _build_contact_sheet(self, thumbnails: Sequence[_Thumbnail], box: Box) -> _ContactSheet:
        count = len(thumbnails)
        cols = 2 if count in (2, 4) else min(3, count)
        rows = math.ceil(count / cols)
        sheet = Image.new("RGB", (cols * box.width, rows * box.height))
        for index, thumb in enumerate(thumbnails):
            col = index % cols
            row = index // cols
            with Image.open(thumb.jpeg_path) as frame:
                tile = frame.convert("RGB")
                if tile.size != (box.width, box.height):
                    tile = tile.resize((box.width, box.height), Image.Resampling.LANCZOS)
                sheet.paste(tile, (col * box.width, row * box.height))
        ext = _THUMBNAIL_EXTENSIONS[self._plan.thumbnail_format]
        target = self._work / f"contact-sheet{ext}"
        _save_pillow_thumbnail(sheet, self._plan.thumbnail_format, target)
        return _ContactSheet(target, cols, rows, sheet.width, sheet.height)

    def _last_frame_before(
        self, source: Source, label: str, requested_s: float, box: Box
    ) -> tuple[Path, float]:
        """1.5: sem quadro em ou depois do alvo, o último anterior, com aviso."""
        target = self._work / f"thumbnail-{label}-before.jpg"
        argv = last_frame_before_argv(
            self._tools.ffmpeg, source, until_s=requested_s, box=box, target=target
        )
        outcome = self._runner.run(
            argv, cap_s=self._timeouts.thumbnail_s, name=f"thumbnail-{label}-before"
        )
        log = read_log(outcome.log)
        require_dimensions_within(log.max_long_side_px, log.max_short_side_px, self._limits)
        # Esta leitura decodifica do início até o alvo: é onde a taxa declarada pode mentir.
        require_observed_frame_rate(log.frame_count, log.frame_span_s, self._limits)
        if (
            not outcome.succeeded
            or log.has_errors
            or log.last_frame_s is None
            or not _non_empty(target)
        ):
            raise _damaged("o vídeo não tem quadro legível para a miniatura")
        return target, log.last_frame_s

    def _transcode_video(
        self, source: Source, media: Inspected, window: _Window
    ) -> _TranscodedVideo:
        box = _video_box(media, self._plan.video_max_height)
        target = self._work / "video.webm"
        audio_order = media.audio.order if media.audio is not None else None
        start_s = window.start_s if self._plan.trimmed and window.start_s > 0 else None
        accepted_s = window.end_s - window.start_s
        duration_s = accepted_s + AUDIO_CUT_MARGIN_S if window.to_end else accepted_s
        audio_cut_samples = (
            math.ceil((accepted_s + AUDIO_CUT_MARGIN_S) * media.audio.sample_rate)
            if window.to_end and media.audio is not None
            else None
        )
        argv = transcode_video_argv(
            self._tools.ffmpeg,
            source,
            box=box,
            quality=self._plan.video_quality,
            audio_stream_order=audio_order,
            audio_cut_samples=audio_cut_samples,
            start_s=start_s,
            duration_s=duration_s,
            target=target,
        )
        outcome = self._runner.run(argv, cap_s=self._timeouts.transcode_s, name="transcode")
        log = read_log(outcome.log)
        require_dimensions_within(log.max_long_side_px, log.max_short_side_px, self._limits)
        require_observed_frame_rate(log.frame_count, log.frame_span_s, self._limits)
        if window.to_end:
            _require_video_within_duration(accepted_s, log.frame_span_s, log.last_frame_s)
            if media.audio is not None and audio_cut_samples is not None:
                require_audio_within_duration(
                    accepted_s,
                    last_start_s=log.last_audio_s,
                    last_start_by_samples_s=log.last_audio_by_samples_s,
                    samples=log.audio_samples,
                    cut_samples=audio_cut_samples,
                )
        if (
            not outcome.succeeded
            or log.has_errors
            or log.frame_count == 0
            or not _non_empty(target)
        ):
            raise _damaged("não foi possível transcodificar o vídeo")
        return _TranscodedVideo(path=target, box=box, has_audio=audio_order is not None)


def _require_video_within_duration(
    accepted_s: float, frame_span_s: float, last_frame_s: float | None
) -> None:
    """Recusa vídeo cuja faixa decodificada ultrapassa a duração aceita (contêiner mentiroso)."""
    tolerance_s = 0.5
    if frame_span_s > accepted_s + tolerance_s or (
        last_frame_s is not None and last_frame_s > accepted_s + tolerance_s
    ):
        raise MediaRejected(
            RejectionCode.MEDIA_TOO_LARGE,
            "a faixa de vídeo passa da duração declarada do arquivo",
        )


def _publish(
    converted: _Converted,
    source: InputFile,
    plan: MillPlan,
    out: OutputDir,
    pending: list[PendingPreview],
) -> ItemOk:
    """Copia as saídas para `out/` e guarda, para depois de todo o conteúdo, os previews.

    O preview de cada miniatura sai como JPEG de até 640 px (mesmo quando a miniatura foi gravada em
    WebP/PNG ou acima de 640 px): `previews.py` e a coleta do worker só aceitam `.jpg`.
    """
    stem = safe_stem(source.original_name, FALLBACK_STEM)
    outputs: list[str] = []
    if converted.audio is not None:
        name = stem + converted.audio.encoding.extension
        outputs.append(_copy(converted.audio.path, out, name, source.position, OutputGroup.AUDIO))
    thumb_ext = _THUMBNAIL_EXTENSIONS[plan.thumbnail_format]
    for thumbnail in converted.thumbnails:
        name = f"{stem}-{thumbnail.label}pct{thumb_ext}"
        copied = _copy(thumbnail.path, out, name, source.position, OutputGroup.THUMBNAILS)
        outputs.append(copied)
        preview_bytes = _preview_jpeg_bytes(thumbnail.jpeg_path, converted.thumbnail_box)
        pending.append(
            PendingPreview(
                source.position,
                copied,
                f"{stem}-{thumbnail.label}pct.jpg",
                preview_bytes,
            )
        )
    if converted.contact_sheet is not None:
        sheet = converted.contact_sheet
        name = f"{stem}-contact-sheet{thumb_ext}"
        copied = _copy(sheet.path, out, name, source.position, OutputGroup.THUMBNAILS)
        outputs.append(copied)
        preview_bytes = _preview_jpeg_bytes(
            sheet.path, Box(sheet.width, sheet.height), force_reencode=True
        )
        pending.append(
            PendingPreview(
                source.position,
                copied,
                f"{stem}-contact-sheet.jpg",
                preview_bytes,
            )
        )
    if converted.video is not None:
        name = f"{stem}.webm"
        outputs.append(_copy(converted.video.path, out, name, source.position, OutputGroup.VIDEO))
    return ItemOk(
        position=source.position,
        outputs=tuple(outputs),
        warnings=tuple(_warning(t) for t in converted.thumbnails if t.before_target),
        details=_details(converted, plan),
        notices=_notices(converted),
    )


def _copy(path: Path, out: OutputDir, name: str, position: int, group: OutputGroup) -> str:
    output = out.create(name, OutputRole.CONTENT, position, group)
    with path.open("rb") as source, output.stream as target:
        shutil.copyfileobj(source, target, COPY_CHUNK_BYTES)
    return output.name


def _details(converted: _Converted, plan: MillPlan) -> dict[str, DetailValue]:
    media = converted.media
    details: dict[str, DetailValue] = {
        "container": media.container.name.lower(),
        "video_codec": media.codec,
        "width": media.display_width,
        "height": media.display_height,
        "rotation": media.rotation,
        "frame_rate": str(media.frame_rate),
        "duration_ms": _ms(media.duration_s),
    }
    if converted.audio is not None and media.audio is not None:
        details |= {
            "audio_stream_index": media.audio.order,
            "audio_codec": media.audio.codec,
            "audio_sample_rate_hz": media.audio.sample_rate,
            "audio_channels": media.audio.channels,
            "audio_format": plan.audio_format.value,
        }
    if converted.thumbnail_box is not None:
        details |= {
            "thumbnail_width": converted.thumbnail_box.width,
            "thumbnail_height": converted.thumbnail_box.height,
        }
    for thumbnail in converted.thumbnails:
        details[f"thumbnail_{thumbnail.label}_requested_ms"] = _ms(thumbnail.requested_s)
        details[f"thumbnail_{thumbnail.label}_effective_ms"] = _ms(thumbnail.effective_s)
    if plan.v2_details:
        details |= _v2_details(converted, plan)
    if plan.v3_details:
        details |= _v3_details(converted, plan)
    return details


def _v2_details(converted: _Converted, plan: MillPlan) -> dict[str, DetailValue]:
    """Os campos que só a v2+ registra: taxa de saída, bitrate (com perda) e trecho efetivo."""
    details: dict[str, DetailValue] = {}
    if converted.audio is not None:
        details["audio_sample_rate_out_hz"] = converted.audio.encoding.sample_rate_hz
        if plan.audio_format in LOSSY:
            details["audio_bitrate_kbps"] = plan.audio_bitrate_kbps
    if plan.trimmed:
        details["trim_start_ms"] = plan.trim_start_ms
        details["trim_end_ms"] = _ms(converted.window.end_s)
    return details


def _v3_details(converted: _Converted, plan: MillPlan) -> dict[str, DetailValue]:
    """Campos da v3: canais/loudnorm, formato/tamanho de miniatura, sheet e VP9."""
    details: dict[str, DetailValue] = {}
    if converted.audio is not None:
        details["audio_channels_out"] = converted.audio.channels
        details["normalize_loudness"] = plan.normalize_loudness
        if converted.audio.loudnorm is not None:
            details["loudnorm_input_lufs"] = converted.audio.loudnorm.input_i
            details["loudnorm_output_lufs"] = converted.audio.loudnorm.output_i
    if converted.thumbnails:
        details["thumbnail_format"] = plan.thumbnail_format.value
        details["thumbnail_max_side_px"] = plan.thumbnail_max_side_px
    if converted.contact_sheet is not None:
        sheet = converted.contact_sheet
        details |= {
            "contact_sheet": True,
            "contact_sheet_cols": sheet.cols,
            "contact_sheet_rows": sheet.rows,
            "contact_sheet_width": sheet.width,
            "contact_sheet_height": sheet.height,
            "contact_sheet_timestamps_ms": ",".join(
                str(_ms(t.effective_s)) for t in converted.thumbnails
            ),
        }
    if converted.video is not None:
        video = converted.video
        details |= {
            "video_transcoded": True,
            "video_output_codec": "vp9",
            "video_output_container": "webm",
            "video_output_width": video.box.width,
            "video_output_height": video.box.height,
            "video_quality": plan.video_quality.value,
            "video_crf": VIDEO_CRF[plan.video_quality],
            "video_output_has_audio": video.has_audio,
        }
    return details


def _notices(converted: _Converted) -> tuple[ItemNoticeCode, ...]:
    notices: list[ItemNoticeCode] = []
    audio, chosen = converted.audio, converted.media.audio
    if (
        audio is not None
        and chosen is not None
        and audio.encoding.sample_rate_hz != chosen.sample_rate
    ):
        notices.append(ItemNoticeCode.AUDIO_RESAMPLED)
    if audio is not None and audio.already_mono:
        notices.append(ItemNoticeCode.MEDIA_AUDIO_ALREADY_MONO)
    if converted.window.clamped:
        notices.append(ItemNoticeCode.MEDIA_TRIM_CLAMPED)
    return tuple(notices)


def _resolve_audio_channels(source_channels: int, requested: AudioChannels) -> tuple[int, bool]:
    match requested:
        case AudioChannels.PRESERVE:
            return source_channels, False
        case AudioChannels.MONO:
            return 1, False
        case AudioChannels.STEREO:
            if source_channels == 1:
                return 1, True
            return 2, False


def _save_pillow_thumbnail(image: Image.Image, fmt: ThumbnailFormat, target: Path) -> None:
    clean = image.convert("RGB")
    clean.info = {}
    match fmt:
        case ThumbnailFormat.JPEG:
            clean.save(
                target,
                "JPEG",
                quality=THUMBNAIL_JPEG_QUALITY,
                subsampling="4:2:0",
                optimize=False,
                progressive=False,
                exif=b"",
            )
        case ThumbnailFormat.WEBP:
            clean.save(
                target,
                "WEBP",
                quality=THUMBNAIL_WEBP_QUALITY,
                lossless=False,
                method=THUMBNAIL_WEBP_METHOD,
                exact=False,
                exif=b"",
                icc_profile=None,
                xmp=b"",
            )
        case ThumbnailFormat.PNG:
            clean.save(
                target,
                "PNG",
                compress_level=THUMBNAIL_PNG_COMPRESS_LEVEL,
                optimize=False,
                exif=b"",
                icc_profile=None,
                pnginfo=None,
            )


def _preview_jpeg_bytes(
    image_path: Path, box: Box | None, *, force_reencode: bool = False
) -> bytes:
    if not force_reencode and box is not None and max(box.width, box.height) <= PREVIEW_MAX_SIDE_PX:
        return image_path.read_bytes()
    with Image.open(image_path) as image:
        clean = image.convert("RGB")
        clean.info = {}
        longest = max(clean.width, clean.height)
        if longest > PREVIEW_MAX_SIDE_PX:
            scaled = (
                max(1, clean.width * PREVIEW_MAX_SIDE_PX // longest),
                max(1, clean.height * PREVIEW_MAX_SIDE_PX // longest),
            )
            clean = clean.resize(scaled, Image.Resampling.LANCZOS)
        buffer = io.BytesIO()
        clean.save(
            buffer,
            "JPEG",
            quality=THUMBNAIL_JPEG_QUALITY,
            subsampling="4:2:0",
            optimize=False,
            progressive=False,
            exif=b"",
        )
        return buffer.getvalue()


def _video_box(media: Inspected, max_height: int) -> Box:
    """Escala par sem upscale, respeitando a altura máxima pedida."""
    width, height = media.display_width, media.display_height
    if height <= max_height:
        return Box(max(2, (width // 2) * 2), max(2, (height // 2) * 2))
    target_h = max(2, (max_height // 2) * 2)
    target_w = max(2, round(width * target_h / height / 2) * 2)
    return Box(target_w, target_h)


def _window(plan: MillPlan, media: Inspected) -> _Window:
    """`[início, min(fim, duração do contêiner)]`; início no fim ou depois dele recusa o vídeo."""
    duration_s = media.duration_s
    start_s = plan.trim_start_ms / MS_PER_S
    if start_s >= duration_s:
        raise MediaRejected(
            RejectionCode.TRIM_OUT_OF_RANGE,
            f"o trecho começa em {start_s:.3f} s, e o vídeo dura {duration_s:.3f} s",
        )
    if plan.trim_end_ms is None:
        return _Window(start_s, duration_s, to_end=True, clamped=False)
    end_s = plan.trim_end_ms / MS_PER_S
    if end_s > duration_s:
        return _Window(start_s, duration_s, to_end=True, clamped=True)
    return _Window(start_s, end_s, to_end=False, clamped=False)


def _warning(thumbnail: _Thumbnail) -> ReportWarning:
    return ReportWarning(
        ItemWarningCode.THUMBNAIL_BEFORE_TARGET,
        f"miniatura de {thumbnail.label}%: nenhum quadro em ou depois de "
        f"{thumbnail.requested_s:.3f} s; usado o último anterior, em {thumbnail.effective_s:.3f} s",
    )


def _fit(media: Inspected, max_side: int) -> Box:
    """Cabe em `max_side` x `max_side` sem ampliar; trunca, como o Image Forge (2.3)."""
    width, height = media.display_width, media.display_height
    longest = max(width, height)
    if longest <= max_side:
        return Box(width, height)
    return Box(max(1, width * max_side // longest), max(1, height * max_side // longest))


def _header(path: Path) -> bytes:
    with path.open("rb") as source:
        return source.read(HEADER_BYTES)


def _non_empty(path: Path) -> bool:
    return path.is_file() and path.stat().st_size > 0


def _ms(seconds: float) -> int:
    return round(seconds * MS_PER_S)


def _damaged(reason: str) -> MediaRejected:
    return MediaRejected(RejectionCode.UNSUPPORTED_FORMAT, reason)
