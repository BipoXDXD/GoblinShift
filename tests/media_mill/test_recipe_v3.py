"""Media Mill v3: miniaturas configuráveis, contact sheet, áudio v3 e WebM VP9 (ADR 078)."""

import hashlib
import json
import stat
import subprocess
import sys
import zipfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from goblinshift.processing.media_mill import params_v3_from_mapping
from goblinshift.processing.media_mill.recipe import CallTimeouts, MediaMillV3
from goblinshift.processing.media_mill.tools import Tools
from goblinshift.processing.output_dir import FileSystemOutputDir
from goblinshift.processing.recipe import ItemNoticeCode, ItemOk, ItemRejected, Report
from goblinshift.processing.registry import RECIPES
from tests.media_mill.conftest import ClipLibrary, Workspace
from tests.media_mill.media import CANARY, duration_s, probe, require_ffmpeg, run_ffprobe


def probe_stream(path: Path, selector: str) -> dict[str, str]:
    output = run_ffprobe(
        path,
        "-select_streams",
        selector,
        "-show_entries",
        "stream=codec_name,sample_rate,channels,width,height",
        "-of",
        "default=noprint_wrappers=1",
    )
    return dict(line.split("=", 1) for line in output.splitlines() if "=" in line)


def run_v3(workspace: Workspace, raw: Mapping[str, object]) -> Report:
    return MediaMillV3().run(
        params_v3_from_mapping(raw),
        workspace.inputs,
        FileSystemOutputDir(workspace.out_dir),
        workspace.progress,
    )


def ok_item(workspace: Workspace, raw: Mapping[str, object]) -> ItemOk:
    item = run_v3(workspace, raw).items[0]
    assert isinstance(item, ItemOk), item
    return item


def integer_detail(item: ItemOk, key: str) -> int:
    value = item.details[key]
    assert isinstance(value, int) and not isinstance(value, bool), (key, value)
    return value


def test_registro_tem_a_v3_ao_lado_de_v1_e_v2() -> None:
    assert {("media-mill", 1), ("media-mill", 2), ("media-mill", 3)} <= RECIPES.keys()


@pytest.mark.parametrize(
    ("fmt", "ext", "pil_format"),
    [("jpeg", ".jpg", "JPEG"), ("webp", ".webp", "WEBP"), ("png", ".png", "PNG")],
)
def test_miniaturas_nos_formatos_e_tamanhos_configurados(
    workspace: Workspace,
    clips: ClipLibrary,
    fmt: str,
    ext: str,
    pil_format: str,
) -> None:
    workspace.add("fullhd.mp4", clips.bytes("mp4_full_hd"))

    item = ok_item(
        workspace,
        {
            "extract_audio": False,
            "thumbnail_positions_pct": [10, 80],
            "thumbnail_format": fmt,
            "thumbnail_max_side_px": 960,
        },
    )

    assert item.outputs == (
        f"thumbnails/fullhd-10pct{ext}",
        f"thumbnails/fullhd-80pct{ext}",
    )
    assert integer_detail(item, "thumbnail_width") == 960
    assert integer_detail(item, "thumbnail_height") == 540
    assert item.details["thumbnail_format"] == fmt
    assert integer_detail(item, "thumbnail_max_side_px") == 960
    for output in item.outputs:
        with Image.open(workspace.path(output)) as img:
            assert img.format == pil_format
            assert img.size == (960, 540)
            assert not img.info.get("exif")
    # Previews continuam sempre .jpg para a coleta do worker.
    assert [p.path for p in item.previews] == [
        "previews/fullhd-10pct.jpg",
        "previews/fullhd-80pct.jpg",
    ]


def test_miniatura_nao_amplia_acima_da_resolucao_original(
    workspace: Workspace, clips: ClipLibrary
) -> None:
    workspace.add("pequeno.mp4", clips.bytes("mp4"))  # 320x240

    item = ok_item(
        workspace,
        {"extract_audio": False, "thumbnail_count": 1, "thumbnail_max_side_px": 1280},
    )

    assert (
        integer_detail(item, "thumbnail_width"),
        integer_detail(item, "thumbnail_height"),
    ) == (320, 240)


def test_contact_sheet_3x3_webp_monta_grade_uniforme_e_registra_geometria(
    workspace: Workspace, clips: ClipLibrary
) -> None:
    workspace.add("clip.mp4", clips.bytes("mp4"))

    item = ok_item(
        workspace,
        {
            "extract_audio": False,
            "thumbnail_count": 9,
            "thumbnail_format": "webp",
            "thumbnail_max_side_px": 320,
            "contact_sheet": True,
        },
    )

    assert len(item.outputs) == 10
    assert item.outputs[-1] == "thumbnails/clip-contact-sheet.webp"
    assert item.details["contact_sheet"] is True
    assert integer_detail(item, "contact_sheet_cols") == 3
    assert integer_detail(item, "contact_sheet_rows") == 3
    assert integer_detail(item, "contact_sheet_width") == 960
    assert integer_detail(item, "contact_sheet_height") == 720
    timestamps = str(item.details["contact_sheet_timestamps_ms"]).split(",")
    assert len(timestamps) == 9
    assert all(ts.isdigit() for ts in timestamps)
    with Image.open(workspace.path("thumbnails/clip-contact-sheet.webp")) as sheet:
        assert sheet.format == "WEBP"
        assert sheet.size == (960, 720)
    assert item.previews[-1].path == "previews/clip-contact-sheet.jpg"
    assert item.previews[-1].of == "thumbnails/clip-contact-sheet.webp"


def test_audio_v3_mono_downmix_e_stereo_em_mono_sem_upmix(
    workspace: Workspace, clips: ClipLibrary
) -> None:
    workspace.add("estereo.mp4", clips.bytes("mp4"))
    workspace.add("mono.mov", clips.bytes("mov_pcm16_mono"))

    report = run_v3(
        workspace,
        {"audio_format": "mp3", "audio_channels": "mono", "thumbnail_count": 0},
    )
    first = report.items[0]
    assert isinstance(first, ItemOk)
    track = probe(workspace.path(first.outputs[0]))
    assert track["channels"] == "1"
    assert integer_detail(first, "audio_channels_out") == 1
    assert first.notices == ()

    # Agora pedindo stereo numa fonte mono: preserva 1 canal e emite MEDIA_AUDIO_ALREADY_MONO.
    mono_dir = workspace.out_dir.parent / "ws-mono"
    mono_dir.mkdir()
    ws_mono = Workspace(mono_dir)
    ws_mono.add("mono.mov", clips.bytes("mov_pcm16_mono"))
    mono_item = ok_item(
        ws_mono,
        {"audio_format": "wav", "audio_channels": "stereo", "thumbnail_count": 0},
    )
    mono_track = probe(ws_mono.path(mono_item.outputs[0]))
    assert mono_track["channels"] == "1"
    assert integer_detail(mono_item, "audio_channels_out") == 1
    assert mono_item.notices == (ItemNoticeCode.MEDIA_AUDIO_ALREADY_MONO,)


def test_audio_v3_sample_rate_explicito_emite_audio_resampled_quando_muda(
    workspace: Workspace, clips: ClipLibrary
) -> None:
    workspace.add("clip.mp4", clips.bytes("mp4"))  # áudio AAC 44100 Hz

    item = ok_item(
        workspace,
        {"audio_format": "wav", "audio_sample_rate_hz": 48000, "thumbnail_count": 0},
    )

    track = probe(workspace.path(item.outputs[0]))
    assert track["sample_rate"] == "48000"
    assert integer_detail(item, "audio_sample_rate_out_hz") == 48000
    assert item.notices == (ItemNoticeCode.AUDIO_RESAMPLED,)


def test_audio_v3_normalize_loudness_registra_lufs_sem_stderr_cru(
    workspace: Workspace, clips: ClipLibrary
) -> None:
    workspace.add("clip.mp4", clips.bytes("mp4"))

    item = ok_item(
        workspace,
        {
            "audio_format": "flac",
            "normalize_loudness": True,
            "thumbnail_count": 0,
        },
    )

    assert item.details["normalize_loudness"] is True
    input_lufs = float(str(item.details["loudnorm_input_lufs"]))
    output_lufs = float(str(item.details["loudnorm_output_lufs"]))
    assert -70.0 <= input_lufs <= 0.0
    assert -25.0 <= output_lufs <= -10.0


def test_transcode_video_vp9_com_e_sem_audio_e_sem_upscale(
    workspace: Workspace, clips: ClipLibrary
) -> None:
    workspace.add("fullhd.mp4", clips.bytes("mp4_full_hd"))  # 1920x1080 com áudio
    workspace.add("mudo.mp4", clips.bytes("mp4_no_audio"))  # 320x240 sem áudio

    report = run_v3(
        workspace,
        {
            "extract_audio": False,
            "thumbnail_count": 0,
            "transcode_video": True,
            "video_max_height": 360,
            "video_quality": "compact",
        },
    )

    with_audio, silent = report.items
    assert isinstance(with_audio, ItemOk)
    assert with_audio.outputs == ("video/fullhd.webm",)
    assert integer_detail(with_audio, "video_output_width") == 640
    assert integer_detail(with_audio, "video_output_height") == 360
    assert integer_detail(with_audio, "video_crf") == 38
    assert with_audio.details["video_output_codec"] == "vp9"
    assert with_audio.details["video_output_container"] == "webm"
    assert with_audio.details["video_output_has_audio"] is True
    assert "audio_format" not in with_audio.details

    webm_a = workspace.path("video/fullhd.webm")
    video_info = probe_stream(webm_a, "v:0")
    assert (video_info["codec_name"], video_info["width"], video_info["height"]) == (
        "vp9",
        "640",
        "360",
    )
    audio_info = probe_stream(webm_a, "a:0")
    assert (audio_info["codec_name"], audio_info["sample_rate"]) == ("opus", "48000")

    assert isinstance(silent, ItemOk)
    assert silent.outputs == ("video/mudo.webm",)
    # 320x240 <= 360p: não faz upscale.
    assert integer_detail(silent, "video_output_width") == 320
    assert integer_detail(silent, "video_output_height") == 240
    assert silent.details["video_output_has_audio"] is False


def test_transcode_video_recusa_acima_de_60s_e_aceita_com_trim_ate_60s(
    workspace: Workspace, clips: ClipLibrary
) -> None:
    workspace.add("longo.mp4", clips.bytes("mp4_65s"))

    rejected = run_v3(
        workspace,
        {"extract_audio": False, "thumbnail_count": 0, "transcode_video": True},
    ).items[0]
    assert isinstance(rejected, ItemRejected)
    assert rejected.code == "VIDEO_TRANSCODE_TOO_LONG"
    assert workspace.files() == []

    # Com trim de 2 s (<= 60 s), aceita e transcodifica apenas o trecho.
    trim_dir = workspace.out_dir.parent / "ws-trim"
    trim_dir.mkdir()
    ws_trim = Workspace(trim_dir)
    ws_trim.add("longo.mp4", clips.bytes("mp4_65s"))
    trimmed = ok_item(
        ws_trim,
        {
            "extract_audio": False,
            "thumbnail_count": 0,
            "transcode_video": True,
            "trim_start_ms": 1000,
            "trim_end_ms": 3000,
        },
    )
    assert trimmed.outputs == ("video/longo.webm",)
    assert duration_s(ws_trim.path("video/longo.webm")) == pytest.approx(2.0, abs=0.25)


def test_transcode_video_remove_metadados_e_e_deterministico(
    clips: ClipLibrary, tmp_path: Path
) -> None:
    outputs = []
    for name in ("a", "b"):
        root = tmp_path / name
        root.mkdir()
        ws = Workspace(root)
        ws.add("meta.mp4", clips.bytes("mp4_metadata"))
        item = ok_item(
            ws,
            {
                "extract_audio": False,
                "thumbnail_count": 0,
                "transcode_video": True,
                "video_quality": "high",
            },
        )
        data = ws.path(item.outputs[0]).read_bytes()
        assert CANARY.encode() not in data
        outputs.append(data)

    assert outputs[0] == outputs[1]


def test_transcode_video_timeout_recusa_apenas_o_item(
    workspace: Workspace, clips: ClipLibrary, tmp_path: Path
) -> None:
    _, ffprobe = require_ffmpeg()
    ffmpeg_slow = tmp_path / "ffmpeg"
    ffmpeg_slow.write_text(f"#!{sys.executable}\nimport time\ntime.sleep(5)\n")
    ffmpeg_slow.chmod(ffmpeg_slow.stat().st_mode | stat.S_IXUSR)

    workspace.add("clip.mp4", clips.bytes("mp4"))
    recipe = MediaMillV3(
        tools=Tools(ffmpeg=ffmpeg_slow, ffprobe=Path(ffprobe)),
        timeouts=CallTimeouts(transcode_s=0.3),
    )
    report = recipe.run(
        params_v3_from_mapping(
            {"extract_audio": False, "thumbnail_count": 0, "transcode_video": True}
        ),
        workspace.inputs,
        FileSystemOutputDir(workspace.out_dir),
        workspace.progress,
    )

    item = report.items[0]
    assert isinstance(item, ItemRejected)
    assert item.code == "MEDIA_TOO_LARGE"
    assert workspace.files() == []


def test_executor_v3_empacota_webm_stored_contact_sheet_e_previews_jpg(
    tmp_path: Path, clips: ClipLibrary
) -> None:
    work = tmp_path / "work"
    inputs = work / "inputs"
    inputs.mkdir(parents=True)
    data = clips.bytes("mp4")
    (inputs / "0000.bin").write_bytes(data)
    job: dict[str, Any] = {
        "recipe_id": "media-mill",
        "recipe_version": 3,
        "parameters": {
            "audio_format": "opus",
            "audio_bitrate_kbps": 96,
            "audio_channels": "mono",
            "thumbnail_count": 3,
            "thumbnail_format": "webp",
            "contact_sheet": True,
            "transcode_video": True,
            "video_max_height": 360,
            "video_quality": "compact",
        },
        "inputs": [
            {
                "position": 0,
                "path": "0000.bin",
                "original_name": "clipe.mp4",
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        ],
    }
    (work / "job.json").write_text(json.dumps(job), encoding="utf-8")

    completed = subprocess.run(  # noqa: S603 - executa o executor no próprio interpretador
        [sys.executable, "-m", "goblinshift.processing.executor", str(work)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    out = work / "out"
    report = json.loads((out / "report.json").read_bytes())
    [item] = report["items"]
    assert item["status"] == "ok"
    assert item["outputs"] == [
        "audio/clipe.opus",
        "thumbnails/clipe-10pct.webp",
        "thumbnails/clipe-50pct.webp",
        "thumbnails/clipe-90pct.webp",
        "thumbnails/clipe-contact-sheet.webp",
        "video/clipe.webm",
    ]
    with zipfile.ZipFile(out / "media-mill.zip") as package:
        methods = {info.filename: info.compress_type for info in package.infolist()}
    assert methods["video/clipe.webm"] == zipfile.ZIP_STORED
    assert methods["thumbnails/clipe-contact-sheet.webp"] == zipfile.ZIP_STORED
    assert methods["audio/clipe.opus"] == zipfile.ZIP_STORED
    assert methods["report.json"] == zipfile.ZIP_DEFLATED
    assert not any(name.startswith("previews/") for name in methods)


@pytest.mark.parametrize(
    "clip",
    [
        "webm_fps_beyond_declared",
        "webm_audio_beyond_duration",
        "webm_audio_timestamps_compressed",
    ],
)
def test_transcode_video_recusa_fps_ou_faixa_alem_da_duracao_declarada(
    workspace: Workspace, clips: ClipLibrary, clip: str
) -> None:
    workspace.add("hostil.webm", clips.bytes(clip))

    item = run_v3(
        workspace,
        {
            "extract_audio": False,
            "thumbnail_count": 0,
            "transcode_video": True,
        },
    ).items[0]

    assert isinstance(item, ItemRejected)
    assert item.code == "MEDIA_TOO_LARGE"
    assert workspace.files() == []


def test_transcode_video_com_trim_start_ate_o_fim_aceita_clipe_valido(
    workspace: Workspace, clips: ClipLibrary
) -> None:
    workspace.add("clip.mp4", clips.bytes("mp4"))

    item = ok_item(
        workspace,
        {
            "extract_audio": False,
            "thumbnail_count": 0,
            "transcode_video": True,
            "trim_start_ms": 500,
        },
    )

    assert item.outputs == ("video/clip.webm",)
    assert duration_s(workspace.path("video/clip.webm")) == pytest.approx(1.5, abs=0.3)
