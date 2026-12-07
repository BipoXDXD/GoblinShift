"""`GET /api/v1/catalog`: receitas, versões aceitas, limites, defaults e schema (1.6)."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from goblinshift.catalog import CATALOG, Catalog, VersionStatus
from goblinshift.entrypoints.api import catalog as catalog_route
from goblinshift.entrypoints.api.catalog import (
    catalog_response,
    deprecation_headers,
    version_detail_response,
)
from goblinshift.identity import Scope
from tests.api.support import assert_problem
from tests.identity.support import new_key, new_user

CATALOG_PATH = "/api/v1/catalog"
VERSION_KEYS = {"version", "status", "limits", "defaults", "parameters_schema", "system_presets"}
DETAIL_KEYS = {"recipe_id", *VERSION_KEYS, "sunset_at"}
SUNSET = datetime(2027, 1, 15, 12, 30, tzinfo=UTC)
# O csv-janitor v1 como atual: base dos catálogos falsos destes testes, que montam cada estado.
CSV_JANITOR_V1_CURRENT = replace(
    CATALOG.get_version("csv-janitor", 1), status=VersionStatus.CURRENT, sunset_at=None
)


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def version_of(body: dict[str, object], recipe_id: str, number: int = 1) -> dict[str, object]:
    recipes = body["recipes"]
    assert isinstance(recipes, list)
    [recipe] = [recipe for recipe in recipes if recipe["recipe_id"] == recipe_id]
    [version] = [version for version in recipe["versions"] if version["version"] == number]
    assert isinstance(version, dict)
    return version


# Sem banco: a montagem da resposta é uma função pura do catálogo.


def test_lista_as_receitas_na_ordem_do_catalogo() -> None:
    body = catalog_response(CATALOG).model_dump(mode="json")

    assert [recipe["recipe_id"] for recipe in body["recipes"]] == [
        "csv-janitor",
        "image-forge",
        "downloads-detox",
        "pdf-press",
        "media-mill",
    ]


def test_cada_nivel_traz_exatamente_as_chaves_do_contrato() -> None:
    body = catalog_response(CATALOG).model_dump(mode="json")

    assert body.keys() == {"recipes"}
    for recipe in body["recipes"]:
        assert recipe.keys() == {"recipe_id", "versions"}
        for version in recipe["versions"]:
            assert version.keys() == VERSION_KEYS


def test_versao_traz_estado_limites_e_defaults_resolvidos() -> None:
    body = catalog_response(CATALOG).model_dump(mode="json")

    assert version_of(body, "image-forge") == {
        "version": 1,
        "status": "deprecated",
        "limits": {
            "max_inputs": 100,
            "max_input_bytes": 50 * 1024 * 1024,
            "max_pixels": 24_000_000,
            "max_axis_px": 8192,
            "thumbnail_box_px": 320,
        },
        "defaults": {
            "jpeg_background": "#FFFFFF",
            "jpeg_quality": 85,
            "make_thumbnails": False,
            "max_height": 1600,
            "max_width": 1600,
            "output_format": "preserve",
        },
        "parameters_schema": version_of(body, "image-forge")["parameters_schema"],
        "system_presets": [],
    }


def test_ajustes_prontos_saem_com_chave_nome_e_parametros_resolvidos() -> None:
    body = catalog_response(CATALOG).model_dump(mode="json")
    v2 = CATALOG.get_version("image-forge", 2)

    presets = version_of(body, "image-forge", 2)["system_presets"]

    assert presets == [
        {"key": preset.key, "name": preset.name, "parameters": v2.resolve(preset.parameters)}
        for preset in v2.system_presets
    ]
    assert [preset["key"] for preset in presets] == ["web-1600", "email-1024", "redes-1080"]


def test_limites_do_detox_incluem_o_teto_de_bytes_do_lote() -> None:
    body = catalog_response(CATALOG).model_dump(mode="json")

    assert version_of(body, "downloads-detox")["limits"] == {
        "max_inputs": 100,
        "max_input_bytes": 50 * 1024 * 1024,
        "max_total_input_bytes": 480 * 1024 * 1024,
    }


def test_schema_dos_parametros_e_o_mesmo_da_variante_de_post_runs() -> None:
    body = catalog_response(CATALOG).model_dump(mode="json")
    schema = version_of(body, "csv-janitor", 2)["parameters_schema"]

    assert schema == CATALOG.get_version("csv-janitor", 2).parameters_schema()
    assert isinstance(schema, dict)
    assert "$defs" not in schema


def test_versao_retirada_fica_fora_e_a_deprecated_aparece_com_o_estado() -> None:
    v1 = CSV_JANITOR_V1_CURRENT
    catalog = Catalog(
        [
            replace(v1, status=VersionStatus.RETIRED),
            replace(v1, version=2, status=VersionStatus.DEPRECATED, sunset_at=SUNSET),
            replace(v1, version=3),
        ]
    )

    body = catalog_response(catalog).model_dump(mode="json")

    [recipe] = body["recipes"]
    assert [(v["version"], v["status"]) for v in recipe["versions"]] == [
        (2, "deprecated"),
        (3, "current"),
    ]


def test_csv_janitor_lista_v1_v2_deprecated_e_v3_atual() -> None:
    body = catalog_response(CATALOG).model_dump(mode="json")

    [recipe] = [recipe for recipe in body["recipes"] if recipe["recipe_id"] == "csv-janitor"]
    assert [(v["version"], v["status"]) for v in recipe["versions"]] == [
        (1, "deprecated"),
        (2, "deprecated"),
        (3, "current"),
    ]


def test_media_mill_lista_v1_v2_deprecated_e_v3_atual_com_limites_e_presets() -> None:
    body = catalog_response(CATALOG).model_dump(mode="json")

    [recipe] = [recipe for recipe in body["recipes"] if recipe["recipe_id"] == "media-mill"]
    assert [(v["version"], v["status"]) for v in recipe["versions"]] == [
        (1, "deprecated"),
        (2, "deprecated"),
        (3, "current"),
    ]
    v3 = version_of(body, "media-mill", 3)
    limits = v3["limits"]
    presets = v3["system_presets"]
    assert isinstance(limits, dict)
    assert isinstance(presets, list)
    assert limits["max_video_transcode_s"] == 60
    assert [preset["key"] for preset in presets] == [
        "podcast-mp3-mono",
        "storyboard-3x3-webp",
        "clip-webm-720p",
        "audio-lossless-flac",
    ]


def test_receita_so_com_versoes_retiradas_nao_aparece() -> None:
    v1 = CSV_JANITOR_V1_CURRENT
    catalog = Catalog([replace(v1, status=VersionStatus.RETIRED)])

    assert catalog_response(catalog).model_dump(mode="json") == {"recipes": []}


# Pela API, com banco real.


@pytest.mark.integration
def test_qualquer_chave_valida_le_o_catalogo(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    issued = new_key(factory, new_user(factory), scopes=frozenset({Scope.FILES_READ}))

    response = client.get(CATALOG_PATH, headers=bearer(issued.token))

    assert response.status_code == 200
    assert response.json() == catalog_response(CATALOG).model_dump(mode="json")


@pytest.mark.integration
def test_get_catalog_autenticado_publica_ajustes_prontos_da_image_forge_v2_resolvidos(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    issued = new_key(factory, new_user(factory), scopes=frozenset({Scope.FILES_READ}))

    response = client.get(CATALOG_PATH, headers=bearer(issued.token))

    assert response.status_code == 200
    assert version_of(response.json(), "image-forge", 2)["system_presets"] == [
        {
            "key": "web-1600",
            "name": "Web 1600",
            "parameters": {
                "fit": "contain",
                "jpeg_background": "#FFFFFF",
                "jpeg_quality": 85,
                "make_thumbnails": False,
                "max_height": 1600,
                "max_width": 1600,
                "output_format": "webp",
                "scale_percent": 100,
                "webp_lossless": False,
                "webp_quality": 80,
            },
        },
        {
            "key": "email-1024",
            "name": "E-mail 1024",
            "parameters": {
                "fit": "contain",
                "jpeg_background": "#FFFFFF",
                "jpeg_quality": 80,
                "make_thumbnails": False,
                "max_height": 1024,
                "max_width": 1024,
                "output_format": "jpeg",
                "scale_percent": 100,
                "webp_lossless": False,
                "webp_quality": 80,
            },
        },
        {
            "key": "redes-1080",
            "name": "Redes 1080",
            "parameters": {
                "fit": "cover",
                "jpeg_background": "#FFFFFF",
                "jpeg_quality": 85,
                "make_thumbnails": False,
                "max_height": 1080,
                "max_width": 1080,
                "output_format": "jpeg",
                "scale_percent": 100,
                "webp_lossless": False,
                "webp_quality": 80,
            },
        },
    ]


@pytest.mark.integration
def test_sem_credencial_responde_401_sem_o_catalogo(client: TestClient) -> None:
    response = client.get(CATALOG_PATH)

    assert_problem(response, 401, "AUTHENTICATION_REQUIRED")
    assert "image-forge" not in response.text


@pytest.mark.integration
def test_resposta_traz_etag_forte_e_exige_revalidacao(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    issued = new_key(factory, new_user(factory))

    response = client.get(CATALOG_PATH, headers=bearer(issued.token))

    etag = response.headers["etag"]
    assert etag.startswith('"')
    assert etag.endswith('"')
    assert len(etag) > 2
    assert response.headers["cache-control"] == "private, no-cache"


@pytest.mark.integration
def test_etag_e_estavel_entre_requisicoes_e_contas(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    first = new_key(factory, new_user(factory))
    second = new_key(factory, new_user(factory))

    etags = {
        client.get(CATALOG_PATH, headers=bearer(key.token)).headers["etag"]
        for key in (first, first, second)
    }

    assert len(etags) == 1


@pytest.mark.integration
@pytest.mark.parametrize(
    "if_none_match",
    [
        pytest.param("{etag}", id="igual"),
        pytest.param("W/{etag}", id="fraca"),
        pytest.param('"outra", {etag}', id="numa-lista"),
        pytest.param("*", id="asterisco"),
    ],
)
def test_if_none_match_que_casa_responde_304_sem_corpo(
    client: TestClient, factory: sessionmaker[Session], if_none_match: str
) -> None:
    issued = new_key(factory, new_user(factory))
    etag = client.get(CATALOG_PATH, headers=bearer(issued.token)).headers["etag"]

    response = client.get(
        CATALOG_PATH,
        headers={**bearer(issued.token), "If-None-Match": if_none_match.format(etag=etag)},
    )

    assert response.status_code == 304
    assert response.content == b""
    assert response.headers["etag"] == etag
    assert response.headers["cache-control"] == "private, no-cache"


@pytest.mark.integration
@pytest.mark.parametrize("if_none_match", ['"desatualizado"', "", "lixo sem aspas"])
def test_if_none_match_que_nao_casa_devolve_o_catalogo(
    client: TestClient, factory: sessionmaker[Session], if_none_match: str
) -> None:
    issued = new_key(factory, new_user(factory))

    response = client.get(
        CATALOG_PATH, headers={**bearer(issued.token), "If-None-Match": if_none_match}
    )

    assert response.status_code == 200
    assert response.json()["recipes"]


@pytest.mark.integration
def test_if_none_match_sem_credencial_continua_401(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    issued = new_key(factory, new_user(factory))
    etag = client.get(CATALOG_PATH, headers=bearer(issued.token)).headers["etag"]

    response = client.get(CATALOG_PATH, headers={"If-None-Match": etag})

    assert_problem(response, 401, "AUTHENTICATION_REQUIRED")


# Detalhe de uma versão: GET /catalog/{recipe_id}/versions/{version} (1.6).


def version_path(recipe_id: str, version: int | str) -> str:
    return f"{CATALOG_PATH}/{recipe_id}/versions/{version}"


def with_deprecated_csv_janitor(monkeypatch: pytest.MonkeyPatch) -> None:
    """Catálogo da rota com o csv-janitor v1 deprecated e uma v2 atual."""
    v1 = CSV_JANITOR_V1_CURRENT
    catalog = Catalog(
        [
            replace(v1, status=VersionStatus.DEPRECATED, sunset_at=SUNSET),
            replace(v1, version=2),
        ]
    )
    monkeypatch.setattr(catalog_route, "CATALOG", catalog)


def test_detalhe_traz_exatamente_as_chaves_do_contrato() -> None:
    body = version_detail_response(CATALOG.get_version("image-forge", 3)).model_dump(mode="json")

    assert body.keys() == DETAIL_KEYS
    assert body["recipe_id"] == "image-forge"
    assert body["version"] == 3
    assert body["status"] == "current"
    assert body["sunset_at"] is None


def test_detalhe_tem_os_mesmos_dados_da_versao_na_listagem() -> None:
    listed = version_of(catalog_response(CATALOG).model_dump(mode="json"), "downloads-detox")

    detail = version_detail_response(CATALOG.get_version("downloads-detox", 1))

    assert {
        key: value for key, value in detail.model_dump(mode="json").items() if key in VERSION_KEYS
    } == listed


def test_detalhe_de_versao_deprecated_traz_a_data_de_desligamento() -> None:
    v1 = CSV_JANITOR_V1_CURRENT
    deprecated = replace(v1, status=VersionStatus.DEPRECATED, sunset_at=SUNSET)

    body = version_detail_response(deprecated).model_dump(mode="json")

    assert body["status"] == "deprecated"
    assert body["sunset_at"] == "2027-01-15T12:30:00Z"


def test_sunset_em_http_date_so_para_versao_deprecated() -> None:
    v1 = CSV_JANITOR_V1_CURRENT

    assert deprecation_headers(v1) == {}
    assert deprecation_headers(replace(v1, status=VersionStatus.DEPRECATED, sunset_at=SUNSET)) == {
        "Sunset": "Fri, 15 Jan 2027 12:30:00 GMT"
    }


def test_sunset_converte_a_data_para_gmt() -> None:
    v1 = CSV_JANITOR_V1_CURRENT
    brasilia = datetime(2027, 1, 15, 9, 30, tzinfo=timezone(timedelta(hours=-3)))

    headers = deprecation_headers(replace(v1, status=VersionStatus.DEPRECATED, sunset_at=brasilia))

    assert headers == {"Sunset": "Fri, 15 Jan 2027 12:30:00 GMT"}


@pytest.mark.integration
def test_get_detalhe_responde_200_com_o_corpo_da_versao(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    issued = new_key(factory, new_user(factory), scopes=frozenset({Scope.FILES_READ}))

    response = client.get(version_path("csv-janitor", 3), headers=bearer(issued.token))

    assert response.status_code == 200, response.text
    assert response.json() == version_detail_response(
        CATALOG.get_version("csv-janitor", 3)
    ).model_dump(mode="json")
    assert "sunset" not in response.headers
    assert response.headers["cache-control"] == "private, no-cache"


@pytest.mark.integration
def test_get_detalhe_de_versao_deprecated_traz_o_header_sunset(
    client: TestClient, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    with_deprecated_csv_janitor(monkeypatch)
    issued = new_key(factory, new_user(factory))

    deprecated = client.get(version_path("csv-janitor", 1), headers=bearer(issued.token))
    current = client.get(version_path("csv-janitor", 2), headers=bearer(issued.token))

    assert deprecated.status_code == 200
    assert deprecated.headers["sunset"] == "Fri, 15 Jan 2027 12:30:00 GMT"
    assert deprecated.json()["status"] == "deprecated"
    assert current.status_code == 200
    assert "sunset" not in current.headers


@pytest.mark.integration
def test_get_detalhe_de_versao_retirada_continua_legivel(
    client: TestClient, factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    v1 = CSV_JANITOR_V1_CURRENT
    retired = replace(v1, status=VersionStatus.RETIRED, sunset_at=SUNSET)
    monkeypatch.setattr(catalog_route, "CATALOG", Catalog([retired]))
    issued = new_key(factory, new_user(factory))

    response = client.get(version_path("csv-janitor", 1), headers=bearer(issued.token))

    assert response.status_code == 200
    assert response.json()["status"] == "retired"
    assert "sunset" not in response.headers


@pytest.mark.integration
@pytest.mark.parametrize(
    ("recipe_id", "version"),
    [("csv-janitor", 99), ("pdf-inexistente", 1)],
    ids=["versao-inexistente", "receita-inexistente"],
)
def test_get_detalhe_inexistente_responde_404(
    client: TestClient, factory: sessionmaker[Session], recipe_id: str, version: int
) -> None:
    issued = new_key(factory, new_user(factory))

    response = client.get(version_path(recipe_id, version), headers=bearer(issued.token))

    assert_problem(response, 404, "NOT_FOUND")


@pytest.mark.integration
@pytest.mark.parametrize(
    ("recipe_id", "version"),
    [
        ("csv-janitor", "0"),
        ("csv-janitor", "-1"),
        ("csv-janitor", "um"),
        ("csv-janitor", "1000"),
        ("CSV_Janitor", "1"),
        ("a" * 65, "1"),
    ],
    ids=["zero", "negativa", "texto", "acima-do-teto", "id-fora-do-formato", "id-longo"],
)
def test_get_detalhe_com_caminho_invalido_responde_422(
    client: TestClient, factory: sessionmaker[Session], recipe_id: str, version: str
) -> None:
    issued = new_key(factory, new_user(factory))

    response = client.get(version_path(recipe_id, version), headers=bearer(issued.token))

    assert_problem(response, 422, "VALIDATION_FAILED")


@pytest.mark.integration
def test_get_detalhe_revalida_com_etag(client: TestClient, factory: sessionmaker[Session]) -> None:
    issued = new_key(factory, new_user(factory))
    first = client.get(version_path("image-forge", 1), headers=bearer(issued.token))

    revalidated = client.get(
        version_path("image-forge", 1),
        headers={**bearer(issued.token), "If-None-Match": first.headers["etag"]},
    )
    other = client.get(version_path("csv-janitor", 1), headers=bearer(issued.token))

    assert revalidated.status_code == 304
    assert revalidated.content == b""
    assert other.headers["etag"] != first.headers["etag"]


@pytest.mark.integration
def test_post_runs_com_o_csv_janitor_v1_do_catalogo_real_traz_o_sunset(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    issued = new_key(factory, new_user(factory))
    payload = {"recipe_id": "csv-janitor", "recipe_version": 1, "parameters": {}}

    deprecated = client.post(
        "/api/v1/runs?validate_only=true", json=payload, headers=bearer(issued.token)
    )
    current = client.post(
        "/api/v1/runs?validate_only=true",
        json={**payload, "recipe_version": 3},
        headers=bearer(issued.token),
    )

    assert deprecated.status_code == 200, deprecated.text
    assert deprecated.headers["sunset"] == "Thu, 01 Apr 2027 00:00:00 GMT"
    assert current.status_code == 200, current.text
    assert "sunset" not in current.headers


@pytest.mark.integration
def test_post_runs_com_media_mill_v2_e_v3_do_catalogo_real(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    issued = new_key(factory, new_user(factory))
    payload = {"recipe_id": "media-mill", "recipe_version": 2, "parameters": {}}

    deprecated = client.post(
        "/api/v1/runs?validate_only=true", json=payload, headers=bearer(issued.token)
    )
    current = client.post(
        "/api/v1/runs?validate_only=true",
        json={**payload, "recipe_version": 3, "parameters": {"transcode_video": True}},
        headers=bearer(issued.token),
    )

    assert deprecated.status_code == 200, deprecated.text
    assert deprecated.headers["sunset"] == "Tue, 01 Jun 2027 00:00:00 GMT"
    assert current.status_code == 200, current.text
    assert "sunset" not in current.headers
