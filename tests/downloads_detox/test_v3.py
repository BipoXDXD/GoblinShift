"""Testes estritos (TDD) para o downloads-detox v3: params, naming, classify, recipe e catálogo."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from goblinshift.catalog.downloads_detox_v3 import DownloadsDetoxV3Parameters
from goblinshift.processing.downloads_detox import (
    MAX_NAME_TEMPLATE_CHARS,
    V2_FORMATS,
    VERSION_3,
    DownloadsDetox,
    GroupBy,
    InvalidParametersError,
    NameCase,
    NameMode,
    Params,
    params_from_mapping,
    params_v3_from_mapping,
)
from goblinshift.processing.downloads_detox.classify import Format, extension_matches_format
from goblinshift.processing.downloads_detox.naming import destination
from goblinshift.processing.recipe import ItemOk, ItemRejected, ItemWarningCode
from tests.downloads_detox import samples
from tests.downloads_detox.conftest import Workspace


def test_defaults_v3_preservam_comportamento_anterior() -> None:
    params = params_v3_from_mapping({})

    assert params == Params()
    assert params.name_case is NameCase.PRESERVE
    assert params.name_template is None


@pytest.mark.parametrize(
    "raw",
    [
        {"name_case": "slug"},
        {"name_template": "{index}-{name}"},
    ],
)
def test_parser_v1_v2_recusa_opcoes_v3(raw: dict[str, object]) -> None:
    with pytest.raises(InvalidParametersError, match="opções desconhecidas"):
        params_from_mapping(raw)


def test_params_v3_from_mapping_converte_opcoes() -> None:
    raw: dict[str, object] = {
        "deduplicate": False,
        "group_by": "none",
        "name_mode": "preserve",
        "name_case": "slug",
        "name_template": "{kind}-{index}-{name}",
    }

    assert params_v3_from_mapping(raw) == Params(
        deduplicate=False,
        group_by=GroupBy.NONE,
        name_mode=NameMode.PRESERVE,
        name_case=NameCase.SLUG,
        name_template="{kind}-{index}-{name}",
    )


@pytest.mark.parametrize(
    "template",
    [
        "",
        "x" * (MAX_NAME_TEMPLATE_CHARS + 1),
        "a/b",
        "a\\b",
        "a..b",
        "..",
        ".oculto",
        ".{name}",
        "a\nb",
        "a\x00b",
        "a\u202eb",
        "{unknown}",
        "{name}-{ext}",
        "{}",
        "{name",
        "name}",
        "{{name}}",
    ],
)
def test_name_template_invalido_e_recusado(template: str) -> None:
    with pytest.raises(InvalidParametersError):
        Params(name_template=template)


def test_name_template_com_indexed_e_recusado() -> None:
    with pytest.raises(InvalidParametersError, match="name_template"):
        Params(name_mode=NameMode.INDEXED, name_template="{index}-{name}")


def test_name_template_valido_com_placeholders_permitidos_e_aceito() -> None:
    params = Params(name_template="lote-{kind}-{index}-{name}")
    assert params.name_template == "lote-{kind}-{index}-{name}"


@pytest.mark.parametrize(
    ("name", "fmt", "expected"),
    [
        ("foto.jpg", Format.JPEG, True),
        ("foto.jpeg", Format.JPEG, True),
        ("FOTO.JPEG", Format.JPEG, True),
        ("foto.png", Format.JPEG, False),
        ("foto.png", Format.PNG, True),
        ("dados.csv", Format.CSV, True),
        ("notas.txt", Format.TXT, True),
        ("notas.md", Format.TXT, False),
        ("arq.zip", Format.ZIP, True),
        ("doc.pdf", Format.PDF, True),
        ("img.webp", Format.WEBP, True),
        ("anim.gif", Format.GIF, True),
        ("sem_extensao", Format.TXT, True),
    ],
)
def test_extension_matches_format_confere_extensoes_suportadas(
    name: str, fmt: Format, expected: bool
) -> None:
    assert extension_matches_format(name, fmt) is expected


def test_naming_slug_normaliza_stem_para_ascii_minusculas() -> None:
    params = Params(name_case=NameCase.SLUG)

    assert destination("Relatório Final (2026)!.PNG", 0, Format.PNG, params).logical_name == (
        "relatorio-final-2026.png"
    )
    assert destination("São Paulo   Café.JPEG", 0, Format.JPEG, params).logical_name == (
        "sao-paulo-cafe.jpeg"
    )
    assert destination("日本語.txt", 0, Format.TXT, params).logical_name == "file.txt"


def test_naming_template_substitui_placeholders_e_sanitiza() -> None:
    params_preserve = Params(name_template="{kind}-{index}-{name}")
    assert (
        destination("Relatório Final.PNG", 4, Format.PNG, params_preserve).logical_name
        == "image-005-Relatório Final.PNG"
    )

    params_slug = Params(name_case=NameCase.SLUG, name_template="Lote {index} {name} {kind}")
    assert (
        destination("Relatório Final.PNG", 4, Format.PNG, params_slug).logical_name
        == "lote-005-relatorio-final-image.png"
    )

    # Tentativa de path traversal no nome original nunca vira separador ou ".." no destino.
    assert (
        destination("../../etc/passwd.txt", 0, Format.TXT, params_preserve).logical_name
        == "text-001-_.._etc_passwd.txt"
    )


def test_receita_v3_emite_aviso_de_arquivo_vazio_sem_mudar_v1_v2(tmp_path: Path) -> None:
    assert VERSION_3 == 3
    v2_dir = tmp_path / "v2"
    v2_dir.mkdir()
    w2 = Workspace(v2_dir)
    for w in (w2,):
        w.add("vazio.txt", b"")
        w.add("vazio.csv", b"")
        w.add("ok.txt", b"ola")

    report_v2 = w2.run(Params(deduplicate=False), recipe=DownloadsDetox(accepted=V2_FORMATS))
    assert all(isinstance(item, ItemOk) and item.warnings == () for item in report_v2.items)

    v3_dir = tmp_path / "v3"
    v3_dir.mkdir()
    w3 = Workspace(v3_dir)
    w3.add("vazio.txt", b"")
    w3.add("vazio.csv", b"")
    w3.add("ok.txt", b"ola")

    report_v3 = w3.run(
        Params(deduplicate=False),
        recipe=DownloadsDetox(accepted=V2_FORMATS, report_anomalies=True),
    )
    item0, item1, item2 = report_v3.items
    assert isinstance(item0, ItemOk)
    assert [w.code for w in item0.warnings] == [ItemWarningCode.DETOX_EMPTY_FILE]
    assert isinstance(item1, ItemOk)
    assert item1.warnings == ()
    assert isinstance(item2, ItemOk)
    assert item2.warnings == ()


def test_receita_v3_emite_extension_mismatch_quando_classify_aceita_divergencia(
    work: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    work.add("foto.png", samples.jpeg())
    monkeypatch.setattr(
        "goblinshift.processing.downloads_detox.recipe.classify",
        lambda source, name, accepted: Format.JPEG,
    )

    report = work.run(recipe=DownloadsDetox(accepted=V2_FORMATS, report_anomalies=True))

    [item] = report.items
    assert isinstance(item, ItemOk)
    assert [w.code for w in item.warnings] == [ItemWarningCode.DETOX_EXTENSION_MISMATCH]


def test_receita_v3_continua_rejeitando_extensao_divergente_padrao(work: Workspace) -> None:
    work.add("foto.png", samples.jpeg())

    report = work.run(recipe=DownloadsDetox(accepted=V2_FORMATS, report_anomalies=True))

    [item] = report.items
    assert isinstance(item, ItemRejected)


def test_catalogo_v3_valida_name_template_name_case_e_conflitos() -> None:
    model = DownloadsDetoxV3Parameters.model_validate(
        {"name_case": "slug", "name_template": "{index}-{name}"}
    )
    assert model.to_params() == params_v3_from_mapping(model.model_dump(mode="json"))

    # name_template fora de preserve (com indexed) é recusado.
    with pytest.raises(ValidationError):
        DownloadsDetoxV3Parameters.model_validate(
            {"name_mode": "indexed", "name_template": "{index}-{name}"}
        )

    # name_prefix explícito fora de indexed continua recusado.
    with pytest.raises(ValidationError):
        DownloadsDetoxV3Parameters.model_validate({"name_prefix": "doc"})

    # Placeholder desconhecido é recusado.
    with pytest.raises(ValidationError):
        DownloadsDetoxV3Parameters.model_validate({"name_template": "{foo}"})
