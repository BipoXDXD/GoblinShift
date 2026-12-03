"""`POST /presets/{preset_id}/runs`: nova execução com a configuração do preset (1.1 e 1.6)."""

import uuid
from email.utils import format_datetime
from pathlib import Path
from typing import Any

import httpx2 as httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from goblinshift.catalog import CATALOG
from goblinshift.files.limits import MAX_BATCH_FILES
from goblinshift.files.storage import FileStorage
from goblinshift.identity import Scope
from goblinshift.runs.tables import run
from tests.api.support import assert_problem
from tests.api.test_runs import RUN_KEYS, body
from tests.identity.support import ALL_SCOPES, new_key
from tests.runs.support import count_rows, new_owner, ready_inputs

pytestmark = pytest.mark.integration

PRESETS = "/api/v1/presets"


class Account:
    def __init__(self, factory: sessionmaker[Session], scopes: frozenset[Scope] = ALL_SCOPES):
        self.id = new_owner(factory)
        self.headers = {"Authorization": f"Bearer {new_key(factory, self.id, scopes=scopes).token}"}


@pytest.fixture
def storage(tmp_path: Path) -> FileStorage:
    return FileStorage(tmp_path / "storage")


def create_preset(
    client: TestClient,
    account: Account,
    recipe_id: str = "csv-janitor",
    recipe_version: int = 1,
    **parameters: Any,
) -> dict[str, Any]:
    response = client.post(
        PRESETS,
        json={
            "name": f"p-{uuid.uuid4()}",
            "recipe_id": recipe_id,
            "recipe_version": recipe_version,
            "parameters": parameters,
        },
        headers=account.headers,
    )
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


def run_preset(
    client: TestClient,
    account: Account,
    preset_id: str,
    upload_ids: list[uuid.UUID],
    key: str | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    return client.post(
        f"{PRESETS}/{preset_id}/runs",
        json={"input_upload_ids": [str(u) for u in upload_ids]},
        headers={
            **account.headers,
            "Idempotency-Key": key or str(uuid.uuid4()),
            **(headers or {}),
        },
    )


def stored_run(factory: sessionmaker[Session], run_id: str) -> Any:
    with factory() as session:
        return session.execute(
            select(run.c.preset_id, run.c.parameters, run.c.recipe_id).where(
                run.c.id == uuid.UUID(run_id)
            )
        ).one()


def test_aceita_com_202_e_a_configuracao_do_preset(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory)
    preset = create_preset(client, account, trim_columns=["a"])

    response = run_preset(client, account, preset["id"], ready_inputs(factory, storage, account.id))

    assert response.status_code == 202, response.text
    body = response.json()
    assert body.keys() == RUN_KEYS | {"idempotency_expires_at"}
    assert response.headers["location"] == f"/api/v1/runs/{body['id']}"
    assert (body["recipe_id"], body["recipe_version"]) == ("csv-janitor", 1)
    saved = stored_run(factory, body["id"])
    assert saved.preset_id == uuid.UUID(preset["id"])
    assert saved.parameters["trim_columns"] == ["a"]
    assert saved.parameters["formula_guard"] == "none"


@pytest.mark.parametrize(
    "parameters",
    [{}, {"name_mode": "indexed", "name_prefix": "foto"}],
    ids=["defaults", "indexed"],
)
def test_preset_do_detox_executa_com_os_parametros_guardados(
    client: TestClient,
    factory: sessionmaker[Session],
    storage: FileStorage,
    parameters: dict[str, Any],
) -> None:
    # O default de `name_prefix` não pode voltar como "enviado" com `name_mode: preserve`.
    account = Account(factory)
    preset = create_preset(client, account, "downloads-detox", **parameters)

    response = run_preset(client, account, preset["id"], ready_inputs(factory, storage, account.id))

    assert response.status_code == 202, response.text
    assert stored_run(factory, response.json()["id"]).recipe_id == "downloads-detox"


def test_preset_image_forge_v1_executa_depois_da_v2(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    # Review Focus 1: o preset da v1 continua rodando a v1 até a retirada, avisando o `Sunset`.
    account = Account(factory)
    preset = create_preset(client, account, "image-forge", output_format="png")
    sunset_at = CATALOG.get_version("image-forge", 1).sunset_at
    assert sunset_at is not None

    response = run_preset(client, account, preset["id"], ready_inputs(factory, storage, account.id))

    assert response.status_code == 202, response.text
    assert response.headers["sunset"] == format_datetime(sunset_at, usegmt=True)
    assert (response.json()["recipe_id"], response.json()["recipe_version"]) == ("image-forge", 1)
    assert stored_run(factory, response.json()["id"]).parameters["output_format"] == "png"


def test_preset_v1_abre_e_executa_depois_da_v2(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    # Com a v2 do Detox publicada, a v1 fica deprecated: o preset salvo nela continua abrindo e
    # rodando como v1 até o Sunset, e as respostas avisam a data (1.6, ADR 067).
    account = Account(factory)
    sunset = "Thu, 01 Apr 2027 00:00:00 GMT"
    preset = create_preset(client, account, "downloads-detox", name_mode="indexed")

    opened = client.get(f"{PRESETS}/{preset['id']}", headers=account.headers)
    response = run_preset(client, account, preset["id"], ready_inputs(factory, storage, account.id))

    assert opened.status_code == 200, opened.text
    assert (opened.json()["recipe_version"], opened.headers["sunset"]) == (1, sunset)
    assert response.status_code == 202, response.text
    assert (response.json()["recipe_version"], response.headers["sunset"]) == (1, sunset)
    assert stored_run(factory, response.json()["id"]).parameters["name_mode"] == "indexed"


def test_replay_com_a_mesma_chave_devolve_a_mesma_execucao(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory)
    preset = create_preset(client, account)
    inputs = ready_inputs(factory, storage, account.id)
    key = str(uuid.uuid4())

    first = run_preset(client, account, preset["id"], inputs, key)
    again = run_preset(client, account, preset["id"], inputs, key)

    assert again.status_code == 202
    assert again.headers["idempotency-replayed"] == "true"
    assert again.json()["id"] == first.json()["id"]


def test_mesma_chave_em_post_runs_e_no_preset_e_outro_comando(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory)
    preset = create_preset(client, account)
    inputs = ready_inputs(factory, storage, account.id)
    key = str(uuid.uuid4())
    direct = client.post(
        "/api/v1/runs",
        json={
            "recipe_id": "csv-janitor",
            "recipe_version": 1,
            "input_upload_ids": [str(u) for u in inputs],
            "parameters": {},
        },
        headers={**account.headers, "Idempotency-Key": key},
    )

    response = run_preset(client, account, preset["id"], inputs, key)

    assert direct.status_code == 202
    assert_problem(response, 422, "IDEMPOTENCY_KEY_REUSED")


def test_preset_de_outra_conta_responde_404_sem_criar(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    preset = create_preset(client, Account(factory), trim_columns=["segredo"])
    attacker = Account(factory)

    response = run_preset(
        client, attacker, preset["id"], ready_inputs(factory, storage, attacker.id)
    )

    assert_problem(response, 404, "NOT_FOUND")
    assert "segredo" not in response.text
    assert count_rows(factory)["run"] == 0


@pytest.mark.parametrize("own_inputs", [0, 1], ids=["so-alheio", "proprio-e-alheio"])
def test_upload_de_outra_conta_responde_422_sem_criar(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage, own_inputs: int
) -> None:
    account = Account(factory)
    preset = create_preset(client, account)
    [foreign] = ready_inputs(factory, storage, new_owner(factory))
    inputs = [*ready_inputs(factory, storage, account.id, own_inputs), foreign]
    before = count_rows(factory)

    response = run_preset(client, account, preset["id"], inputs)

    problem = assert_problem(response, 422, "INPUT_NOT_AVAILABLE")
    assert str(foreign) not in response.text
    assert "errors" not in problem
    assert count_rows(factory) == before


def test_lote_no_teto_passa_pelo_schema(client: TestClient, factory: sessionmaker[Session]) -> None:
    # image-forge aceita 100 entradas, o mesmo teto do lote; os IDs não existem, então a
    # recusa que vem é a da conferência dos uploads, depois do schema e da receita.
    account = Account(factory)
    preset = create_preset(client, account, "image-forge")

    response = run_preset(
        client, account, preset["id"], [uuid.uuid4() for _ in range(MAX_BATCH_FILES)]
    )

    assert_problem(response, 422, "INPUT_NOT_AVAILABLE")


def test_lote_acima_do_teto_e_recusado_pelo_schema(
    client: TestClient, factory: sessionmaker[Session]
) -> None:
    account = Account(factory)
    preset = create_preset(client, account, "image-forge")

    response = run_preset(
        client, account, preset["id"], [uuid.uuid4() for _ in range(MAX_BATCH_FILES + 1)]
    )

    problem = assert_problem(response, 422, "VALIDATION_FAILED")
    # `too_long` é do schema; o teto da receita sairia como `value_error`.
    assert [(e["field"], e["code"]) for e in problem["errors"]] == [
        ("body.input_upload_ids", "too_long")
    ]
    assert count_rows(factory)["run"] == 0


def test_exige_tambem_o_escopo_presets_read(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    owner = Account(factory)
    preset = create_preset(client, owner)
    without_presets_read = new_key(factory, owner.id, scopes=ALL_SCOPES - {Scope.PRESETS_READ})

    response = client.post(
        f"{PRESETS}/{preset['id']}/runs",
        json={"input_upload_ids": [str(u) for u in ready_inputs(factory, storage, owner.id)]},
        headers={
            "Authorization": f"Bearer {without_presets_read.token}",
            "Idempotency-Key": str(uuid.uuid4()),
        },
    )

    assert_problem(response, 403, "INSUFFICIENT_SCOPE")
    assert count_rows(factory)["run"] == 0


@pytest.mark.parametrize(
    "body",
    [
        {"input_upload_ids": [], "parameters": {}},
        {"input_upload_ids": [], "recipe_id": "image-forge"},
        {"input_upload_ids": [], "preset_id": str(uuid.uuid4())},
    ],
    ids=["parameters", "recipe_id", "preset_id"],
)
def test_campo_alem_das_entradas_responde_422(
    client: TestClient, factory: sessionmaker[Session], body: dict[str, Any]
) -> None:
    account = Account(factory)
    preset = create_preset(client, account)

    response = client.post(
        f"{PRESETS}/{preset['id']}/runs",
        json=body,
        headers={**account.headers, "Idempotency-Key": str(uuid.uuid4())},
    )

    assert_problem(response, 422, "VALIDATION_FAILED")
    assert count_rows(factory)["run"] == 0


def test_sem_entradas_responde_422(client: TestClient, factory: sessionmaker[Session]) -> None:
    account = Account(factory)
    preset = create_preset(client, account)

    response = run_preset(client, account, preset["id"], [])

    body = assert_problem(response, 422, "VALIDATION_FAILED")
    assert [e["field"] for e in body["errors"]] == ["body.input_upload_ids"]


def test_sem_idempotency_key_responde_400(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory)
    preset = create_preset(client, account)

    response = client.post(
        f"{PRESETS}/{preset['id']}/runs",
        json={"input_upload_ids": [str(u) for u in ready_inputs(factory, storage, account.id)]},
        headers=account.headers,
    )

    assert_problem(response, 400, "IDEMPOTENCY_KEY_INVALID")


def test_excluir_o_preset_mantem_a_execucao_sem_o_vinculo(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory)
    preset = create_preset(client, account, trim_columns=["a"])
    accepted = run_preset(client, account, preset["id"], ready_inputs(factory, storage, account.id))

    deleted = client.delete(
        f"{PRESETS}/{preset['id']}", headers={**account.headers, "If-Match": '"1"'}
    )

    assert deleted.status_code == 204
    saved = stored_run(factory, accepted.json()["id"])
    assert saved.preset_id is None
    assert saved.parameters["trim_columns"] == ["a"]


def test_editar_o_preset_nao_muda_a_execucao_ja_aceita(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory)
    preset = create_preset(client, account, trim_columns=["a"])
    accepted = run_preset(client, account, preset["id"], ready_inputs(factory, storage, account.id))

    edited = client.put(
        f"{PRESETS}/{preset['id']}",
        json={
            "name": "Outro",
            "recipe_id": "csv-janitor",
            "recipe_version": 1,
            "parameters": {"trim_columns": ["b"]},
        },
        headers={**account.headers, "If-Match": '"1"'},
    )

    assert edited.status_code == 200
    saved = stored_run(factory, accepted.json()["id"])
    assert saved.parameters["trim_columns"] == ["a"]
    assert saved.preset_id == uuid.UUID(preset["id"])


def test_retry_depois_de_editar_o_preset_repete_a_mesma_execucao(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory)
    preset = create_preset(client, account, trim_columns=["a"])
    inputs = ready_inputs(factory, storage, account.id)
    key = str(uuid.uuid4())
    first = run_preset(client, account, preset["id"], inputs, key)
    edited = client.put(
        f"{PRESETS}/{preset['id']}",
        json={
            "name": "Editado",
            "recipe_id": "csv-janitor",
            "recipe_version": 1,
            "parameters": {"trim_columns": ["b"]},
        },
        headers={**account.headers, "If-Match": '"1"'},
    )
    assert edited.status_code == 200, edited.text

    again = run_preset(client, account, preset["id"], inputs, key)

    assert again.status_code == 202, again.text
    assert again.headers["idempotency-replayed"] == "true"
    assert again.json()["id"] == first.json()["id"]


def test_retry_depois_de_excluir_o_preset_repete_a_mesma_execucao(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory)
    preset = create_preset(client, account)
    inputs = ready_inputs(factory, storage, account.id)
    key = str(uuid.uuid4())
    first = run_preset(client, account, preset["id"], inputs, key)
    deleted = client.delete(
        f"{PRESETS}/{preset['id']}", headers={**account.headers, "If-Match": '"1"'}
    )
    assert deleted.status_code == 204, deleted.text

    again = run_preset(client, account, preset["id"], inputs, key)

    assert again.status_code == 202, again.text
    assert again.json()["id"] == first.json()["id"]


def test_mesma_chave_com_outras_entradas_no_mesmo_preset_e_outro_comando(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory)
    preset = create_preset(client, account)
    key = str(uuid.uuid4())
    run_preset(client, account, preset["id"], ready_inputs(factory, storage, account.id), key)

    other = run_preset(
        client, account, preset["id"], ready_inputs(factory, storage, account.id), key
    )

    assert_problem(other, 422, "IDEMPOTENCY_KEY_REUSED")


def _edit_preset(client: TestClient, account: Account, preset_id: str, if_match: str) -> None:
    edited = client.put(
        f"{PRESETS}/{preset_id}",
        json={
            "name": f"e-{uuid.uuid4()}",
            "recipe_id": "csv-janitor",
            "recipe_version": 1,
            "parameters": {"trim_columns": ["b"]},
        },
        headers={**account.headers, "If-Match": if_match},
    )
    assert edited.status_code == 200, edited.text


def test_if_match_da_revisao_lida_cria_a_run_com_essa_revisao(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory)
    preset = create_preset(client, account, trim_columns=["a"])
    _edit_preset(client, account, preset["id"], '"1"')

    response = run_preset(
        client,
        account,
        preset["id"],
        ready_inputs(factory, storage, account.id),
        headers={"If-Match": '"2"'},
    )

    assert response.status_code == 202, response.text
    assert response.json()["preset_revision"] == 2
    detail = client.get(response.headers["location"], headers=account.headers)
    assert detail.json()["preset_revision"] == 2
    assert stored_run(factory, response.json()["id"]).parameters["trim_columns"] == ["b"]


def test_if_match_de_revisao_antiga_responde_412_sem_criar_run(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory)
    preset = create_preset(client, account, trim_columns=["a"])
    _edit_preset(client, account, preset["id"], '"1"')
    inputs = ready_inputs(factory, storage, account.id)
    before = count_rows(factory)

    response = run_preset(client, account, preset["id"], inputs, headers={"If-Match": '"1"'})

    assert_problem(response, 412, "PRECONDITION_FAILED")
    assert count_rows(factory) == before


@pytest.mark.parametrize("header", [None, "*"], ids=["sem-if-match", "asterisco"])
def test_sem_if_match_roda_a_revisao_atual_e_a_grava(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage, header: str | None
) -> None:
    account = Account(factory)
    preset = create_preset(client, account, trim_columns=["a"])
    extra = {} if header is None else {"If-Match": header}

    response = run_preset(
        client, account, preset["id"], ready_inputs(factory, storage, account.id), headers=extra
    )

    assert response.status_code == 202, response.text
    assert response.json()["preset_revision"] == 1


@pytest.mark.parametrize(
    "header",
    ['W/"1"', '"1", "2"', "1", 'W/"x', "abc", '"' + "9" * 40 + '"'],
    ids=["fraco", "lista", "sem-aspas", "fraco-truncado", "texto", "40-digitos"],
)
def test_if_match_fora_da_forma_responde_400(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage, header: str
) -> None:
    account = Account(factory)
    preset = create_preset(client, account)
    inputs = ready_inputs(factory, storage, account.id)
    before = count_rows(factory)

    response = run_preset(client, account, preset["id"], inputs, headers={"If-Match": header})

    assert_problem(response, 400, "BAD_REQUEST")
    assert count_rows(factory) == before


@pytest.mark.parametrize("header", ['"1"', '"2"'], ids=["revisao-dele", "outra-revisao"])
def test_if_match_em_preset_de_outra_conta_responde_404_sem_criar(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage, header: str
) -> None:
    preset = create_preset(client, Account(factory), trim_columns=["segredo"])
    attacker = Account(factory)
    inputs = ready_inputs(factory, storage, attacker.id)
    before = count_rows(factory)

    response = run_preset(client, attacker, preset["id"], inputs, headers={"If-Match": header})

    assert_problem(response, 404, "NOT_FOUND")
    assert "segredo" not in response.text
    assert count_rows(factory) == before


def test_replay_com_if_match_antigo_depois_de_editar_repete_a_execucao(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    # O replay vem antes da leitura do preset: o retry repete a Run aceita, mesmo com o If-Match
    # que agora seria de revisão antiga (412 só para uma chave nova).
    account = Account(factory)
    preset = create_preset(client, account, trim_columns=["a"])
    inputs = ready_inputs(factory, storage, account.id)
    key = str(uuid.uuid4())
    first = run_preset(client, account, preset["id"], inputs, key, headers={"If-Match": '"1"'})
    assert first.status_code == 202, first.text
    _edit_preset(client, account, preset["id"], '"1"')
    before = count_rows(factory)

    again = run_preset(client, account, preset["id"], inputs, key, headers={"If-Match": '"1"'})

    assert again.status_code == 202, again.text
    assert again.headers["idempotency-replayed"] == "true"
    assert again.json()["id"] == first.json()["id"]
    assert again.json()["preset_revision"] == 1
    assert count_rows(factory) == before


def test_run_sem_preset_tem_revisao_nula(
    client: TestClient, factory: sessionmaker[Session], storage: FileStorage
) -> None:
    account = Account(factory)
    inputs = ready_inputs(factory, storage, account.id)

    response = client.post(
        "/api/v1/runs",
        json=body(inputs),
        headers={**account.headers, "Idempotency-Key": str(uuid.uuid4())},
    )

    assert response.status_code == 202, response.text
    assert response.json()["preset_revision"] is None
    detail = client.get(response.headers["location"], headers=account.headers)
    assert detail.json()["preset_revision"] is None
