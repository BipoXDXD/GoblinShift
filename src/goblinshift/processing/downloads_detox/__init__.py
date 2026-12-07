"""Receita downloads-detox (docs/GoblinShiftPlan.md, 1.4), implementada pela frente C da fatia 5.

Só biblioteca padrão: o Detox classifica e copia bytes, nunca decodifica conteúdo.
"""

from goblinshift.processing.downloads_detox.classify import (
    V1_FORMATS,
    V2_FORMATS,
    extension_matches_format,
)
from goblinshift.processing.downloads_detox.params import (
    DEFAULT_NAME_PREFIX,
    MAX_NAME_PREFIX_CHARS,
    MAX_NAME_TEMPLATE_CHARS,
    GroupBy,
    InvalidParametersError,
    NameCase,
    NameMode,
    Params,
    params_from_mapping,
    params_v3_from_mapping,
)
from goblinshift.processing.downloads_detox.recipe import (
    MAX_INPUTS,
    MAX_TOTAL_INPUT_BYTES,
    RECIPE_ID,
    VERSION,
    VERSION_2,
    VERSION_3,
    DownloadsDetox,
)

__all__ = [
    "DEFAULT_NAME_PREFIX",
    "MAX_INPUTS",
    "MAX_NAME_PREFIX_CHARS",
    "MAX_NAME_TEMPLATE_CHARS",
    "MAX_TOTAL_INPUT_BYTES",
    "RECIPE_ID",
    "V1_FORMATS",
    "V2_FORMATS",
    "VERSION",
    "VERSION_2",
    "VERSION_3",
    "DownloadsDetox",
    "GroupBy",
    "InvalidParametersError",
    "NameCase",
    "NameMode",
    "Params",
    "extension_matches_format",
    "params_from_mapping",
    "params_v3_from_mapping",
]
