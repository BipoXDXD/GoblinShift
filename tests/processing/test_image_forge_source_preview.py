"""Testes de `source_preview` no image-forge, prioridade no teto de 220 arquivos e coleta."""

import io
import json
import uuid
from pathlib import Path

import pytest
from PIL import Image, ImageCms

from goblinshift.files.states import ArtifactRole
from goblinshift.processing.executor.job import InputEntry, Job
from goblinshift.processing.executor.report_file import encode_report
from goblinshift.processing.image_forge import OutputFormat, Params, ParamsV2
from goblinshift.processing.image_forge.geometry import FitMode
from goblinshift.processing.image_forge.recipe import ImageForgeV1, ImageForgeV2
from goblinshift.processing.output_dir import DEFAULT_MAX_FILES, FileSystemOutputDir
from goblinshift.processing.previews import PendingPreview, write_previews
from goblinshift.processing.recipe import InputFile, ItemOk, OutputRole, Preview, Report
from goblinshift.runs.worker.candidate_writer import _files_to_publish, _preview_sources
from goblinshift.runs.worker.collection import CollectionError, collect_outputs
from tests.image_forge import media
from tests.image_forge.conftest import Workspace, only_ok

JPEG_MAGIC = b"\xff\xd8\xff"
APP1_MARKER = 0xE1


@pytest.fixture
def work(tmp_path: Path) -> Workspace:
    return Workspace(tmp_path)


def _jpeg_from_bytes(data: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(data))
    image.load()
    return image


def test_source_preview_remove_exif_gps_icc_e_aplica_orientacao(work: Workspace) -> None:
    icc = ImageCms.createProfile("sRGB")
    icc_bytes = ImageCms.ImageCmsProfile(icc).tobytes()
    raw_image = media.solid("RGB", (1200, 600), (30, 120, 210))
    source_bytes = media.jpeg(
        raw_image,
        exif=media.exif(orientation=6, with_gps=True),
        icc_profile=icc_bytes,
    )
    work.add("Foto.JPG", source_bytes)

    item = only_ok(work.run(Params(max_width=200, max_height=200)))

    assert item.previews == (
        Preview("previews/Foto.jpg", "images/Foto.jpg", role="preview"),
        Preview("previews/Foto-before.jpg", "images/Foto.jpg", role="source_preview"),
    )
    before_bytes = work.output("previews/Foto-before.jpg")
    assert before_bytes.startswith(JPEG_MAGIC)
    assert APP1_MARKER not in media.jpeg_markers(before_bytes)
    with _jpeg_from_bytes(before_bytes) as before:
        assert before.format == "JPEG"
        # Orientação 6 (90° horário): 1200x600 vira 600x1200, reduzido a 256x512.
        assert before.size == (256, 512)
        assert not before.getexif()
        assert "icc_profile" not in before.info


def test_source_preview_compoe_transparencia_sobre_fundo_branco(work: Workspace) -> None:
    rgba = Image.new("RGBA", (64, 64), (10, 20, 30, 0))
    rgba.paste((200, 10, 10, 255), (24, 24, 40, 40))
    work.add("alfa.png", media.png(rgba))

    item = only_ok(work.run(Params(output_format=OutputFormat.PNG)))

    assert item.previews == (
        Preview("previews/alfa.jpg", "images/alfa.png", role="preview"),
        Preview("previews/alfa-before.jpg", "images/alfa.png", role="source_preview"),
    )
    with _jpeg_from_bytes(work.output("previews/alfa-before.jpg")) as before:
        assert before.mode == "RGB"
        assert before.size == (64, 64)
        corner = before.getpixel((0, 0))
        assert isinstance(corner, tuple)
        assert all(channel >= 245 for channel in corner)


def test_v2_tambem_gera_source_preview_antes_do_corte_cover(work: Workspace) -> None:
    work.add("largo.png", media.png(media.solid("RGB", (1200, 600), (40, 80, 120))))

    report = ImageForgeV2().run(
        ParamsV2(fit=FitMode.COVER, max_width=200, max_height=200),
        work.inputs,
        FileSystemOutputDir(work.out_dir),
        work.progress,
    )
    item = only_ok(report)

    assert item.previews == (
        Preview("previews/largo.jpg", "images/largo.png", role="preview"),
        Preview("previews/largo-before.jpg", "images/largo.png", role="source_preview"),
    )
    assert work.open_output("previews/largo.jpg").size == (200, 200)
    assert work.open_output("previews/largo-before.jpg").size == (512, 256)


def test_write_previews_grava_todos_os_previews_de_saida_antes_de_source_preview(
    tmp_path: Path,
) -> None:
    out = FileSystemOutputDir(tmp_path, max_files=3, max_bytes=1024 * 1024)
    pending = [
        PendingPreview(0, "images/a.png", "a-before.jpg", b"before-0", role="source_preview"),
        PendingPreview(0, "images/a.png", "a.jpg", b"after-0", role="preview"),
        PendingPreview(1, "images/b.png", "b-before.jpg", b"before-1", role="source_preview"),
        PendingPreview(1, "images/b.png", "b.jpg", b"after-1", role="preview"),
    ]

    written = write_previews(out, pending)

    assert written == {
        0: (
            Preview("previews/a.jpg", "images/a.png", role="preview"),
            Preview("previews/a-before.jpg", "images/a.png", role="source_preview"),
        ),
        1: (Preview("previews/b.jpg", "images/b.png", role="preview"),),
    }
    assert [name for name, _role in out.created] == [
        "previews/a.jpg",
        "previews/b.jpg",
        "previews/a-before.jpg",
    ]


def test_lote_de_100_imagens_com_miniaturas_nao_perde_saida_nem_preview_por_source_preview(
    work: Workspace,
) -> None:
    sample = media.png(media.solid("RGB", (16, 16), (40, 80, 120)))
    for index in range(100):
        work.add(f"img_{index:03d}.png", sample)

    out = FileSystemOutputDir(work.out_dir)
    report = ImageForgeV1().run(Params(make_thumbnails=True), work.inputs, out, work.progress)

    assert len(out.created) == DEFAULT_MAX_FILES
    content_outputs = [
        item for item in report.items if isinstance(item, ItemOk) for _ in item.outputs
    ]
    assert len(content_outputs) == 200
    previews = [p for item in report.items if isinstance(item, ItemOk) for p in item.previews]
    assert len(previews) == 20
    assert all(p.role == "preview" for p in previews)


def test_lote_de_100_imagens_sem_miniaturas_grava_100_previews_e_20_source_previews(
    work: Workspace,
) -> None:
    sample = media.png(media.solid("RGB", (16, 16), (40, 80, 120)))
    for index in range(100):
        work.add(f"img_{index:03d}.png", sample)

    out = FileSystemOutputDir(work.out_dir)
    report = ImageForgeV1().run(Params(make_thumbnails=False), work.inputs, out, work.progress)

    assert len(out.created) == DEFAULT_MAX_FILES
    previews = [p for item in report.items if isinstance(item, ItemOk) for p in item.previews]
    assert sum(1 for p in previews if p.role == "preview") == 100
    assert sum(1 for p in previews if p.role == "source_preview") == 20
    assert [role for _, role in out.created[100:]] == [OutputRole.PREVIEW] * 120


def test_report_file_omite_role_no_preview_padrao_e_serializa_source_preview() -> None:
    job = Job(
        recipe_id="image-forge",
        recipe_version=1,
        parameters={},
        inputs=(InputEntry(0, "0000.bin", "a.png", 10, "0" * 64),),
    )
    report = Report(
        [
            ItemOk(
                0,
                outputs=("images/a.png",),
                previews=(
                    Preview("previews/a.jpg", "images/a.png"),
                    Preview("previews/a-before.jpg", "images/a.png", role="source_preview"),
                ),
            )
        ]
    )

    document = json.loads(encode_report(report, job))

    assert document["items"][0]["previews"] == [
        {"path": "previews/a.jpg", "of": "images/a.png"},
        {"path": "previews/a-before.jpg", "of": "images/a.png", "role": "source_preview"},
    ]


def test_coleta_e_candidate_writer_propagam_source_preview(tmp_path: Path) -> None:
    out = tmp_path / "out"
    (out / "images").mkdir(parents=True)
    (out / "previews").mkdir(parents=True)
    (out / "images" / "a.png").write_bytes(b"png-data")
    (out / "previews" / "a.jpg").write_bytes(JPEG_MAGIC + b"\xe0after")
    (out / "previews" / "a-before.jpg").write_bytes(JPEG_MAGIC + b"\xe0before")
    report = {
        "schema_version": 1,
        "recipe_id": "image-forge",
        "recipe_version": 1,
        "summary": {"inputs": 1, "ok": 1, "rejected": 0, "duplicates": 0, "outputs": 1},
        "items": [
            {
                "position": 0,
                "original_name": "a.png",
                "status": "ok",
                "outputs": ["images/a.png"],
                "counts": {},
                "details": {},
                "warnings": [],
                "previews": [
                    {"path": "previews/a.jpg", "of": "images/a.png"},
                    {
                        "path": "previews/a-before.jpg",
                        "of": "images/a.png",
                        "role": "source_preview",
                    },
                ],
                "notices": [],
            }
        ],
        "warnings": [],
        "details": {},
    }
    (out / "report.json").write_bytes(json.dumps(report).encode("utf-8"))

    collected = collect_outputs(out, input_count=1, recipe_id="image-forge")

    assert [(p.file.name, p.of, p.role) for p in collected.previews] == [
        ("previews/a.jpg", "images/a.png", "preview"),
        ("previews/a-before.jpg", "images/a.png", "source_preview"),
    ]
    publish_roles = [(f.name, role) for f, role in _files_to_publish(collected)]
    assert publish_roles == [
        ("images/a.png", ArtifactRole.OUTPUT),
        ("previews/a.jpg", ArtifactRole.PREVIEW),
        ("previews/a-before.jpg", ArtifactRole.SOURCE_PREVIEW),
        ("report.json", ArtifactRole.REPORT),
    ]
    assert _preview_sources(collected) == {
        "previews/a.jpg": "images/a.png",
        "previews/a-before.jpg": "images/a.png",
    }


@pytest.mark.parametrize(
    ("preview_entry", "files"),
    [
        (
            {"path": "previews/a-before.jpg", "of": "images/a.png", "role": "admin"},
            {"previews/a-before.jpg": JPEG_MAGIC + b"\xe0"},
        ),
        (
            {"path": "previews/a-before.csv", "of": "images/a.png", "role": "source_preview"},
            {"previews/a-before.csv": b"col\r\n1\r\n"},
        ),
        (
            {"path": "previews/a-before.jpg", "of": "images/a.png", "role": "source_preview"},
            {"previews/a-before.jpg": b"<svg onload=alert(1)>"},
        ),
    ],
    ids=["papel-invalido", "source-preview-nao-jpg", "source-preview-sem-magic-jpeg"],
)
def test_coleta_recusa_source_preview_invalido(
    tmp_path: Path, preview_entry: dict[str, object], files: dict[str, bytes]
) -> None:
    out = tmp_path / "out"
    (out / "images").mkdir(parents=True)
    (out / "previews").mkdir(parents=True)
    (out / "images" / "a.png").write_bytes(b"png-data")
    for rel, content in files.items():
        (out / rel).write_bytes(content)
    report = {
        "schema_version": 1,
        "recipe_id": "image-forge",
        "recipe_version": 1,
        "summary": {"inputs": 1, "ok": 1, "rejected": 0, "duplicates": 0, "outputs": 1},
        "items": [
            {
                "position": 0,
                "original_name": "a.png",
                "status": "ok",
                "outputs": ["images/a.png"],
                "counts": {},
                "details": {},
                "warnings": [],
                "previews": [preview_entry],
                "notices": [],
            }
        ],
        "warnings": [],
        "details": {},
    }
    (out / "report.json").write_bytes(json.dumps(report).encode("utf-8"))

    with pytest.raises(CollectionError):
        collect_outputs(out, input_count=1, recipe_id="image-forge")


def test_preview_rejeita_papel_invalido() -> None:
    with pytest.raises(ValueError, match="papel de preview inválido"):
        Preview("previews/a.jpg", "images/a.png", role="other")  # type: ignore[arg-type]


def test_input_file_placeholder_nao_quebra_import() -> None:
    assert isinstance(uuid.uuid4(), uuid.UUID)
    assert InputFile(0, Path("x"), "x.png", 0, "0" * 64).position == 0
