"""Estágio `ffmpeg` do docker/executor.Dockerfile lido como texto (ADR 036, ADR 063 e ADR 078).

Os testes `executor_image` (tests/test_executor_image.py) conferem o binário, mas só rodam no
job `gvisor` da CI, porque constroem a imagem. Estes leem o `configure` e os `ARG` do estágio e
rodam em qualquer lugar: LGPL sem `--enable-gpl` nem `--enable-nonfree`, LAME, Opus e libvpx
fixados por versão e SHA-256, estáticos, e só os encoders, muxers e filtros que as receitas usam.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXECUTOR_DOCKERFILE = ROOT / "docker" / "executor.Dockerfile"
SHA256_HEX = re.compile(r"[0-9a-f]{64}")


def _ffmpeg_stage() -> str:
    """O texto do estágio `ffmpeg`, do `FROM ... AS ffmpeg` até o `FROM` seguinte."""
    text = EXECUTOR_DOCKERFILE.read_text(encoding="utf-8")
    match = re.search(r"^FROM \S+ AS ffmpeg\n(.*?)^FROM ", text, re.MULTILINE | re.DOTALL)
    assert match, "estágio ffmpeg não encontrado"
    return match.group(1)


def _args(stage: str) -> dict[str, str]:
    return dict(re.findall(r"^ARG (\w+)=(\S+)$", stage, re.MULTILINE))


def _ffmpeg_configure(stage: str) -> list[str]:
    """As opções do `./configure` do FFmpeg, uma por item (continuações de linha unidas)."""
    match = re.search(r"\./configure --prefix=/opt/ffmpeg(.*?)&& make", stage, re.DOTALL)
    assert match, "configure do FFmpeg não encontrado"
    return match.group(1).replace("\\\n", " ").split()


def _enabled(options: list[str], kind: str) -> set[str]:
    prefix = f"--enable-{kind}="
    (listed,) = [option.removeprefix(prefix) for option in options if option.startswith(prefix)]
    return set(listed.split(","))


def test_ffmpeg_continua_sem_gpl_nem_nonfree() -> None:
    options = _ffmpeg_configure(_ffmpeg_stage())

    assert "--enable-gpl" not in options
    assert "--enable-nonfree" not in options
    assert "--enable-version3" not in options


def test_lame_opus_e_libvpx_tem_versao_e_sha256_fixados() -> None:
    args = _args(_ffmpeg_stage())

    assert args["LAME_VERSION"] == "3.100"
    assert args["OPUS_VERSION"] == "1.6.1"
    assert args["LIBVPX_VERSION"] == "1.15.2"
    for name in ("LAME_SHA256", "OPUS_SHA256", "OPUS_DEBIAN_SHA256", "LIBVPX_SHA256"):
        assert SHA256_HEX.fullmatch(args[name]), name


def test_lame_opus_e_libvpx_entram_estaticos_no_ffmpeg() -> None:
    stage = _ffmpeg_stage()
    options = _ffmpeg_configure(stage)

    assert stage.count("--disable-shared --enable-static --prefix=/opt/codecs") == 3
    assert {"--enable-libmp3lame", "--enable-libopus", "--enable-libvpx"} <= set(options)
    assert "--extra-ldflags=-L/opt/codecs/lib" in options
    for flag in (
        "--disable-examples",
        "--disable-tools",
        "--disable-docs",
        "--disable-unit-tests",
        "--disable-vp8",
        "--disable-vp9-decoder",
        "--enable-vp9-encoder",
    ):
        assert flag in stage, flag
    assert "/opt/ffmpeg/share/doc/ffmpeg/libvpx/LICENSE" in stage
    assert "/opt/ffmpeg/share/doc/ffmpeg/libvpx/PATENTS" in stage


def test_ffmpeg_so_habilita_os_encoders_e_muxers_das_receitas() -> None:
    options = _ffmpeg_configure(_ffmpeg_stage())

    assert _enabled(options, "encoder") == {
        "mjpeg",
        "pcm_s16le",
        "flac",
        "aac",
        "libmp3lame",
        "libopus",
        "libvpx_vp9",
    }
    assert _enabled(options, "muxer") == {"wav", "flac", "image2", "mp3", "ipod", "opus", "webm"}
    assert {"asetpts", "loudnorm"} <= _enabled(options, "filter")


def _runs(stage: str) -> list[str]:
    """Cada instrução `RUN` do estágio, com as continuações de linha."""
    return re.findall(r"^RUN (.*?)(?<!\\)\n", stage, re.MULTILINE | re.DOTALL)


def test_todo_download_e_conferido_pelo_sha256_depois_de_todas_as_origens() -> None:
    # A segunda origem só entra quando o download falha: um hash que não confere derruba o
    # build, em vez de cair na outra origem.
    downloads = [run for run in _runs(_ffmpeg_stage()) if "curl -" in run]

    assert len(downloads) == 4, "FFmpeg, LAME, Opus e libvpx"
    for run in downloads:
        last_curl = run.rindex("curl -")
        assert "sha256sum -c" in run[last_curl:], run
        assert "sha256sum" not in run[:last_curl], run
