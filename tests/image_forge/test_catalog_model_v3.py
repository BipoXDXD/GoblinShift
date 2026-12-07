"""Parâmetros do image-forge v3 no catálogo: superconjunto da v2, AVIF/PNG/target e sem PIL."""

import subprocess
import sys
from dataclasses import replace
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from goblinshift.catalog import CATALOG
from goblinshift.catalog.image_forge_v3 import ImageForgeV3Parameters
from goblinshift.processing.image_forge import (
    OutputFormatV3,
    ParamsV3,
    params_v2_from_mapping,
    params_v3_from_mapping,
)
from goblinshift.processing.image_forge.geometry import FitMode
from goblinshift.processing.image_forge.params import HexColor
from goblinshift.processing.image_forge.plan import plan_from_v2, plan_from_v3

DEFAULTS = {
    "avif_quality": 65,
    "fit": "contain",
    "jpeg_background": "#FFFFFF",
    "jpeg_quality": 85,
    "make_thumbnails": False,
    "max_height": 1600,
    "max_width": 1600,
    "output_format": "preserve",
    "png_optimize": False,
    "png_quantize_colors": None,
    "scale_percent": 100,
    "target_max_bytes": None,
    "webp_lossless": False,
    "webp_quality": 80,
}

_side = st.integers(min_value=16, max_value=4096)
_hex = st.integers(min_value=0, max_value=0xFFFFFF).map(lambda value: f"#{value:06x}")


@st.composite
def v2_params(draw: st.DrawFn) -> dict[str, object]:
    output_format = draw(st.sampled_from(["preserve", "jpeg", "png", "webp"]))
    fit = draw(st.sampled_from(["contain", "cover", "pad", "scale"]))
    raw: dict[str, object] = {
        "output_format": output_format,
        "fit": fit,
        "make_thumbnails": draw(st.booleans()),
    }
    if fit == "scale":
        raw["scale_percent"] = draw(st.integers(min_value=1, max_value=100))
    else:
        raw["max_width"] = draw(_side)
        raw["max_height"] = draw(_side)
    if output_format in {"preserve", "jpeg"}:
        raw["jpeg_quality"] = draw(st.integers(min_value=60, max_value=95))
        raw["jpeg_background"] = draw(_hex)
    if output_format in {"preserve", "webp"}:
        lossless = draw(st.booleans())
        raw["webp_lossless"] = lossless
        if not lossless:
            raw["webp_quality"] = draw(st.integers(min_value=60, max_value=95))
    return raw


@given(v2_params())
def test_parametros_da_v2_valem_na_v3_com_o_mesmo_plano(raw: dict[str, object]) -> None:
    v2 = CATALOG.resolve("image-forge", 2, raw)
    v3_model = ImageForgeV3Parameters.model_validate(v2)
    v3_resolved = v3_model.model_dump(mode="json")
    expected_plan = replace(
        plan_from_v2(params_v2_from_mapping(v2)),
        output=OutputFormatV3(str(v2["output_format"])),
    )
    assert plan_from_v3(params_v3_from_mapping(v3_resolved)) == expected_plan


def test_defaults_resolvidos_da_v3() -> None:
    assert ImageForgeV3Parameters.model_validate({}).model_dump(mode="json") == DEFAULTS


def test_converte_para_params_v3_da_biblioteca() -> None:
    model = ImageForgeV3Parameters.model_validate(
        {
            "fit": "pad",
            "output_format": "avif",
            "avif_quality": 72,
            "target_max_bytes": 4096,
            "max_width": 400,
        }
    )
    assert model.to_params() == ParamsV3(
        fit=FitMode.PAD,
        output_format=OutputFormatV3.AVIF,
        avif_quality=72,
        target_max_bytes=4096,
        max_width=400,
        jpeg_background=HexColor(255, 255, 255),
    )


def test_combinacao_invalida_vira_erro_de_validacao() -> None:
    with pytest.raises(ValidationError, match="target_max_bytes"):
        ImageForgeV3Parameters.model_validate({"output_format": "png", "target_max_bytes": 4096})


@pytest.mark.parametrize(
    ("raw", "location"),
    [
        ({"avif_quality": 29}, "avif_quality"),
        ({"avif_quality": 96}, "avif_quality"),
        ({"png_optimize": "sim"}, "png_optimize"),
        ({"png_quantize_colors": 1}, "png_quantize_colors"),
        ({"png_quantize_colors": 257}, "png_quantize_colors"),
        ({"target_max_bytes": 1023}, "target_max_bytes"),
        ({"target_max_bytes": 50 * 1024 * 1024 + 1}, "target_max_bytes"),
        ({"extra": 1}, "extra"),
    ],
)
def test_valor_invalido_aponta_o_campo(raw: dict[str, Any], location: str) -> None:
    with pytest.raises(ValidationError) as caught:
        ImageForgeV3Parameters.model_validate(raw)
    assert [error["loc"][0] for error in caught.value.errors()] == [location]


def test_schema_da_v3_publica_os_novos_campos_e_enums() -> None:
    schema = ImageForgeV3Parameters.model_json_schema()

    def field(name: str) -> dict[str, Any]:
        node: dict[str, Any] = schema["properties"][name]
        if "$ref" in node:
            node = {**schema["$defs"][node["$ref"].removeprefix("#/$defs/")], **node}
        return node

    assert schema["title"] == "ImageForgeV3Parameters"
    assert field("output_format")["enum"] == ["preserve", "jpeg", "png", "webp", "avif"]
    assert (field("avif_quality")["minimum"], field("avif_quality")["maximum"]) == (30, 95)


def test_importar_o_modelo_v3_nao_carrega_o_pil() -> None:
    code = (
        "import sys, goblinshift.catalog.image_forge_v3;"
        "sys.exit(1 if any(m == 'PIL' or m.startswith('PIL.') for m in sys.modules) else 0)"
    )
    result = subprocess.run([sys.executable, "-c", code], check=False)  # noqa: S603 - código fixo
    assert result.returncode == 0
