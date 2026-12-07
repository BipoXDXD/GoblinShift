"""Catálogo: parâmetros estritos, defaults resolvidos e estado das versões (1.3, 1.6 e 1.7)."""

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from goblinshift.catalog import (
    CATALOG,
    Catalog,
    InvalidParametersError,
    RecipeVersionRetiredError,
    SystemPreset,
    UnknownRecipeVersionError,
    VersionStatus,
)
from goblinshift.catalog.csv_janitor_v1 import CsvJanitorV1Parameters
from goblinshift.catalog.versions import (
    COMMON_MAX_INPUT_BYTES,
    CSV_JANITOR_V2_MERGE_DEADLINE,
    DOWNLOADS_DETOX_V2_MERGE_DEADLINE,
    IMAGE_FORGE_V2_MERGE_DEADLINE,
    MEDIA_MILL_V2_MERGE_DEADLINE,
    MEDIA_MILL_V3_MERGE_DEADLINE,
    sunset_after_merge,
)
from goblinshift.files.limits import MAX_FILE_BYTES
from goblinshift.processing import downloads_detox, image_forge
from goblinshift.processing.csv_janitor import (
    CaseMode,
    CaseRule,
    Delimiter,
    Filter,
    FilterOp,
    FormulaGuard,
    InputEncoding,
    Params,
    params_from_mapping,
    params_v2_from_mapping,
)
from goblinshift.processing.csv_janitor import Limits as TableLimits
from goblinshift.processing.registry import RECIPES

TABLE_BYTES = 8 * 1024 * 1024
# Receitas cujo teto por entrada fica abaixo do comum, com o limite do executor que o justifica.
INPUT_CEILING_BELOW_COMMON = {"csv-janitor": TableLimits().table_bytes}
DEFAULTS: dict[str, object] = {
    "case_rules": [],
    "deduplicate_by": [],
    "filters": [],
    "formula_guard": "none",
    "input_delimiter": ",",
    "output_columns": None,
    "output_delimiter": ",",
    "trim_columns": [],
}


def resolve(raw: Any) -> dict[str, object]:
    return CATALOG.resolve("csv-janitor", 1, raw)


def error_locations(raw: Any) -> list[str]:
    with pytest.raises(InvalidParametersError) as error:
        resolve(raw)
    return [".".join(field.location) for field in error.value.errors]


def test_parametros_vazios_recebem_todos_os_defaults() -> None:
    assert resolve({}) == DEFAULTS


def test_defaults_resolvidos_sao_os_defaults_da_biblioteca() -> None:
    assert params_from_mapping(resolve({})) == Params()


def test_resolve_ordena_as_chaves_e_preserva_a_ordem_das_listas() -> None:
    raw = {
        "output_columns": ["b", "a"],
        "filters": [{"value": "x", "op": "eq", "column": "a"}],
    }

    resolved = resolve(raw)

    assert list(resolved) == sorted(resolved)
    assert resolved["output_columns"] == ["b", "a"]
    assert resolved["filters"] == [{"column": "a", "op": "eq", "value": "x"}]


def test_mesmo_comando_com_chaves_em_outra_ordem_resolve_igual() -> None:
    first = resolve({"trim_columns": ["a"], "formula_guard": "tab_prefix", "input_delimiter": ";"})
    second = resolve({"input_delimiter": ";", "formula_guard": "tab_prefix", "trim_columns": ["a"]})

    assert json.dumps(first) == json.dumps(second)


def test_omitir_default_ou_informa_lo_resolve_igual() -> None:
    assert resolve({"formula_guard": "none", "filters": []}) == resolve({})


def test_parametros_resolvidos_viram_os_params_da_biblioteca() -> None:
    raw = {
        "input_delimiter": ";",
        "output_delimiter": "\t",
        "trim_columns": ["nome"],
        "case_rules": [{"column": "uf", "mode": "upper"}],
        "filters": [
            {"column": "uf", "op": "ne", "value": "SP"},
            {"column": "obs", "op": "is_empty"},
        ],
        "deduplicate_by": ["nome", "uf"],
        "output_columns": ["uf", "nome"],
        "formula_guard": "tab_prefix",
    }
    expected = Params(
        input_delimiter=Delimiter.SEMICOLON,
        output_delimiter=Delimiter.TAB,
        trim_columns=("nome",),
        case_rules=(CaseRule("uf", CaseMode.UPPER),),
        filters=(Filter("uf", FilterOp.NE, "SP"), Filter("obs", FilterOp.IS_EMPTY)),
        deduplicate_by=("nome", "uf"),
        output_columns=("uf", "nome"),
        formula_guard=FormulaGuard.TAB_PREFIX,
    )

    assert CsvJanitorV1Parameters.model_validate(raw).to_params() == expected
    assert params_from_mapping(resolve(raw)) == expected


def test_campo_desconhecido_e_recusado() -> None:
    assert error_locations({"trim": ["a"]}) == ["trim"]


def test_campo_desconhecido_dentro_de_filtro_e_recusado() -> None:
    raw = {"filters": [{"column": "a", "op": "eq", "value": "x", "regex": "."}]}

    assert error_locations(raw) == ["filters.0.regex"]


@pytest.mark.parametrize(
    ("raw", "location"),
    [
        ({"trim_columns": "a"}, "trim_columns"),
        ({"trim_columns": [1]}, "trim_columns.0"),
        ({"input_delimiter": "|"}, "input_delimiter"),
        ({"formula_guard": True}, "formula_guard"),
        ({"case_rules": [{"column": "a", "mode": "title"}]}, "case_rules.0.mode"),
        ({"output_columns": []}, "output_columns"),
        ({"filters": [{"column": "a", "op": "eq", "value": 1}]}, "filters.0.value"),
    ],
)
def test_tipo_ou_valor_errado_e_recusado_no_campo(raw: Any, location: str) -> None:
    assert error_locations(raw) == [location]


def test_parametros_que_nao_sao_objeto_sao_recusados() -> None:
    assert error_locations(["a"]) == [""]


def test_cinco_filtros_sao_aceitos_e_seis_recusados() -> None:
    five = [{"column": "a", "op": "is_empty"}] * 5

    assert resolve({"filters": five})["filters"] == [{**f, "value": None} for f in five]
    assert error_locations({"filters": [*five, five[0]]}) == ["filters"]


@pytest.mark.parametrize(
    ("raw", "location"),
    [
        ({"trim_columns": ["a", "a"]}, "trim_columns"),
        ({"deduplicate_by": ["a", "a"]}, "deduplicate_by"),
        ({"output_columns": ["a", "a"]}, "output_columns"),
        (
            {"case_rules": [{"column": "a", "mode": "lower"}, {"column": "a", "mode": "upper"}]},
            "case_rules",
        ),
        ({"filters": [{"column": "a", "op": "is_empty", "value": "x"}]}, "filters.0"),
        ({"filters": [{"column": "a", "op": "eq"}]}, "filters.0"),
        ({"trim_columns": [""]}, "trim_columns.0"),
    ],
)
def test_combinacao_invalida_vira_erro_no_campo(raw: Any, location: str) -> None:
    assert error_locations(raw) == [location]


def test_versao_inexistente_e_recusada() -> None:
    with pytest.raises(UnknownRecipeVersionError):
        CATALOG.resolve("csv-janitor", 99, {})
    with pytest.raises(UnknownRecipeVersionError):
        CATALOG.get_version("nada", 1)


def test_versao_retirada_continua_legivel_mas_nao_resolve() -> None:
    current = CATALOG.get_version("csv-janitor", 1)
    catalog = Catalog([replace(current, status=VersionStatus.RETIRED)])

    assert catalog.get_version("csv-janitor", 1).status is VersionStatus.RETIRED
    with pytest.raises(RecipeVersionRetiredError):
        catalog.resolve("csv-janitor", 1, {})


def test_versao_atual_publica_limites_efetivos() -> None:
    version = CATALOG.get_version("csv-janitor", 3)

    assert version.status is VersionStatus.CURRENT
    assert version.limits == {
        "max_inputs": 5,
        # D8 (ADR 062): a v1 publica o teto da tabela, que o executor aplica, e não o comum.
        "max_input_bytes": TABLE_BYTES,
        "table_bytes": TABLE_BYTES,
        "records": 20_000,
        "columns": 100,
        "record_bytes": 1024 * 1024,
        "field_bytes": 64 * 1024,
    }


def test_toda_versao_declara_o_teto_por_entrada() -> None:
    # A aceitação aplica `max_input_bytes` a cada entrada; o envio só olha o nome (ADR 036). Só o
    # CSV Janitor fica abaixo do teto comum, no teto da tabela que o executor aplica (D8, ADR 062).
    for version in CATALOG.list_versions():
        floor = INPUT_CEILING_BELOW_COMMON.get(version.recipe_id, MAX_FILE_BYTES)
        assert version.limits["max_input_bytes"] >= floor


def test_teto_comum_do_catalogo_e_o_do_envio() -> None:
    assert COMMON_MAX_INPUT_BYTES == MAX_FILE_BYTES


def test_toda_versao_nao_retirada_tem_implementacao_no_registro() -> None:
    for version in CATALOG.list_versions():
        if version.status is not VersionStatus.RETIRED:
            assert (version.recipe_id, version.version) in RECIPES


def test_schema_da_variante_fixa_receita_e_versao_e_recusa_campos_extras() -> None:
    schema = CATALOG.get_version("csv-janitor", 1).variant_schema()

    assert schema["properties"]["recipe_id"] == {"const": "csv-janitor"}
    assert schema["properties"]["recipe_version"] == {"const": 1}
    parameters = schema["properties"]["parameters"]
    assert parameters["additionalProperties"] is False
    assert parameters["properties"]["filters"]["maxItems"] == 5
    assert parameters["properties"]["input_delimiter"]["enum"] == [",", ";", "\t"]
    assert parameters["properties"]["input_delimiter"]["default"] == ","
    filter_item = parameters["properties"]["filters"]["items"]
    assert filter_item["additionalProperties"] is False
    assert "$ref" not in json.dumps(schema)


# --- Receitas da fatia 5 -------------------------------------------------------------------


def test_catalogo_lista_as_receitas_implementadas() -> None:
    keys = {(version.recipe_id, version.version) for version in CATALOG.list_versions()}

    assert keys == {
        ("csv-janitor", 1),
        ("csv-janitor", 2),
        ("csv-janitor", 3),
        ("image-forge", 1),
        ("image-forge", 2),
        ("image-forge", 3),
        ("downloads-detox", 1),
        ("downloads-detox", 2),
        ("downloads-detox", 3),
        ("pdf-press", 1),
        ("pdf-press", 2),
        ("pdf-press", 3),
        ("media-mill", 1),
        ("media-mill", 2),
        ("media-mill", 3),
    }


def test_media_mill_v2_entra_ao_lado_da_v1_com_os_mesmos_limites() -> None:
    v1 = CATALOG.get_version("media-mill", 1)
    v2 = CATALOG.get_version("media-mill", 2)
    v3 = CATALOG.get_version("media-mill", 3)

    assert v2.status is VersionStatus.DEPRECATED
    assert date(2027, 1, 31) == MEDIA_MILL_V3_MERGE_DEADLINE
    assert v2.sunset_at == sunset_after_merge(MEDIA_MILL_V3_MERGE_DEADLINE)
    assert v2.sunset_at == datetime(2027, 6, 1, tzinfo=UTC)
    assert v2.limits == v1.limits
    assert v3.status is VersionStatus.CURRENT
    assert v3.sunset_at is None
    assert v3.limits == {**v1.limits, "max_video_transcode_s": 60}


def test_media_mill_v3_publica_os_quatro_ajustes_prontos() -> None:
    v3 = CATALOG.get_version("media-mill", 3)

    assert [preset.key for preset in v3.system_presets] == [
        "podcast-mp3-mono",
        "storyboard-3x3-webp",
        "clip-webm-720p",
        "audio-lossless-flac",
    ]
    by_key = {preset.key: v3.resolve(preset.parameters) for preset in v3.system_presets}
    assert by_key["podcast-mp3-mono"]["audio_format"] == "mp3"
    assert by_key["podcast-mp3-mono"]["audio_channels"] == "mono"
    assert by_key["podcast-mp3-mono"]["normalize_loudness"] is True
    assert by_key["storyboard-3x3-webp"]["contact_sheet"] is True
    assert by_key["storyboard-3x3-webp"]["thumbnail_count"] == 9
    assert by_key["clip-webm-720p"]["transcode_video"] is True
    assert by_key["clip-webm-720p"]["video_max_height"] == 720
    assert by_key["audio-lossless-flac"]["audio_format"] == "flac"


def test_media_mill_v1_fica_deprecated_por_90_dias_ou_mais() -> None:
    v1 = CATALOG.get_version("media-mill", 1)

    assert v1.status is VersionStatus.DEPRECATED
    assert date(2026, 12, 31) == MEDIA_MILL_V2_MERGE_DEADLINE
    assert v1.sunset_at == sunset_after_merge(MEDIA_MILL_V2_MERGE_DEADLINE)
    assert v1.sunset_at == datetime(2027, 4, 1, tzinfo=UTC)


def test_sunset_da_media_mill_v1_e_o_primeiro_dia_do_mes_em_utc() -> None:
    sunset_at = CATALOG.get_version("media-mill", 1).sunset_at

    assert sunset_at == datetime(2027, 4, 1, tzinfo=UTC)
    assert (sunset_at.day, sunset_at.hour, sunset_at.minute, sunset_at.utcoffset()) == (
        1,
        0,
        0,
        timedelta(0),
    )


def test_image_forge_publica_os_limites_de_1_7() -> None:
    version = CATALOG.get_version("image-forge", 1)

    assert version.limits == {
        "max_inputs": 100,
        "max_input_bytes": 50 * 1024 * 1024,
        "max_pixels": 24_000_000,
        "max_axis_px": 8192,
        "thumbnail_box_px": 320,
    }


def test_downloads_detox_publica_o_teto_do_lote_abaixo_do_teto_de_saidas() -> None:
    version = CATALOG.get_version("downloads-detox", 3)

    assert version.status is VersionStatus.CURRENT
    assert version.limits == {
        "max_inputs": 100,
        "max_input_bytes": 50 * 1024 * 1024,
        "max_total_input_bytes": 480 * 1024 * 1024,
    }


def test_image_forge_resolve_os_defaults_e_vira_os_params_da_biblioteca() -> None:
    resolved = CATALOG.resolve("image-forge", 1, {})

    assert resolved == {
        "jpeg_background": "#FFFFFF",
        "jpeg_quality": 85,
        "make_thumbnails": False,
        "max_height": 1600,
        "max_width": 1600,
        "output_format": "preserve",
    }
    assert image_forge.params_from_mapping(resolved) == image_forge.Params()


def test_downloads_detox_resolve_os_defaults_e_vira_os_params_da_biblioteca() -> None:
    resolved = CATALOG.resolve("downloads-detox", 1, {})

    assert resolved == {
        "deduplicate": True,
        "group_by": "kind",
        "name_mode": "preserve",
        "name_prefix": "file",
    }
    assert downloads_detox.params_from_mapping(resolved) == downloads_detox.Params()


@pytest.mark.parametrize("recipe_id", ["image-forge", "downloads-detox"])
def test_receita_nova_recusa_campo_desconhecido_no_campo(recipe_id: str) -> None:
    with pytest.raises(InvalidParametersError) as error:
        CATALOG.resolve(recipe_id, 1, {"inventado": 1})

    assert [field.location for field in error.value.errors] == [("inventado",)]


# Data de desligamento (1.6: `deprecated` aceita por pelo menos 90 dias, com `Sunset`).

SUNSET = datetime(2027, 1, 15, tzinfo=UTC)


def test_versao_deprecated_carrega_a_data_de_desligamento() -> None:
    current = CATALOG.get_version("csv-janitor", 2)

    deprecated = replace(current, status=VersionStatus.DEPRECATED, sunset_at=SUNSET)

    assert deprecated.sunset_at == SUNSET


def test_versao_deprecated_sem_data_de_desligamento_e_recusada() -> None:
    current = CATALOG.get_version("csv-janitor", 3)

    with pytest.raises(ValueError, match="sunset_at"):
        replace(current, status=VersionStatus.DEPRECATED)


def test_versao_atual_nao_tem_data_de_desligamento() -> None:
    current = CATALOG.get_version("csv-janitor", 3)

    with pytest.raises(ValueError, match="sunset_at"):
        replace(current, sunset_at=SUNSET)


def test_versao_retirada_pode_guardar_a_data_em_que_saiu() -> None:
    current = CATALOG.get_version("csv-janitor", 3)

    retired = replace(current, status=VersionStatus.RETIRED, sunset_at=SUNSET)

    assert retired.sunset_at == SUNSET


def test_data_de_desligamento_sem_fuso_e_recusada() -> None:
    current = CATALOG.get_version("csv-janitor", 2)

    with pytest.raises(ValueError, match="fuso"):
        replace(current, status=VersionStatus.DEPRECATED, sunset_at=datetime(2027, 1, 15))


def test_detox_aceita_com_preserve_o_name_prefix_default_enviado() -> None:
    # A13 com o default: os parâmetros resolvidos voltam a resolver igual (repetir configuração).
    resolved = CATALOG.resolve("downloads-detox", 1, {})

    assert CATALOG.resolve("downloads-detox", 1, resolved) == resolved


def test_detox_recusa_com_preserve_outro_name_prefix() -> None:
    with pytest.raises(InvalidParametersError):
        CATALOG.resolve("downloads-detox", 1, {"name_mode": "preserve", "name_prefix": "doc"})


# Ajustes prontos do sistema (D2/D3 do plano de paridade): dado do catálogo, só leitura.


@pytest.mark.parametrize(
    ("key", "name"),
    [
        ("web-1600", "Web 1600"),
        ("email-1024", "E-mail 1024"),
        ("redes-1080", "Redes 1080"),
    ],
    ids=["web", "email", "redes"],
)
def test_ajuste_pronto_da_v2_preserva_o_nome_do_produto(key: str, name: str) -> None:
    v2 = CATALOG.get_version("image-forge", 2)
    [preset] = [preset for preset in v2.system_presets if preset.key == key]

    assert preset.name == name


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        (
            "web-1600",
            {"fit": "contain", "max_width": 1600, "max_height": 1600},
        ),
        (
            "email-1024",
            {"fit": "contain", "max_width": 1024, "max_height": 1024},
        ),
        (
            "redes-1080",
            {"fit": "cover", "max_width": 1080, "max_height": 1080},
        ),
    ],
    ids=["web", "email", "redes"],
)
def test_ajuste_pronto_da_v2_fixa_ajuste_e_caixa(key: str, expected: dict[str, object]) -> None:
    v2 = CATALOG.get_version("image-forge", 2)
    [preset] = [preset for preset in v2.system_presets if preset.key == key]

    resolved = v2.resolve(preset.parameters)

    assert {field: resolved[field] for field in expected} == expected


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("web-1600", {"output_format": "webp", "webp_quality": 80}),
        ("email-1024", {"output_format": "jpeg", "jpeg_quality": 80}),
        ("redes-1080", {"output_format": "jpeg", "jpeg_quality": 85}),
    ],
    ids=["web", "email", "redes"],
)
def test_ajuste_pronto_da_v2_fixa_formato_e_qualidade(
    key: str, expected: dict[str, object]
) -> None:
    v2 = CATALOG.get_version("image-forge", 2)
    [preset] = [preset for preset in v2.system_presets if preset.key == key]

    resolved = v2.resolve(preset.parameters)

    assert {field: resolved[field] for field in expected} == expected


def test_ajustes_prontos_da_v2_saem_na_ordem_do_produto() -> None:
    v2 = CATALOG.get_version("image-forge", 2)

    assert [preset.key for preset in v2.system_presets] == ["web-1600", "email-1024", "redes-1080"]


def test_versoes_sem_ajustes_prontos_ficam_com_a_tupla_vazia() -> None:
    assert CATALOG.get_version("image-forge", 1).system_presets == ()


@pytest.mark.parametrize(
    ("presets", "message"),
    [
        (
            (SystemPreset("a", "A", {}), SystemPreset("a", "B", {})),
            "chave de ajuste pronto repetida",
        ),
        (
            (SystemPreset("a", "A", {}), SystemPreset("b", "A", {})),
            "nome de ajuste pronto repetido",
        ),
    ],
    ids=["chave", "nome"],
)
def test_ajuste_pronto_repetido_e_recusado_no_import(
    presets: tuple[SystemPreset, ...], message: str
) -> None:
    v2 = CATALOG.get_version("image-forge", 2)

    with pytest.raises(ValueError, match=message):
        replace(v2, system_presets=presets)


def test_ajuste_pronto_com_parametros_invalidos_e_recusado_pelo_modelo_da_versao() -> None:
    v2 = CATALOG.get_version("image-forge", 2)

    with pytest.raises(InvalidParametersError) as raised:
        replace(v2, system_presets=(SystemPreset("a", "A", {"max_width": 0}),))

    assert [error.location for error in raised.value.errors] == [("max_width",)]


@pytest.mark.parametrize("key", ["", "Web-1600", "web 1600", "-web", "web-", "web--1600", "wéb"])
def test_chave_de_ajuste_pronto_fora_do_formato_de_slug_e_recusada(key: str) -> None:
    with pytest.raises(ValueError, match="chave de ajuste pronto fora do formato"):
        SystemPreset(key, "A", {})


# --- csv-janitor v2 (plano de paridade, Tarefa 5) --------------------------------------------


def test_csv_janitor_v2_resolve_os_defaults_novos() -> None:
    resolved = CATALOG.resolve("csv-janitor", 2, {})

    assert resolved == {
        **DEFAULTS,
        "collapse_whitespace_columns": [],
        "input_encoding": "utf-8",
        "output_bom": False,
    }


def test_csv_janitor_v1_recusa_opcao_da_v2_no_campo() -> None:
    with pytest.raises(InvalidParametersError) as error:
        CATALOG.resolve("csv-janitor", 1, {"output_bom": True})

    assert [field.location for field in error.value.errors] == [("output_bom",)]


@pytest.mark.parametrize(
    ("merged_on", "sunset"),
    [
        # Merge + 90 dias cai em 28/02/2027: Sunset no 1º de março.
        (date(2026, 11, 30), datetime(2027, 3, 1, tzinfo=UTC)),
        # Um dia depois, merge + 90 dias já é 01/03: o Sunset passa a 1º de abril.
        (date(2026, 12, 1), datetime(2027, 4, 1, tzinfo=UTC)),
        # Merge + 90 dias cai em 14/12: o Sunset é 1º de janeiro do ano seguinte.
        (date(2026, 9, 15), datetime(2027, 1, 1, tzinfo=UTC)),
        # Virada do ano.
        (date(2026, 10, 15), datetime(2027, 2, 1, tzinfo=UTC)),
    ],
)
def test_sunset_e_o_primeiro_dia_do_mes_seguinte_a_merge_mais_90_dias(
    merged_on: date, sunset: datetime
) -> None:
    actual = sunset_after_merge(merged_on)

    assert actual == sunset
    assert (actual.date() - merged_on).days >= 90


def test_sunset_da_csv_janitor_v1_segue_a_regra_a_partir_do_prazo_de_merge() -> None:
    # A data não lê o relógio: um merge depois do prazo exige mover CSV_JANITOR_V2_MERGE_DEADLINE.
    v1 = CATALOG.get_version("csv-janitor", 1)

    assert v1.sunset_at == sunset_after_merge(CSV_JANITOR_V2_MERGE_DEADLINE)


def test_csv_janitor_v1_fica_deprecated_com_sunset_e_v2_e_a_atual() -> None:
    v1 = CATALOG.get_version("csv-janitor", 1)
    v2 = CATALOG.get_version("csv-janitor", 2)
    v3 = CATALOG.get_version("csv-janitor", 3)

    assert v1.status is VersionStatus.DEPRECATED
    assert v1.sunset_at == datetime(2027, 4, 1, tzinfo=UTC)
    assert v2.status is VersionStatus.DEPRECATED
    assert v2.sunset_at == datetime(2027, 6, 1, tzinfo=UTC)
    assert v3.status is VersionStatus.CURRENT
    assert v3.limits == v1.limits


def test_csv_janitor_v2_vira_os_params_da_biblioteca() -> None:
    raw = {
        "input_encoding": "windows-1252",
        "output_bom": True,
        "collapse_whitespace_columns": ["a"],
    }

    assert params_v2_from_mapping(CATALOG.resolve("csv-janitor", 2, raw)) == Params(
        input_encoding=InputEncoding.WINDOWS_1252,
        output_bom=True,
        collapse_whitespace_columns=("a",),
    )


@pytest.mark.parametrize(
    ("raw", "location"),
    [
        ({"input_encoding": "ascii"}, "input_encoding"),
        ({"output_bom": "sim"}, "output_bom"),
        ({"collapse_whitespace_columns": ["a", "a"]}, "collapse_whitespace_columns"),
        ({"collapse_whitespace_columns": [""]}, "collapse_whitespace_columns.0"),
    ],
)
def test_csv_janitor_v2_recusa_opcao_nova_invalida_no_campo(raw: Any, location: str) -> None:
    with pytest.raises(InvalidParametersError) as error:
        CATALOG.resolve("csv-janitor", 2, raw)

    assert [".".join(field.location) for field in error.value.errors] == [location]


def test_image_forge_v1_fica_deprecated_por_90_dias_ou_mais() -> None:
    v1 = CATALOG.get_version("image-forge", 1)

    assert v1.status is VersionStatus.DEPRECATED
    assert date(2026, 12, 31) == IMAGE_FORGE_V2_MERGE_DEADLINE
    assert v1.sunset_at == sunset_after_merge(IMAGE_FORGE_V2_MERGE_DEADLINE)
    assert v1.sunset_at == datetime(2027, 4, 1, tzinfo=UTC)


def test_sunset_da_image_forge_v1_e_o_primeiro_dia_do_mes_em_utc() -> None:
    sunset_at = CATALOG.get_version("image-forge", 1).sunset_at

    assert sunset_at == datetime(2027, 4, 1, tzinfo=UTC)
    assert (sunset_at.day, sunset_at.hour, sunset_at.minute, sunset_at.utcoffset()) == (
        1,
        0,
        0,
        timedelta(0),
    )


def test_sunset_da_detox_v1_segue_a_regra_a_partir_do_prazo_de_merge() -> None:
    # Prazo de merge da onda (31/12): Sunset em 2027-04-01, sem ler o relógio.
    v1 = CATALOG.get_version("downloads-detox", 1)

    assert date(2026, 12, 31) == DOWNLOADS_DETOX_V2_MERGE_DEADLINE
    assert v1.sunset_at == sunset_after_merge(DOWNLOADS_DETOX_V2_MERGE_DEADLINE)
    assert v1.sunset_at == datetime(2027, 4, 1, tzinfo=UTC)


def test_detox_v1_fica_deprecated_e_v2_e_a_atual_com_os_mesmos_limites() -> None:
    v1 = CATALOG.get_version("downloads-detox", 1)
    v2 = CATALOG.get_version("downloads-detox", 2)
    v3 = CATALOG.get_version("downloads-detox", 3)

    assert v1.status is VersionStatus.DEPRECATED
    assert v2.status is VersionStatus.DEPRECATED
    assert v2.sunset_at == datetime(2027, 6, 1, tzinfo=UTC)
    assert v3.status is VersionStatus.CURRENT
    assert v3.sunset_at is None
    assert v2.limits == v1.limits
    assert v3.limits == v1.limits


def test_detox_v2_resolve_os_mesmos_defaults_da_v1() -> None:
    assert CATALOG.resolve("downloads-detox", 2, {}) == CATALOG.resolve("downloads-detox", 1, {})


def test_sunset_de_merge_que_cai_em_dezembro_vira_o_ano() -> None:
    # 15/09 + 90 dias = 14/12: o mês seguinte é janeiro do ano seguinte.
    assert sunset_after_merge(date(2026, 9, 15)) == datetime(2027, 1, 1, tzinfo=UTC)
