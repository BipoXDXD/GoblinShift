"""Registro de receitas: `(recipe_id, recipe_version)` → implementação.

Um `dict` simples, sem hierarquia de classes (docs/GoblinShiftPlan.md, 3.2). Cada entrada sabe
converter os parâmetros já resolvidos pelo catálogo (JSON canônico) no modelo da própria versão
antes de rodá-la.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Protocol

from goblinshift.processing import csv_janitor, downloads_detox, image_forge, media_mill, pdf_press
from goblinshift.processing.csv_janitor import recipe as csv_janitor_recipe
from goblinshift.processing.downloads_detox import V1_FORMATS, V2_FORMATS, DownloadsDetox
from goblinshift.processing.image_forge.recipe import ImageForgeV1, ImageForgeV2, ImageForgeV3
from goblinshift.processing.media_mill.recipe import MediaMillV1, MediaMillV2, MediaMillV3
from goblinshift.processing.pdf_press.recipe import PdfPress
from goblinshift.processing.recipe import InputFile, OutputDir, Progress, Recipe, Report

type RecipeKey = tuple[str, int]


class RegisteredRecipe(Protocol):
    def execute(
        self,
        raw_params: Mapping[str, object],
        inputs: Sequence[InputFile],
        out: OutputDir,
        progress: Progress,
    ) -> Report: ...


@dataclass(frozen=True)
class _Bound[P]:
    parse_params: Callable[[Mapping[str, object]], P]
    recipe: Recipe[P]

    def execute(
        self,
        raw_params: Mapping[str, object],
        inputs: Sequence[InputFile],
        out: OutputDir,
        progress: Progress,
    ) -> Report:
        return self.recipe.run(self.parse_params(raw_params), inputs, out, progress)


_CSV_JANITOR_V1: _Bound[csv_janitor.Params] = _Bound(
    csv_janitor.params_from_mapping, csv_janitor_recipe.CsvJanitor()
)
# A mesma receita nas duas versões; muda só o parser, e o da v1 recusa as opções da v2.
_CSV_JANITOR_V2: _Bound[csv_janitor.Params] = _Bound(
    csv_janitor.params_v2_from_mapping, csv_janitor_recipe.CsvJanitor()
)
_CSV_JANITOR_V3: _Bound[csv_janitor.Params] = _Bound(
    csv_janitor.params_v3_from_mapping, csv_janitor_recipe.CsvJanitor(include_column_stats=True)
)
_IMAGE_FORGE_V1: _Bound[image_forge.Params] = _Bound(
    image_forge.params_from_mapping, ImageForgeV1()
)
_IMAGE_FORGE_V2: _Bound[image_forge.ParamsV2] = _Bound(
    image_forge.params_v2_from_mapping, ImageForgeV2()
)
_IMAGE_FORGE_V3: _Bound[image_forge.ParamsV3] = _Bound(
    image_forge.params_v3_from_mapping, ImageForgeV3()
)
_DOWNLOADS_DETOX_V1: _Bound[downloads_detox.Params] = _Bound(
    downloads_detox.params_from_mapping, DownloadsDetox(accepted=V1_FORMATS)
)
# Mesmos parâmetros nas duas versões; a v2 muda só os formatos aceitos.
_DOWNLOADS_DETOX_V2: _Bound[downloads_detox.Params] = _Bound(
    downloads_detox.params_from_mapping, DownloadsDetox(accepted=V2_FORMATS)
)
_DOWNLOADS_DETOX_V3: _Bound[downloads_detox.Params] = _Bound(
    downloads_detox.params_v3_from_mapping,
    DownloadsDetox(accepted=V2_FORMATS, report_anomalies=True),
)
_MEDIA_MILL_V1: _Bound[media_mill.Params] = _Bound(media_mill.params_from_mapping, MediaMillV1())
_MEDIA_MILL_V2: _Bound[media_mill.ParamsV2] = _Bound(
    media_mill.params_v2_from_mapping, MediaMillV2()
)
_MEDIA_MILL_V3: _Bound[media_mill.ParamsV3] = _Bound(
    media_mill.params_v3_from_mapping, MediaMillV3()
)

_PDF_PRESS_V1: _Bound[pdf_press.Params] = _Bound(pdf_press.params_from_mapping, PdfPress())
# Como no csv-janitor: a mesma receita, e o parser da v1 recusa os intervalos e as opções da v2.
_PDF_PRESS_V2: _Bound[pdf_press.Params] = _Bound(pdf_press.params_v2_from_mapping, PdfPress())
_PDF_PRESS_V3: _Bound[pdf_press.Params] = _Bound(pdf_press.params_v3_from_mapping, PdfPress())

RECIPES: Mapping[RecipeKey, RegisteredRecipe] = MappingProxyType(
    {
        (csv_janitor_recipe.RECIPE_ID, csv_janitor_recipe.VERSION): _CSV_JANITOR_V1,
        (csv_janitor_recipe.RECIPE_ID, csv_janitor_recipe.VERSION_2): _CSV_JANITOR_V2,
        (csv_janitor_recipe.RECIPE_ID, csv_janitor_recipe.VERSION_3): _CSV_JANITOR_V3,
        (image_forge.RECIPE_ID, image_forge.VERSION): _IMAGE_FORGE_V1,
        (image_forge.RECIPE_ID, image_forge.VERSION_2): _IMAGE_FORGE_V2,
        (image_forge.RECIPE_ID, image_forge.VERSION_3): _IMAGE_FORGE_V3,
        (downloads_detox.RECIPE_ID, downloads_detox.VERSION): _DOWNLOADS_DETOX_V1,
        (downloads_detox.RECIPE_ID, downloads_detox.VERSION_2): _DOWNLOADS_DETOX_V2,
        (downloads_detox.RECIPE_ID, downloads_detox.VERSION_3): _DOWNLOADS_DETOX_V3,
        (media_mill.RECIPE_ID, media_mill.VERSION): _MEDIA_MILL_V1,
        (media_mill.RECIPE_ID, media_mill.VERSION_2): _MEDIA_MILL_V2,
        (media_mill.RECIPE_ID, media_mill.VERSION_3): _MEDIA_MILL_V3,
        (pdf_press.RECIPE_ID, pdf_press.VERSION): _PDF_PRESS_V1,
        (pdf_press.RECIPE_ID, pdf_press.VERSION_2): _PDF_PRESS_V2,
        (pdf_press.RECIPE_ID, pdf_press.VERSION_3): _PDF_PRESS_V3,
    }
)
