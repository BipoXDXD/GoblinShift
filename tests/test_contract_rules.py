"""Recusas esperadas no teste de contrato (`scripts/contract_rules.py`).

O check `positive_data_acceptance` do Schemathesis acusa toda recusa de entrada que a spec permite.
Algumas regras do domínio não cabem em JSON Schema (soma do lote, cursor assinado, campo exigido
só sem `validate_only`). Cada uma vira uma regra estreita: operação, status, código do problema e
o campo ou a condição da requisição. Qualquer outra recusa continua reprovando o job.
"""

from typing import Any

import pytest

from goblinshift.entrypoints.api.json_command import MAX_COMMAND_BYTES
from scripts.contract_rules import (
    Rejection,
    is_expected_missing_header,
    is_expected_oversized_command,
    is_expected_read_after_delete,
    is_expected_rejection,
    normalize_integral_floats,
)

CREATE_RUN = "POST /api/v1/runs"
LIST_RUNS = "GET /api/v1/runs"
CREATE_UPLOADS = "POST /api/v1/uploads"
PUT_CONTENT = "PUT /api/v1/uploads/{upload_id}/content"
GET_UPLOAD = "GET /api/v1/uploads/{upload_id}"
CREATE_PRESET = "POST /api/v1/presets"
REPLACE_PRESET = "PUT /api/v1/presets/{preset_id}"
DELETE_PRESET = "DELETE /api/v1/presets/{preset_id}"
RUN_PRESET = "POST /api/v1/presets/{preset_id}/runs"
REUSE_ARTIFACT = "POST /api/v1/artifacts/{artifact_id}/reuse"
CREATE_WEBHOOK = "POST /api/v1/webhooks"
UPDATE_WEBHOOK = "PATCH /api/v1/webhooks/{webhook_id}"
TEST_WEBHOOK = "POST /api/v1/webhooks/{webhook_id}/test"


def _problem(code: str, *errors: tuple[str, str]) -> dict[str, Any]:
    body: dict[str, Any] = {"code": code}
    if errors:
        body["errors"] = [{"field": f, "code": c, "message": "x"} for f, c in errors]
    return body


def _rejection(
    operation: str,
    status: int,
    problem: dict[str, Any] | None,
    *,
    headers: dict[str, str] | None = None,
    query: dict[str, Any] | None = None,
    body: Any = None,
) -> Rejection:
    return Rejection(operation, status, problem, headers or {}, query or {}, body)


@pytest.mark.parametrize(
    "rejection",
    [
        _rejection(CREATE_RUN, 400, _problem("IDEMPOTENCY_KEY_INVALID")),
        _rejection(
            CREATE_RUN,
            422,
            _problem("VALIDATION_FAILED", ("body.input_upload_ids", "value_error")),
        ),
        _rejection(LIST_RUNS, 400, _problem("BAD_REQUEST"), query={"cursor": "abc"}),
        _rejection(CREATE_UPLOADS, 422, _problem("VALIDATION_FAILED", ("body.items", "invalid"))),
        _rejection(PUT_CONTENT, 422, _problem("VALIDATION_FAILED", ("body", "size_mismatch"))),
        _rejection(PUT_CONTENT, 422, _problem("VALIDATION_FAILED", ("body", "signature_mismatch"))),
        _rejection(PUT_CONTENT, 413, _problem("BODY_TOO_LARGE")),
        _rejection(PUT_CONTENT, 410, _problem("GONE")),
        _rejection(CREATE_RUN, 422, _problem("INPUT_NOT_AVAILABLE")),
        _rejection(
            CREATE_RUN, 400, _problem("JSON_INVALID"), body={"parameters": {"x": ["a\x00"]}}
        ),
        _rejection(
            CREATE_UPLOADS,
            422,
            _problem("VALIDATION_FAILED", ("body.items.1.name", "invalid")),
            body={"items": [{"name": "a"}, {"name": ".."}]},
        ),
        _rejection(
            CREATE_UPLOADS,
            422,
            _problem("VALIDATION_FAILED", ("body.items.0.name", "invalid")),
            body={"items": [{"name": "a\U000e0001b"}]},
        ),
        _rejection(
            CREATE_UPLOADS,
            422,
            _problem("VALIDATION_FAILED", ("body.items.0.size", "invalid")),
            body={"items": [{"name": "dados.csv", "size": 50 * 1024 * 1024 + 1}]},
        ),
        _rejection(
            CREATE_RUN,
            422,
            _problem(
                "VALIDATION_FAILED",
                ("body.parameters", "value_error"),
                ("body.parameters.filters.0", "value_error"),
                ("body.input_upload_ids", "value_error"),
            ),
        ),
        _rejection(
            REUSE_ARTIFACT,
            422,
            _problem("IDEMPOTENCY_KEY_REUSED"),
            headers={"Idempotency-Key": "chave-repetida-1234"},
        ),
    ],
    ids=[
        "chave-ausente",
        "sem-uploads",
        "cursor-forjado",
        "lote-acima-de-512-mib",
        "conteudo-curto",
        "video-grande-sem-assinatura",
        "conteudo-longo",
        "upload-que-ja-falhou",
        "uploads-inexistentes",
        "nul-no-corpo",
        "nome-ponto-ponto",
        "nome-com-formato-fora-do-plano-basico",
        "arquivo-comum-acima-de-32-mib",
        "regra-cruzada-dos-parametros",
        "reuso-idempotency-key-reutilizada",
    ],
)
def test_aceita_recusa_por_regra_que_o_json_schema_nao_expressa(rejection: Rejection) -> None:
    assert is_expected_rejection(rejection)


@pytest.mark.parametrize(
    "rejection",
    [
        # A chave foi enviada: se o formato bate com a spec, recusar é defeito.
        _rejection(
            CREATE_RUN,
            400,
            _problem("IDEMPOTENCY_KEY_INVALID"),
            headers={"idempotency-key": "a" * 16},
        ),
        # Erro do próprio schema (tamanho, tipo, enum) é drift, não regra de domínio.
        _rejection(
            CREATE_RUN,
            422,
            _problem(
                "VALIDATION_FAILED",
                ("body.input_upload_ids", "value_error"),
                ("body.parameters.name_prefix", "string_too_long"),
            ),
        ),
        _rejection(
            CREATE_RUN, 422, _problem("VALIDATION_FAILED", ("body.recipe_id", "value_error"))
        ),
        _rejection(PUT_CONTENT, 413, _problem("JSON_INVALID")),
        _rejection(CREATE_RUN, 400, _problem("JSON_INVALID"), body={"parameters": {"x": "a"}}),
        _rejection(
            CREATE_UPLOADS,
            422,
            _problem("VALIDATION_FAILED", ("body.items.0.name", "invalid")),
            body={"items": [{"name": "a/b"}, {"name": ".."}]},
        ),
        _rejection(
            CREATE_UPLOADS,
            422,
            _problem("VALIDATION_FAILED", ("body.items.0.name", "invalid")),
            body={"items": [{"name": "a\u202eb"}]},
        ),
        _rejection(CREATE_RUN, 422, _problem("VALIDATION_FAILED")),
        _rejection(LIST_RUNS, 400, _problem("BAD_REQUEST")),
        _rejection(LIST_RUNS, 422, _problem("VALIDATION_FAILED"), query={"cursor": "abc"}),
        _rejection(
            CREATE_UPLOADS, 422, _problem("VALIDATION_FAILED", ("body.items.0.name", "invalid"))
        ),
        _rejection(PUT_CONTENT, 422, _problem("VALIDATION_FAILED", ("body", "other"))),
        _rejection("GET /api/v1/me", 400, _problem("IDEMPOTENCY_KEY_INVALID")),
        _rejection(CREATE_RUN, 400, None),
    ],
    ids=[
        "chave-enviada",
        "erro-de-schema-junto",
        "value-error-fora-dos-parametros",
        "413-com-outro-codigo",
        "json-invalido-sem-nul",
        "nome-invalido-que-nao-e-ponto",
        "nome-com-formato-publicado-no-padrao",
        "422-sem-errors",
        "400-sem-cursor",
        "cursor-com-outro-status",
        "nome-do-item",
        "outro-codigo-no-conteudo",
        "outra-operacao",
        "corpo-que-nao-e-problema",
    ],
)
def test_recusa_fora_das_regras_continua_falha(rejection: Rejection) -> None:
    assert not is_expected_rejection(rejection)


def test_normaliza_floats_inteiros_aninhados_para_int() -> None:
    body = {"items": [{"name": "a", "size": 17478.0}], "ratio": 0.5, "flag": True, "n": 3}

    normalized = normalize_integral_floats(body)

    assert normalized == {
        "items": [{"name": "a", "size": 17478}],
        "ratio": 0.5,
        "flag": True,
        "n": 3,
    }
    assert type(normalized["items"][0]["size"]) is int


def test_normalizacao_preserva_o_que_nao_e_json_de_objeto() -> None:
    assert normalize_integral_floats(b"\x89PNG") == b"\x89PNG"
    assert normalize_integral_floats(None) is None


def test_upload_excluido_continua_legivel_com_availability_deleted() -> None:
    # 1.6: GET mostra o estado do próprio upload, inclusive excluído; o check use_after_free do
    # Schemathesis espera 404.
    assert is_expected_read_after_delete(GET_UPLOAD, 200, {"availability": "deleted"})


@pytest.mark.parametrize(
    ("operation", "status", "body"),
    [
        (GET_UPLOAD, 200, {"availability": "available"}),
        (GET_UPLOAD, 200, None),
        (GET_UPLOAD, 202, {"availability": "deleted"}),
        ("GET /api/v1/artifacts/{artifact_id}", 200, {"availability": "deleted"}),
    ],
    ids=["ainda-disponivel", "sem-corpo", "outro-status", "outra-operacao"],
)
def test_leitura_apos_exclusao_fora_da_regra_continua_falha(
    operation: str, status: int, body: dict[str, Any] | None
) -> None:
    assert not is_expected_read_after_delete(operation, status, body)


@pytest.mark.parametrize(
    "item",
    [
        pytest.param({"name": "clipe.mp4", "size": 50 * 1024 * 1024 + 1}, id="video-acima-de-50"),
        pytest.param({"name": "dados.csv", "size": 50 * 1024 * 1024}, id="comum-no-teto"),
    ],
)
def test_recusa_de_tamanho_dentro_do_teto_do_tipo_continua_falha(item: dict[str, Any]) -> None:
    # O teto publicado é o do vídeo (256 MiB); só o arquivo comum acima de 50 MiB pode ser recusado.
    rejection = _rejection(
        CREATE_UPLOADS,
        422,
        _problem("VALIDATION_FAILED", ("body.items.0.size", "invalid")),
        body={"items": [item]},
    )

    assert not is_expected_rejection(rejection)


@pytest.mark.parametrize(
    "rejection",
    [
        _rejection(
            CREATE_PRESET,
            422,
            _problem(
                "VALIDATION_FAILED",
                ("body.parameters", "value_error"),
                ("body.name", "value_error"),
            ),
        ),
        _rejection(
            REPLACE_PRESET, 422, _problem("VALIDATION_FAILED", ("body.parameters", "value_error"))
        ),
        _rejection(RUN_PRESET, 422, _problem("INPUT_NOT_AVAILABLE")),
        _rejection(
            REPLACE_PRESET, 412, _problem("PRECONDITION_FAILED"), headers={"If-Match": '"1"'}
        ),
        _rejection(
            DELETE_PRESET, 412, _problem("PRECONDITION_FAILED"), headers={"If-Match": '"7"'}
        ),
        _rejection(RUN_PRESET, 412, _problem("PRECONDITION_FAILED"), headers={"If-Match": '"7"'}),
        _rejection(
            RUN_PRESET,
            422,
            _problem("VALIDATION_FAILED", ("body.input_upload_ids", "value_error")),
        ),
    ],
    ids=[
        "preset-regra-cruzada-e-nome",
        "substituir-regra-cruzada",
        "uploads-alheios",
        "substituir-revisao-vencida",
        "excluir-revisao-vencida",
        "rodar-preset-revisao-vencida",
        "lote",
    ],
)
def test_aceita_recusas_de_dominio_dos_presets(rejection: Rejection) -> None:
    assert is_expected_rejection(rejection)


@pytest.mark.parametrize(
    "rejection",
    [
        _rejection(
            CREATE_PRESET, 422, _problem("VALIDATION_FAILED", ("body.recipe_id", "string_type"))
        ),
        _rejection(REPLACE_PRESET, 412, _problem("PRECONDITION_FAILED")),
        _rejection(CREATE_PRESET, 412, _problem("PRECONDITION_FAILED"), headers={"If-Match": "1"}),
        _rejection(RUN_PRESET, 422, _problem("VALIDATION_FAILED", ("body.extra", "value_error"))),
    ],
    ids=[
        "restricao-do-schema",
        "412-sem-if-match",
        "412-fora-de-put-e-delete",
        "campo-fora-das-entradas",
    ],
)
def test_recusas_de_preset_fora_das_regras_continuam_falha(rejection: Rejection) -> None:
    assert not is_expected_rejection(rejection)


@pytest.mark.parametrize("operation", [REPLACE_PRESET, DELETE_PRESET])
def test_if_match_ausente_responde_428_por_contrato(operation: str) -> None:
    # 1.6: precondição ausente é 428 (RFC 6585); o Schemathesis espera 400 ou 422.
    assert is_expected_missing_header(operation, "If-Match", 428, {"code": "PRECONDITION_REQUIRED"})


@pytest.mark.parametrize(
    ("operation", "header", "status", "code"),
    [
        (REPLACE_PRESET, "If-Match", 200, None),
        (REPLACE_PRESET, "If-Match", 428, "BAD_REQUEST"),
        (REPLACE_PRESET, "Idempotency-Key", 428, "PRECONDITION_REQUIRED"),
        (CREATE_PRESET, "If-Match", 428, "PRECONDITION_REQUIRED"),
    ],
    ids=["aceito", "outro-codigo", "outro-header", "outra-operacao"],
)
def test_header_ausente_fora_da_regra_continua_falha(
    operation: str, header: str, status: int, code: str | None
) -> None:
    problem = None if code is None else {"code": code}

    assert not is_expected_missing_header(operation, header, status, problem)


def _body_with_columns_of(total_chars: int) -> dict[str, Any]:
    """Comando com `output_columns` a mais, como o coverage do Schemathesis gera (maxItems + 1)."""
    return {"name": "x", "parameters": {"output_columns": ["c" * total_chars] * 2}}


def test_comando_que_passa_do_teto_de_bytes_e_recusado_com_413_por_contrato() -> None:
    """O teste negativo gera lista acima do `maxItems` com textos longos: o comando passa dos
    64 KiB e o corpo grande demais (413, publicado na spec) vem antes da validação do schema."""
    body = _body_with_columns_of(MAX_COMMAND_BYTES)

    assert is_expected_oversized_command(413, _problem("BODY_TOO_LARGE"), body)


@pytest.mark.parametrize(
    ("status", "problem", "body"),
    [
        (413, _problem("BODY_TOO_LARGE"), _body_with_columns_of(10)),
        (200, None, _body_with_columns_of(MAX_COMMAND_BYTES)),
        (422, _problem("VALIDATION_FAILED"), _body_with_columns_of(MAX_COMMAND_BYTES)),
        (413, _problem("SOMETHING_ELSE"), _body_with_columns_of(MAX_COMMAND_BYTES)),
        (413, None, _body_with_columns_of(MAX_COMMAND_BYTES)),
        (413, _problem("BODY_TOO_LARGE"), None),
        (413, _problem("BODY_TOO_LARGE"), b"x" * (MAX_COMMAND_BYTES + 1)),
    ],
    ids=[
        "corpo-pequeno",
        "aceito-200",
        "validacao-422",
        "outro-codigo",
        "sem-problema",
        "sem-corpo-json",
        "corpo-binario",
    ],
)
def test_413_sem_corpo_realmente_grande_continua_falha(
    status: int, problem: dict[str, Any] | None, body: Any
) -> None:
    assert not is_expected_oversized_command(status, problem, body)


@pytest.mark.parametrize("operation", [CREATE_PRESET, REPLACE_PRESET, CREATE_RUN, RUN_PRESET])
def test_aceita_413_de_comando_acima_do_teto_na_recusa_de_dado_valido(operation: str) -> None:
    """Mesmo com `maxLength` nos nomes de coluna, a spec permite um comando acima do teto."""
    rejection = _rejection(
        operation,
        413,
        _problem("BODY_TOO_LARGE"),
        body=_body_with_columns_of(MAX_COMMAND_BYTES),
    )

    assert is_expected_rejection(rejection)


@pytest.mark.parametrize(
    "body",
    [_body_with_columns_of(10), None, b"x" * (MAX_COMMAND_BYTES + 1)],
    ids=["pequeno", "nenhum", "binario"],
)
def test_413_de_comando_sem_corpo_grande_continua_falha_na_recusa_de_dado_valido(
    body: Any,
) -> None:
    assert not is_expected_rejection(
        _rejection(CREATE_PRESET, 413, _problem("BODY_TOO_LARGE"), body=body)
    )


def test_aceita_upload_do_select_do_preset_fora_das_entradas_da_execucao() -> None:
    """O `select` do preset cita uploads que a execução precisa trazer; o schema não relaciona os
    dois (`_check_upload_references`)."""
    rejection = _rejection(
        RUN_PRESET,
        422,
        _problem(
            "VALIDATION_FAILED",
            ("body.parameters.select.0.upload_id", "value_error"),
            ("body.parameters.select.1.upload_id", "value_error"),
        ),
    )

    assert is_expected_rejection(rejection)


@pytest.mark.parametrize(
    "errors",
    [
        [("body.parameters.select.0.upload_id", "invalid")],
        [("body.parameters.select.0.name", "value_error")],
        [("body.parameters.filters", "value_error")],
        [("body.parameters.select.0.upload_id", "value_error"), ("body.other", "value_error")],
    ],
    ids=["outro-codigo", "outro-campo-do-select", "outro-parametro", "mistura-com-fora-da-regra"],
)
def test_recusa_do_preset_fora_do_select_continua_falha(errors: list[tuple[str, str]]) -> None:
    rejection = _rejection(RUN_PRESET, 422, _problem("VALIDATION_FAILED", *errors))

    assert not is_expected_rejection(rejection)


def test_chave_reutilizada_no_lote_de_uploads_depende_do_estado() -> None:
    # O fuzzer repete a mesma Idempotency-Key com outro corpo: quem decide é o lote que a chave já
    # criou, não o schema.
    assert is_expected_rejection(
        _rejection(
            CREATE_UPLOADS,
            422,
            _problem("IDEMPOTENCY_KEY_REUSED"),
            headers={"Idempotency-Key": "k" * 16},
        )
    )


@pytest.mark.parametrize(
    "rejection",
    [
        _rejection(CREATE_UPLOADS, 422, _problem("IDEMPOTENCY_KEY_REUSED")),
        _rejection(
            CREATE_RUN,
            422,
            _problem("IDEMPOTENCY_KEY_REUSED"),
            headers={"Idempotency-Key": "k" * 16},
        ),
    ],
    ids=["sem-chave", "fora-dos-uploads"],
)
def test_chave_reutilizada_so_vale_com_a_chave_e_nos_uploads(rejection: Rejection) -> None:
    assert not is_expected_rejection(rejection)


@pytest.mark.parametrize(
    "rejection",
    [
        _rejection(
            CREATE_WEBHOOK,
            422,
            _problem("VALIDATION_FAILED", ("body.url", "value_error")),
            body={"url": "http://localhost/hook", "events": ["run.succeeded"]},
        ),
        _rejection(
            CREATE_WEBHOOK,
            409,
            _problem("STATE_CONFLICT"),
            headers={"Idempotency-Key": "k" * 16},
            body={"url": "https://hooks.example.com/hook", "events": ["run.succeeded"]},
        ),
        _rejection(
            UPDATE_WEBHOOK,
            422,
            _problem("VALIDATION_FAILED", ("body", "value_error")),
            body={},
        ),
        _rejection(
            UPDATE_WEBHOOK,
            422,
            _problem("VALIDATION_FAILED", ("body", "value_error")),
            body={"enabled": None, "events": None},
        ),
        _rejection(TEST_WEBHOOK, 409, _problem("STATE_CONFLICT")),
    ],
    ids=[
        "webhook-url-ssrf",
        "webhook-conflito-estado",
        "webhook-patch-vazio",
        "webhook-patch-nulos",
        "webhook-teste-pausado",
    ],
)
def test_aceita_recusas_de_dominio_dos_webhooks(rejection: Rejection) -> None:
    assert is_expected_rejection(rejection)


@pytest.mark.parametrize(
    "rejection",
    [
        _rejection(
            CREATE_WEBHOOK,
            422,
            _problem("VALIDATION_FAILED", ("body.events", "value_error")),
        ),
        _rejection(
            CREATE_WEBHOOK,
            422,
            _problem("VALIDATION_FAILED", ("body.url", "string_too_long")),
        ),
        _rejection(
            UPDATE_WEBHOOK,
            422,
            _problem("VALIDATION_FAILED", ("body", "value_error")),
            body={"enabled": False},
        ),
        _rejection(
            UPDATE_WEBHOOK,
            422,
            _problem("VALIDATION_FAILED", ("body.events", "too_short")),
            body={"events": []},
        ),
        _rejection(
            UPDATE_WEBHOOK,
            422,
            _problem("VALIDATION_FAILED", ("body", "value_error")),
            body=None,
        ),
        _rejection(UPDATE_WEBHOOK, 409, _problem("STATE_CONFLICT")),
    ],
    ids=[
        "webhook-erro-fora-da-url",
        "webhook-url-erro-de-schema",
        "webhook-patch-com-enabled",
        "webhook-patch-com-events-vazio",
        "webhook-patch-sem-objeto",
        "webhook-409-fora-de-create-e-test",
    ],
)
def test_recusas_de_webhook_fora_das_regras_continuam_falha(rejection: Rejection) -> None:
    assert not is_expected_rejection(rejection)
