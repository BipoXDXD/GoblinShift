"""Image Forge v3 de ponta a ponta: AVIF, PNG otimizado/quantizado e target_max_bytes."""

import io

import pytest
from PIL import Image, features

from goblinshift.processing.image_forge import OutputFormatV3, ParamsV3
from goblinshift.processing.image_forge.encoding import SaveFormat, encode
from goblinshift.processing.image_forge.params import WHITE
from goblinshift.processing.image_forge.recipe import ImageForgeV3
from goblinshift.processing.output_dir import FileSystemOutputDir
from goblinshift.processing.recipe import ItemWarningCode, Report
from goblinshift.runs.comparison import ImageComparison, ImageFormat, comparison_from_report
from tests.image_forge import icc, media
from tests.image_forge.conftest import Workspace, only_ok

CANARY = "CANARIO-AVIF-E-PNG-V3"


def run_v3(work: Workspace, params: ParamsV3) -> Report:
    return ImageForgeV3().run(params, work.inputs, FileSystemOutputDir(work.out_dir), work.progress)


def test_pillow_suporta_avif() -> None:
    assert features.check("avif") is True


def test_v3_converte_para_avif_com_miniatura_e_sem_metadados(work: Workspace) -> None:
    noisy = Image.effect_noise((64, 64), 30).convert("RGB")
    data = media.jpeg(
        noisy,
        exif=media.exif(orientation=1, with_gps=True),
        icc_profile=icc.rgb_profile(icc.SRGB, "sRGB"),
        xmp=f"<x:xmpmeta>{CANARY}</x:xmpmeta>".encode(),
    )
    work.add("foto.jpg", data)

    item = only_ok(
        run_v3(
            work,
            ParamsV3(output_format=OutputFormatV3.AVIF, avif_quality=55, make_thumbnails=True),
        )
    )

    assert work.files() == ["images/foto.avif", "thumbnails/foto.avif"]
    assert item.details["format_after"] == "avif"
    assert comparison_from_report("image-forge", item.counts, item.details) == ImageComparison(
        64, 64, 64, 64, ImageFormat.JPEG, ImageFormat.AVIF, len(data)
    )
    raw_avif = work.output("images/foto.avif")
    assert CANARY.encode() not in raw_avif
    assert b"Exif" not in raw_avif
    reopened = work.open_output("images/foto.avif")
    assert reopened.format == "AVIF"
    assert reopened.mode == "RGB"
    assert not reopened.getexif()
    assert not {"exif", "icc_profile", "xmp"} & set(reopened.info)


@pytest.mark.parametrize(
    ("mode", "color", "expected_mode"),
    [
        ("L", 120, "RGB"),
        ("LA", (120, 128), "RGBA"),
        ("RGBA", (10, 20, 30, 128), "RGBA"),
    ],
)
def test_avif_converte_cinza_como_webp_e_preserva_alfa(
    mode: str, color: object, expected_mode: str
) -> None:
    buf = io.BytesIO()
    encode(
        media.solid(mode, (16, 16), color),
        SaveFormat.AVIF,
        buf,
        jpeg_quality=85,
        jpeg_background=WHITE,
    )
    reopened = Image.open(io.BytesIO(buf.getvalue()))
    reopened.load()
    assert reopened.format == "AVIF"
    assert reopened.mode == expected_mode


def test_v3_png_optimize_e_quantize_rgb_e_rgba(work: Workspace) -> None:
    gradient = Image.new("RGBA", (64, 64))
    gradient.putdata(
        [(x * 4, y * 4, (x + y) * 2, 128 + (x % 128)) for y in range(64) for x in range(64)]
    )
    work.add("grad.png", media.png(gradient))

    plain_work = work
    item = only_ok(
        run_v3(
            plain_work,
            ParamsV3(output_format=OutputFormatV3.PNG, png_optimize=True, png_quantize_colors=16),
        )
    )

    assert item.details["format_after"] == "png"
    reopened = plain_work.open_output("images/grad.png")
    assert reopened.format == "PNG"
    assert reopened.mode == "P"
    assert "transparency" in reopened.info
    assert not {"exif", "icc_profile"} & set(reopened.info)


def test_v3_png_quantize_la_e_rgb(work: Workspace) -> None:
    work.add("rgb.png", media.png(Image.effect_noise((32, 32), 40).convert("RGB")))
    work.add("la.png", media.png(media.solid("LA", (16, 16), (120, 200))))

    report = run_v3(work, ParamsV3(output_format=OutputFormatV3.PNG, png_quantize_colors=8))
    assert len(report.items) == 2
    assert work.open_output("images/rgb.png").mode == "P"
    assert work.open_output("images/la.png").mode == "P"
    assert "transparency" in work.open_output("images/la.png").info


def test_v3_target_max_bytes_atendido_na_qualidade_configurada(work: Workspace) -> None:
    work.add("a.jpg", media.jpeg(media.solid("RGB", (64, 64), (10, 20, 30))))

    item = only_ok(
        run_v3(
            work,
            ParamsV3(output_format=OutputFormatV3.JPEG, jpeg_quality=85, target_max_bytes=50_000),
        )
    )

    assert item.warnings == ()
    assert item.details["target_max_bytes"] == 50_000
    assert item.details["target_max_bytes_met"] is True
    assert item.details["target_search_iterations"] == 0
    assert item.details["effective_quality"] == 85
    assert len(work.output("images/a.jpg")) <= 50_000


def _encode_lossy(image: Image.Image, output_format: OutputFormatV3, quality: int) -> bytes:
    buf = io.BytesIO()
    fmt = SaveFormat(output_format.value)
    match output_format:
        case OutputFormatV3.JPEG:
            encode(image, fmt, buf, jpeg_quality=quality, jpeg_background=WHITE)
        case OutputFormatV3.WEBP:
            encode(image, fmt, buf, jpeg_quality=85, jpeg_background=WHITE, webp_quality=quality)
        case OutputFormatV3.AVIF:
            encode(image, fmt, buf, jpeg_quality=85, jpeg_background=WHITE, avif_quality=quality)
        case _:
            raise AssertionError(output_format)
    return buf.getvalue()


@pytest.mark.parametrize(
    ("output_format", "kwargs"),
    [
        (OutputFormatV3.JPEG, {"jpeg_quality": 95}),
        (OutputFormatV3.WEBP, {"webp_quality": 95}),
        (OutputFormatV3.AVIF, {"avif_quality": 95}),
    ],
)
def test_v3_target_max_bytes_busca_binaria_encontra_qualidade_que_cabe(
    work: Workspace, output_format: OutputFormatV3, kwargs: dict[str, int]
) -> None:
    noisy = Image.effect_noise((400, 400), 60).convert("RGB")
    work.add("ruido.png", media.png(noisy))

    # Mede o tamanho na qualidade 95 e na mínima para escolher um alvo intermediário garantido.
    fmt = SaveFormat(output_format.value)
    min_q = 30 if output_format is OutputFormatV3.AVIF else 60
    high_size = len(_encode_lossy(noisy, output_format, 95))
    low_size = len(_encode_lossy(noisy, output_format, min_q))
    assert low_size < high_size
    target = max(1024, (low_size + high_size) // 2)
    assert low_size <= target < high_size

    item = only_ok(
        run_v3(
            work,
            ParamsV3(output_format=output_format, target_max_bytes=target, **kwargs),  # type: ignore[arg-type]
        )
    )

    out_name = f"images/ruido{fmt.extension}"
    assert len(work.output(out_name)) <= target
    assert item.warnings == ()
    assert item.details["target_max_bytes"] == target
    assert item.details["target_max_bytes_met"] is True
    iterations = item.details["target_search_iterations"]
    assert isinstance(iterations, int) and 1 <= iterations <= 8
    effective_q = item.details["effective_quality"]
    assert isinstance(effective_q, int) and min_q <= effective_q < 95


def test_v3_target_max_bytes_nao_atingido_emite_aviso_e_grava_menor(work: Workspace) -> None:
    noisy = Image.effect_noise((600, 600), 80).convert("RGB")
    work.add("pesada.png", media.png(noisy))

    item = only_ok(
        run_v3(
            work,
            ParamsV3(output_format=OutputFormatV3.JPEG, jpeg_quality=90, target_max_bytes=1024),
        )
    )

    assert len(item.warnings) == 1
    assert item.warnings[0].code == ItemWarningCode.IMAGE_TARGET_SIZE_UNMET
    assert item.details["target_max_bytes"] == 1024
    assert item.details["target_max_bytes_met"] is False
    iterations = item.details["target_search_iterations"]
    assert isinstance(iterations, int) and 1 <= iterations <= 8
    assert item.details["effective_quality"] == 60
    assert len(work.output("images/pesada.jpg")) > 1024


def test_v3_sem_target_max_bytes_nao_emite_chaves_de_busca_no_details(work: Workspace) -> None:
    work.add("a.jpg", media.jpeg(media.solid("RGB", (32, 32), (10, 20, 30))))

    item = only_ok(run_v3(work, ParamsV3()))

    assert not {
        "target_max_bytes",
        "target_max_bytes_met",
        "target_search_iterations",
        "effective_quality",
    } & set(item.details)


def test_v3_png_optimize_sem_quantize_gera_png_limpo(work: Workspace) -> None:
    img = Image.effect_noise((64, 64), 30).convert("RGB")
    work.add("a.png", media.png(img))

    item = only_ok(run_v3(work, ParamsV3(output_format=OutputFormatV3.PNG, png_optimize=True)))

    assert item.details["format_after"] == "png"
    reopened = work.open_output("images/a.png")
    assert reopened.format == "PNG"
    assert reopened.mode == "RGB"
    assert reopened.info == {}


def test_v3_target_max_bytes_com_miniatura_e_qualidade_minima_insuficiente(work: Workspace) -> None:
    noisy = Image.effect_noise((400, 400), 80).convert("RGB")
    work.add("pesada.png", media.png(noisy))

    item = only_ok(
        run_v3(
            work,
            ParamsV3(
                output_format=OutputFormatV3.JPEG,
                jpeg_quality=60,
                target_max_bytes=1024,
                make_thumbnails=True,
            ),
        )
    )

    assert work.files() == ["images/pesada.jpg", "thumbnails/pesada.jpg"]
    assert item.warnings[0].code == ItemWarningCode.IMAGE_TARGET_SIZE_UNMET
    assert item.details["target_max_bytes_met"] is False
    assert item.details["target_search_iterations"] == 0
    assert item.details["effective_quality"] == 60
    assert len(work.output("images/pesada.jpg")) > 1024
