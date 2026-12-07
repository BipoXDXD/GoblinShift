"""Linhas de comando do FFmpeg e do ffprobe: o que 2.3 exige em toda chamada (ADR 036)."""

from pathlib import Path

import pytest

from goblinshift.processing.media_mill.commands import (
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
from goblinshift.processing.media_mill.params_v2 import (
    BITRATES_KBPS,
    DEFAULT_BITRATE_KBPS,
    AudioFormatV2,
)
from goblinshift.processing.media_mill.params_v3 import VideoQuality
from goblinshift.processing.media_mill.signature import Container

FFMPEG = Path("/usr/local/bin/ffmpeg")
FFPROBE = Path("/usr/local/bin/ffprobe")
INPUT = Path("/work/inputs/0000.bin")
TARGET = Path("/work/tmp/x/out.jpg")


def all_commands(container: Container) -> dict[str, list[str]]:
    source = Source(INPUT, container)
    box = Box(640, 360)
    return {
        "probe": probe_argv(FFPROBE, source),
        "audio": audio_argv(
            FFMPEG,
            source,
            stream_order=1,
            channels=2,
            encoding=encoding_for(AudioFormatV2.FLAC, DEFAULT_BITRATE_KBPS, 48000),
            cut_samples=144000,
            target=TARGET,
        ),
        "thumbnail": thumbnail_argv(FFMPEG, source, at_s=1.5, box=box, target=TARGET),
        "before": last_frame_before_argv(FFMPEG, source, until_s=2.7, box=box, target=TARGET),
        "transcode": transcode_video_argv(
            FFMPEG,
            source,
            box=box,
            quality=VideoQuality.BALANCED,
            audio_stream_order=0,
            start_s=0.5,
            duration_s=5.0,
            target=TARGET,
        ),
    }


def option(argv: list[str], name: str) -> str:
    return argv[argv.index(name) + 1]


@pytest.mark.parametrize("container", list(Container))
@pytest.mark.parametrize("command", ["probe", "audio", "thumbnail", "before", "transcode"])
def test_toda_leitura_so_aceita_arquivo_e_forca_o_demuxer_da_assinatura(
    container: Container, command: str
) -> None:
    argv = all_commands(container)[command]

    assert option(argv, "-protocol_whitelist") == "file"
    assert option(argv, "-f") == container.demuxer
    assert option(argv, "-i") == "file:/work/inputs/0000.bin"
    # As opções de entrada vêm antes do `-i`, onde valem para a leitura.
    assert argv.index("-protocol_whitelist") < argv.index("-i")
    assert argv.index("-f") < argv.index("-i")


@pytest.mark.parametrize("command", ["audio", "thumbnail", "before", "transcode"])
def test_ffmpeg_sem_stdin_numa_thread_sem_metadados_e_sem_sobrescrever(command: str) -> None:
    argv = all_commands(Container.MOV)[command]

    assert argv[0] == str(FFMPEG)
    assert "-nostdin" in argv
    assert option(argv, "-threads") == "1"
    assert option(argv, "-filter_threads") == "1"
    assert option(argv, "-map_metadata") == "-1"
    assert option(argv, "-map_chapters") == "-1"
    assert argv[-2:] == ["-n", str(TARGET)]


@pytest.mark.parametrize("command", ["probe", "audio", "thumbnail", "before", "transcode"])
def test_toda_leitura_decodifica_numa_thread(command: str) -> None:
    argv = all_commands(Container.MOV)[command]
    assert option(argv, "-threads") == "1"
    assert argv.index("-threads") < argv.index("-i")


def test_mov_nao_segue_referencias_a_outros_arquivos() -> None:
    for argv in all_commands(Container.MOV).values():
        assert option(argv, "-enable_drefs") == "0"


def test_webm_nao_recebe_opcao_do_mov() -> None:
    for argv in all_commands(Container.WEBM).values():
        assert "-enable_drefs" not in argv


def test_audio_preserva_taxa_e_canais_e_fixa_16_bits() -> None:
    argv = all_commands(Container.MOV)["audio"]

    assert (option(argv, "-map"), option(argv, "-ar"), option(argv, "-ac")) == (
        "0:a:1",
        "48000",
        "2",
    )
    assert (option(argv, "-c:a"), option(argv, "-sample_fmt")) == ("flac", "s16")


def test_wav_e_pcm_de_16_bits() -> None:
    argv = audio_argv(
        FFMPEG,
        Source(INPUT, Container.MOV),
        stream_order=0,
        channels=1,
        encoding=encoding_for(AudioFormatV2.WAV, DEFAULT_BITRATE_KBPS, 44100),
        cut_samples=132300,
        target=TARGET,
    )

    assert (option(argv, "-c:a"), argv[argv.index("-c:a") + 3]) == ("pcm_s16le", "wav")


def audio_cut_at(cut_samples: int, start_sample: int = 0) -> list[str]:
    return audio_argv(
        FFMPEG,
        Source(INPUT, Container.MOV),
        stream_order=0,
        channels=2,
        encoding=encoding_for(AudioFormatV2.WAV, DEFAULT_BITRATE_KBPS, 48000),
        start_sample=start_sample,
        cut_samples=cut_samples,
        target=TARGET,
    )


def test_audio_corta_em_amostras_e_registra_os_quadros_depois_do_corte() -> None:
    argv = audio_cut_at(600000)

    # O corte conta amostras decodificadas (o `pts` pode mentir), antes do `ashowinfo`, que só
    # registra o que passou. Nenhum `-t`: o corte por instante seria enganado pelo `pts`.
    assert option(argv, "-af") == "atrim=end_sample=600000,ashowinfo"
    assert "-t" not in argv
    # Nível `info`: é nele que o `ashowinfo` escreve cada quadro.
    assert option(argv, "-loglevel") == "level+info"
    assert argv.index("-i") < argv.index("-af") < argv.index("-n")


@pytest.mark.parametrize("cut", [0, -1, 1.5, True, "96000"])
def test_corte_do_audio_so_aceita_inteiro_positivo(cut: object) -> None:
    with pytest.raises(ValueError, match="inteiro positivo"):
        audio_cut_at(cut)  # type: ignore[arg-type]  # o tipo errado é o próprio caso


# Linha de comando do áudio da v1 como estava no `main` antes da v2: o WAV e o FLAC não mudam.
_V1_HEAD = [
    str(FFMPEG),
    "-nostdin",
    "-hide_banner",
    "-nostats",
    "-loglevel",
    "level+info",
    "-threads",
    "1",
    "-filter_threads",
    "1",
    "-protocol_whitelist",
    "file",
    "-f",
    "mov",
    "-enable_drefs",
    "0",
    "-i",
    "file:/work/inputs/0000.bin",
    "-map",
    "0:a:0",
    "-vn",
    "-sn",
    "-dn",
    "-map_metadata",
    "-1",
    "-map_chapters",
    "-1",
    "-af",
    "atrim=end_sample=132300,ashowinfo",
    "-ar",
    "44100",
    "-ac",
    "1",
]
_V1_TAIL = ["-fflags", "+bitexact", "-flags:a", "+bitexact", "-n", str(TARGET)]


@pytest.mark.parametrize(
    ("audio_format", "codec"),
    [
        (AudioFormatV2.WAV, ["-c:a", "pcm_s16le", "-f", "wav"]),
        (AudioFormatV2.FLAC, ["-c:a", "flac", "-sample_fmt", "s16", "-f", "flac"]),
    ],
)
def test_argv_da_v1_nao_muda(audio_format: AudioFormatV2, codec: list[str]) -> None:
    argv = audio_argv(
        FFMPEG,
        Source(INPUT, Container.MOV),
        stream_order=0,
        channels=1,
        encoding=encoding_for(audio_format, DEFAULT_BITRATE_KBPS, 44100),
        cut_samples=132300,
        target=TARGET,
    )

    assert argv == [*_V1_HEAD, *codec, *_V1_TAIL]


def test_mp3_sem_id3_nem_xing_no_bitrate_pedido() -> None:
    encoding = encoding_for(AudioFormatV2.MP3, 160, 44100)

    assert encoding == AudioEncoding(
        codec_args=(
            "-c:a",
            "libmp3lame",
            "-b:a",
            "160k",
            "-write_xing",
            "0",
            "-id3v2_version",
            "0",
            "-f",
            "mp3",
        ),
        extension=".mp3",
        sample_rate_hz=44100,
    )


def test_aac_vai_em_m4a() -> None:
    encoding = encoding_for(AudioFormatV2.AAC, 256, 48000)

    assert encoding.codec_args == ("-c:a", "aac", "-b:a", "256k", "-f", "ipod")
    assert (encoding.extension, encoding.sample_rate_hz) == (".m4a", 48000)


@pytest.mark.parametrize("source_rate", [8000, 22050, 44100, 48000])
def test_opus_sai_sempre_a_48_khz(source_rate: int) -> None:
    encoding = encoding_for(AudioFormatV2.OPUS, 96, source_rate)

    assert encoding.codec_args == ("-c:a", "libopus", "-b:a", "96k", "-f", "opus")
    assert (encoding.extension, encoding.sample_rate_hz) == (".opus", 48000)


@pytest.mark.parametrize("audio_format", [AudioFormatV2.MP3, AudioFormatV2.AAC])
@pytest.mark.parametrize(
    ("source_rate", "output_rate"), [(22050, 48000), (32000, 48000), (44100, 44100), (48000, 48000)]
)
def test_taxa_fora_de_44_1_e_48_vira_48_no_mp3_e_no_aac(
    audio_format: AudioFormatV2, source_rate: int, output_rate: int
) -> None:
    assert encoding_for(audio_format, 128, source_rate).sample_rate_hz == output_rate


@pytest.mark.parametrize("audio_format", [AudioFormatV2.WAV, AudioFormatV2.FLAC])
def test_sem_perda_mantem_a_taxa_da_fonte(audio_format: AudioFormatV2) -> None:
    assert encoding_for(audio_format, DEFAULT_BITRATE_KBPS, 22050).sample_rate_hz == 22050


def test_listas_de_bitrate_de_cada_formato_com_perda() -> None:
    # D6 (a): todas com o default 192, sem valor que o encoder cortaria em silêncio.
    assert BITRATES_KBPS == {
        AudioFormatV2.MP3: (128, 160, 192, 256, 320),
        AudioFormatV2.AAC: (96, 128, 160, 192, 256),
        AudioFormatV2.OPUS: (64, 96, 128, 160, 192),
    }
    assert all(DEFAULT_BITRATE_KBPS in rates for rates in BITRATES_KBPS.values())


@pytest.mark.parametrize(
    ("audio_format", "bitrate"),
    [(AudioFormatV2.AAC, 320), (AudioFormatV2.OPUS, 256), (AudioFormatV2.MP3, 96)],
)
def test_bitrate_fora_da_lista_do_formato_nao_vira_comando(
    audio_format: AudioFormatV2, bitrate: int
) -> None:
    with pytest.raises(ValueError, match="bitrate"):
        encoding_for(audio_format, bitrate, 48000)


def test_mp3_vai_para_a_linha_de_comando_com_a_taxa_da_codificacao() -> None:
    argv = audio_argv(
        FFMPEG,
        Source(INPUT, Container.MOV),
        stream_order=0,
        channels=2,
        encoding=encoding_for(AudioFormatV2.MP3, 192, 22050),
        cut_samples=48000,
        target=TARGET,
    )

    assert option(argv, "-ar") == "48000"
    assert option(argv, "-c:a") == "libmp3lame"
    assert argv[-6:] == _V1_TAIL


def test_corte_com_inicio_zera_os_instantes_da_saida() -> None:
    argv = audio_cut_at(96000, start_sample=24000)

    # Os instantes da saída recomeçam do zero: o `ashowinfo` conta o trecho, não o arquivo.
    assert option(argv, "-af") == (
        "atrim=start_sample=24000:end_sample=96000,asetpts=PTS-STARTPTS,ashowinfo"
    )


@pytest.mark.parametrize("start", [-1, 1.5, True, "0", 96000, 96001])
def test_inicio_do_corte_so_aceita_inteiro_nao_negativo(start: object) -> None:
    # Inteiro de 0 até antes do fim do corte; o resto não vira linha de comando.
    with pytest.raises(ValueError, match="início do corte"):
        audio_cut_at(96000, start_sample=start)  # type: ignore[arg-type]  # o caso é o tipo errado


def test_miniatura_busca_o_alvo_e_grava_um_jpeg_na_caixa() -> None:
    argv = all_commands(Container.MOV)["thumbnail"]

    assert option(argv, "-ss") == "1.500000"
    assert argv.index("-ss") < argv.index("-i")
    assert option(argv, "-frames:v") == "1"
    assert option(argv, "-c:v") == "mjpeg"
    assert "scale=640:360:flags=lanczos" in option(argv, "-vf")


def test_ultimo_quadro_anterior_le_ate_o_alvo() -> None:
    argv = all_commands(Container.MOV)["before"]

    assert option(argv, "-t") == "2.700000"
    assert "-ss" not in argv
    assert "-frames:v" not in argv


def test_entrada_relativa_e_recusada() -> None:
    with pytest.raises(ValueError, match="absoluto"):
        Source(Path("inputs/0000.bin"), Container.MOV)


def test_log_separa_erros_e_instantes_dos_quadros(tmp_path: Path) -> None:
    log = tmp_path / "x.log"
    log.write_bytes(
        b"[in#0 @ 0x1] [info] Stream #0:0: Video: h264\n"
        b"[Parsed_showinfo_0 @ 0x2] [info] n:   0 pts:  15360 pts_time:1       duration: 512\n"
        b"[Parsed_showinfo_0 @ 0x2] [info] n:   1 pts:  15872 pts_time:1.033333 duration: 512\n"
        b"[h264 @ 0x3] [warning] deprecated pixel format used\n"
    )

    summary = read_log(log)

    assert (summary.has_errors, summary.first_frame_s, summary.last_frame_s) == (
        False,
        1.0,
        1.033333,
    )


@pytest.mark.parametrize("level", [b"error", b"fatal", b"panic"])
def test_log_com_erro_e_marcado(tmp_path: Path, level: bytes) -> None:
    log = tmp_path / "x.log"
    log.write_bytes(b"[mov @ 0x1] [" + level + b"] stream 1, offset 0x1cf40: partial file\n")

    assert read_log(log).has_errors


def test_log_sem_quadros(tmp_path: Path) -> None:
    log = tmp_path / "x.log"
    log.write_bytes(b"")

    summary = read_log(log)

    assert (summary.has_errors, summary.first_frame_s, summary.last_frame_s) == (False, None, None)
    assert (summary.frame_count, summary.max_long_side_px, summary.max_short_side_px) == (0, 0, 0)
    assert summary.frame_span_s == 0.0


def test_log_guarda_o_instante_do_ultimo_quadro_de_audio(tmp_path: Path) -> None:
    log = tmp_path / "x.log"
    log.write_bytes(
        b"[Parsed_ashowinfo_0 @ 0x1] [info] n:0 pts:0 pts_time:0 fmt:s16\n"
        b"[Parsed_ashowinfo_0 @ 0x1] [info] n:1 pts:1024 pts_time:2.98 fmt:s16\n"
    )

    summary = read_log(log)

    assert (summary.last_audio_s, summary.first_frame_s) == (2.98, None)


def test_log_conta_as_amostras_de_audio_e_o_inicio_do_ultimo_quadro_por_elas(
    tmp_path: Path,
) -> None:
    # Linhas no formato real do `ashowinfo` (FFmpeg 7+), com `pts` comprimido: 1,5 s de amostras
    # com instantes de 0 a 0,04 s.
    log = tmp_path / "x.log"
    log.write_bytes(
        b"[Parsed_ashowinfo_1 @ 0x1] [info] n:0 pts:0 pts_time:0 fmt:fltp channels:1 "
        b"chlayout:mono rate:48000 nb_samples:48000 checksum:769366EF plane_checksums: [ 1 ]\n"
        b"[Parsed_ashowinfo_1 @ 0x1] [info] n:1 pts:960 pts_time:0.02 fmt:fltp channels:1 "
        b"chlayout:mono rate:48000 nb_samples:12000 checksum:49901A28 plane_checksums: [ 2 ]\n"
        b"[Parsed_ashowinfo_1 @ 0x1] [info] n:2 pts:1920 pts_time:0.04 fmt:fltp channels:1 "
        b"chlayout:mono rate:48000 nb_samples:12000 checksum:DD7801E8 plane_checksums: [ 3 ]\n"
    )

    summary = read_log(log)

    assert (summary.audio_samples, summary.last_audio_by_samples_s) == (72000, 1.25)
    assert summary.last_audio_s == 0.04


def test_amostras_em_taxas_diferentes_somam_em_segundos(tmp_path: Path) -> None:
    log = tmp_path / "x.log"
    log.write_bytes(
        b"[Parsed_ashowinfo_0 @ 0x1] [info] n:0 pts:0 pts_time:0 rate:44100 nb_samples:44100\n"
        b"[Parsed_ashowinfo_0 @ 0x1] [info] n:0 pts:0 pts_time:0 rate:8000 nb_samples:4000\n"
        b"[Parsed_ashowinfo_0 @ 0x1] [info] n:1 pts:9 pts_time:0.1 rate:8000 nb_samples:800\n"
    )

    summary = read_log(log)

    assert (summary.audio_samples, summary.last_audio_by_samples_s) == (48900, 1.5)


def test_amostras_contam_mesmo_sem_pts_no_quadro(tmp_path: Path) -> None:
    log = tmp_path / "x.log"
    log.write_bytes(
        b"[Parsed_ashowinfo_0 @ 0x1] [info] n:0 pts:NOPTS pts_time:NOPTS rate:100 nb_samples:50\n"
        b"[Parsed_ashowinfo_0 @ 0x1] [info] n:1 pts:NOPTS pts_time:NOPTS rate:100 nb_samples:50\n"
    )

    summary = read_log(log)

    assert (summary.audio_samples, summary.last_audio_by_samples_s) == (100, 0.5)
    assert summary.last_audio_s is None


def test_log_sem_quadros_de_audio(tmp_path: Path) -> None:
    log = tmp_path / "x.log"
    log.write_bytes(b"[Parsed_showinfo_0 @ 0x2] [info] n:   0 pts:  15360 pts_time:1\n")

    summary = read_log(log)

    assert (summary.last_audio_s, summary.last_audio_by_samples_s) == (None, None)
    assert summary.audio_samples == 0


def test_pts_time_fora_do_showinfo_e_ignorado(tmp_path: Path) -> None:
    log = tmp_path / "x.log"
    log.write_bytes(b"[other @ 0x1] [info] pts_time:9\n")

    assert read_log(log).first_frame_s is None


def test_log_guarda_o_maior_quadro_e_conta_os_quadros(tmp_path: Path) -> None:
    log = tmp_path / "x.log"
    log.write_bytes(
        b"[Parsed_showinfo_0 @ 0x2] [info] n:0 pts:0 pts_time:0 s:320x240 fmt:yuv420p\n"
        b"[Parsed_showinfo_0 @ 0x2] [info] n:1 pts:512 pts_time:1 s:1440x2560 fmt:yuv420p\n"
    )

    summary = read_log(log)

    assert (summary.frame_count, summary.max_long_side_px, summary.max_short_side_px) == (
        2,
        2560,
        1440,
    )


def test_so_linhas_de_quadro_do_showinfo_contam(tmp_path: Path) -> None:
    # Formato real do FFmpeg 9: linhas de configuração e de cor do mesmo filtro, sem `pts_time`,
    # e o `ashowinfo`, que não é quadro de vídeo.
    log = tmp_path / "x.log"
    log.write_bytes(
        b"[Parsed_showinfo_0 @ 0x2] [info] config in time_base: 1/30, frame_rate: 30/1\n"
        b"[Parsed_showinfo_0 @ 0x2] [info] n:   0 pts:      0 pts_time:0       duration:      1"
        b" duration_time:0.0333333 fmt:yuv420p cl:unspecified sar:1/1 s:320x240 i:P iskey:1\n"
        b"[Parsed_showinfo_0 @ 0x2] [info] color_range:unknown color_space:unknown\n"
        b"[Parsed_ashowinfo_0 @ 0x3] [info] n:0 pts:0 pts_time:0 fmt:s16 channels:1\n"
    )

    summary = read_log(log)

    assert (summary.frame_count, summary.max_long_side_px, summary.max_short_side_px) == (
        1,
        320,
        240,
    )


def test_texto_do_usuario_no_log_nao_vira_quadro(tmp_path: Path) -> None:
    # O título da faixa aparece no log como `[info]   title : ...`, e uma quebra de linha nele
    # vira linha de continuação com espaços na frente: nenhuma começa com o nome do filtro.
    log = tmp_path / "x.log"
    log.write_bytes(
        b"[info]     title           : Parsed_showinfo pts_time:7 s:9999x9999\n"
        b"[Parsed_showinfo_0 @ 0x2] [info] n:   0 pts:      0 pts_time:1 s:320x240\n"
        b"[Parsed_ashowinfo_0 @ 0x3] [info] n:0 pts:0 pts_time:0.1 fmt:s16 rate:10 nb_samples:5\n"
        b"[info]     title           : Parsed_ashowinfo pts_time:0.2 rate:1 nb_samples:999\n"
        b"                    : [Parsed_showinfo_0 @ 0x1] [info] n:0 pts_time:8 s:9999x9999\n"
    )

    summary = read_log(log)

    assert (summary.first_frame_s, summary.last_frame_s, summary.last_audio_s) == (1.0, 1.0, 0.1)
    assert (summary.audio_samples, summary.last_audio_by_samples_s) == (5, 0.0)
    assert (summary.frame_count, summary.max_long_side_px, summary.max_short_side_px) == (
        1,
        320,
        240,
    )


def test_intervalo_dos_quadros_vai_do_menor_ao_maior_instante_mesmo_com_pts_voltando(
    tmp_path: Path,
) -> None:
    log = tmp_path / "x.log"
    log.write_bytes(
        b"[Parsed_showinfo_0 @ 0x2] [info] n:0 pts:512 pts_time:2 s:320x240\n"
        b"[Parsed_showinfo_0 @ 0x2] [info] n:1 pts:1024 pts_time:5 s:320x240\n"
        b"[Parsed_showinfo_0 @ 0x2] [info] n:2 pts:0 pts_time:0.5 s:320x240\n"
    )

    summary = read_log(log)

    assert (summary.first_frame_s, summary.last_frame_s, summary.frame_span_s) == (2.0, 0.5, 4.5)


def test_um_quadro_so_tem_intervalo_zero(tmp_path: Path) -> None:
    log = tmp_path / "x.log"
    log.write_bytes(b"[Parsed_showinfo_0 @ 0x2] [info] n:0 pts:512 pts_time:2 s:320x240\n")

    assert read_log(log).frame_span_s == 0.0


def test_audio_v3_com_normalize_loudness_e_taxa_explicita() -> None:
    encoding = encoding_for(
        AudioFormatV2.WAV, DEFAULT_BITRATE_KBPS, 44100, target_sample_rate_hz=48000
    )
    argv = audio_argv(
        FFMPEG,
        Source(INPUT, Container.MOV),
        stream_order=0,
        channels=1,
        encoding=encoding,
        start_sample=22050,
        cut_samples=88200,
        normalize_loudness=True,
        target=TARGET,
    )

    assert encoding.sample_rate_hz == 48000
    assert option(argv, "-ar") == "48000"
    assert option(argv, "-ac") == "1"
    assert option(argv, "-af") == (
        "atrim=start_sample=22050:end_sample=88200,asetpts=PTS-STARTPTS,"
        "ashowinfo,loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json"
    )


def test_opus_rejeita_taxa_de_saida_44100() -> None:
    with pytest.raises(ValueError, match="Opus"):
        encoding_for(AudioFormatV2.OPUS, 128, 44100, target_sample_rate_hz=44100)


@pytest.mark.parametrize(
    ("quality", "expected_crf"),
    [(VideoQuality.COMPACT, "38"), (VideoQuality.BALANCED, "33"), (VideoQuality.HIGH, "28")],
)
def test_transcode_video_vp9_com_audio_e_sem_audio(
    quality: VideoQuality, expected_crf: str
) -> None:
    with_audio = transcode_video_argv(
        FFMPEG,
        Source(INPUT, Container.MOV),
        box=Box(1280, 720),
        quality=quality,
        audio_stream_order=1,
        target=TARGET,
    )
    assert option(with_audio, "-c:v") == "libvpx-vp9"
    assert option(with_audio, "-deadline") == "realtime"
    assert option(with_audio, "-cpu-used") == "5"
    assert option(with_audio, "-crf") == expected_crf
    assert option(with_audio, "-b:v") == "0"
    assert option(with_audio, "-row-mt") == "0"
    assert option(with_audio, "-c:a") == "libopus"
    assert option(with_audio, "-b:a") == "128k"
    assert option(with_audio, "-ar") == "48000"
    assert option(with_audio, "-af") == "ashowinfo"
    assert with_audio[with_audio.index("-f", with_audio.index("-i")) + 1] == "webm"
    assert "0:a:1" in with_audio
    assert "-ss" not in with_audio
    assert "-t" not in with_audio
    assert "-flags:a" in with_audio

    cut_audio = transcode_video_argv(
        FFMPEG,
        Source(INPUT, Container.MOV),
        box=Box(1280, 720),
        quality=quality,
        audio_stream_order=0,
        audio_cut_samples=144000,
        duration_s=3.0,
        target=TARGET,
    )
    assert option(cut_audio, "-af") == "atrim=end_sample=144000,ashowinfo"
    assert option(cut_audio, "-t") == "3.000000"

    without_audio = transcode_video_argv(
        FFMPEG,
        Source(INPUT, Container.WEBM),
        box=Box(640, 360),
        quality=quality,
        audio_stream_order=None,
        start_s=1.0,
        duration_s=5.0,
        target=TARGET,
    )
    assert "-an" in without_audio
    assert "-c:a" not in without_audio
    assert "-flags:a" not in without_audio
    assert option(without_audio, "-ss") == "1.000000"
    assert option(without_audio, "-t") == "5.000000"
    assert without_audio.index("-ss") < without_audio.index("-i") < without_audio.index("-t")


def test_transcode_video_recusa_dimensao_impar() -> None:
    with pytest.raises(ValueError, match="pares"):
        transcode_video_argv(
            FFMPEG,
            Source(INPUT, Container.MOV),
            box=Box(321, 240),
            quality=VideoQuality.BALANCED,
            audio_stream_order=None,
            target=TARGET,
        )


def test_read_log_extrai_loudnorm_json_sem_confiar_em_texto_de_usuario(tmp_path: Path) -> None:
    log = tmp_path / "loudnorm.log"
    log.write_bytes(
        b"[info] title : [Parsed_loudnorm_0 @ 0x1] [info]\n"
        b'{\n  "input_i": "-99.99",\n  "output_i": "-99.99"\n}\n'
        b"[Parsed_loudnorm_2 @ 0x79eac1cf00] [info] \n"
        b"{\n"
        b'\t"input_i" : "-21.75",\n'
        b'\t"input_tp" : "-18.06",\n'
        b'\t"output_i" : "-16.05",\n'
        b'\t"output_tp" : "-12.31"\n'
        b"}\n"
    )

    summary = read_log(log)

    assert summary.loudnorm == LoudnormMetrics(input_i="-21.75", output_i="-16.05")
    assert summary.has_errors is False


def test_read_log_descarta_loudnorm_com_valor_nao_numerico(tmp_path: Path) -> None:
    log = tmp_path / "bad_loudnorm.log"
    log.write_bytes(
        b"[Parsed_loudnorm_2 @ 0x1] [info] \n"
        b'{\n  "input_i": "stderr_leak; rm -rf /",\n  "output_i": "-16.00"\n}\n'
    )

    assert read_log(log).loudnorm is None
