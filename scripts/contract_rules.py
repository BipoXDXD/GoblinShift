"""Recusas que o teste de contrato aceita, e só elas (scripts/contract-test.sh).

O check `positive_data_acceptance` do Schemathesis gera entradas que a spec permite e exige que a
API as aceite. As regras abaixo são do domínio e não cabem em JSON Schema; cada uma casa com uma
operação, um status, um código de problema e o campo ou a condição que a explicam. Recusa fora
delas continua reprovando o job, porque indica spec mais frouxa que a API.

Sem dependência do Schemathesis, para ser testado na suíte comum; o adaptador é
`scripts/contract_hooks.py`.
"""

import json
import re
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from goblinshift.entrypoints.api.json_command import MAX_COMMAND_BYTES
from goblinshift.files.limits import max_file_bytes_for

_OK = 200
_BAD_REQUEST = 400
_CONFLICT = 409
_GONE = 410
_CONTENT_TOO_LARGE = 413
_UNPROCESSABLE = 422
# Código do Pydantic para erro levantado por validador próprio, não por uma restrição do schema.
_DOMAIN_ERROR = "value_error"
_GET_UPLOAD = "GET /api/v1/uploads/{upload_id}"
_PRECONDITION_FAILED = 412
_PRECONDITION_REQUIRED = 428
_IF_MATCH = "if-match"
_PRESET_WITH_IF_MATCH = frozenset(
    {"PUT /api/v1/presets/{preset_id}", "DELETE /api/v1/presets/{preset_id}"}
)
_ITEM_NAME_FIELD = re.compile(r"body\.items\.(?P<index>\d+)\.name")
_LAST_BMP_CODEPOINT = 0xFFFF
_ITEM_SIZE_FIELD = re.compile(r"body\.items\.(?P<index>\d+)\.size")
_SELECT_UPLOAD_FIELD = re.compile(r"body\.parameters\.select\.\d+\.upload_id")


@dataclass(frozen=True)
class Rejection:
    """Resposta 4xx a uma requisição que a spec permite."""

    operation: str
    status: int
    problem: Mapping[str, Any] | None
    headers: Mapping[str, str]
    query: Mapping[str, Any]
    body: Any = None

    def has_header(self, name: str) -> bool:
        return name.lower() in {header.lower() for header in self.headers}

    def field_errors(self) -> set[tuple[str, str]]:
        errors = (self.problem or {}).get("errors") or []
        return {(error["field"], error["code"]) for error in errors}


@dataclass(frozen=True)
class _Rule:
    operation: str
    status: int
    code: str
    applies: Callable[[Rejection], bool]


def _only_errors(*allowed: tuple[str, str]) -> Callable[[Rejection], bool]:
    def applies(rejection: Rejection) -> bool:
        errors = rejection.field_errors()
        return bool(errors) and errors <= set(allowed)

    return applies


def _has_nul(value: Any) -> bool:
    if isinstance(value, str):
        return "\0" in value
    if isinstance(value, dict):
        return any(_has_nul(key) or _has_nul(item) for key, item in value.items())
    if isinstance(value, list):
        return any(_has_nul(item) for item in value)
    return False


def _only_unpublished_names(rejection: Rejection) -> bool:
    """Todo erro aponta um `items[i].name` que o padrão publicado não consegue recusar.

    São "." e "..", que exigiriam lookahead, e os nomes com formato invisível (Cf) fora do plano
    básico, que o ECMA-262 sem a flag `u` só escreve como par de surrogates.
    """
    errors = rejection.field_errors()
    items = rejection.body.get("items") if isinstance(rejection.body, dict) else None
    if not errors or not isinstance(items, list):
        return False
    return all(code == "invalid" and _is_unpublished_name(items, field) for field, code in errors)


def _is_unpublished_name(items: list[Any], field: str) -> bool:
    match = _ITEM_NAME_FIELD.fullmatch(field)
    if match is None or int(match["index"]) >= len(items):
        return False
    item = items[int(match["index"])]
    name = item.get("name") if isinstance(item, dict) else None
    if not isinstance(name, str):
        return False
    return name in {".", ".."} or any(_is_astral_format(char) for char in name)


def _is_astral_format(char: str) -> bool:
    return ord(char) > _LAST_BMP_CODEPOINT and unicodedata.category(char) == "Cf"


def _only_oversized_common_files(rejection: Rejection) -> bool:
    """Todo erro aponta um item que não é vídeo pelo nome e passa do teto do arquivo comum.

    A spec publica o teto do vídeo (256 MiB); o do tipo depende do nome (1.7, ADR 036).
    """
    errors = rejection.field_errors()
    items = rejection.body.get("items") if isinstance(rejection.body, dict) else None
    if not errors or not isinstance(items, list):
        return False
    return all(code == "invalid" and _is_oversized_common(items, field) for field, code in errors)


def _is_oversized_common(items: list[Any], field: str) -> bool:
    match = _ITEM_SIZE_FIELD.fullmatch(field)
    if match is None or int(match["index"]) >= len(items):
        return False
    item = items[int(match["index"])]
    if not isinstance(item, dict) or not isinstance(item.get("name"), str):
        return False
    size = item.get("size")
    return isinstance(size, int) and size > max_file_bytes_for(item["name"])


def _only_run_domain_errors(rejection: Rejection) -> bool:
    """Só erros de validador próprio, nos uploads citados ou nos parâmetros da receita."""
    errors = rejection.field_errors()
    return bool(errors) and all(
        code == _DOMAIN_ERROR
        and (field == "body.input_upload_ids" or field.partition(".")[2].startswith("parameters"))
        for field, code in errors
    )


def _only_preset_domain_errors(rejection: Rejection) -> bool:
    """Só erros de validador próprio: nome com controle ou só espaços, regra cruzada da receita."""
    errors = rejection.field_errors()
    return bool(errors) and all(
        code == _DOMAIN_ERROR and (field == "body.name" or field.startswith("body.parameters"))
        for field, code in errors
    )


def _exceeds_command_limit(body: Any) -> bool:
    """Corpo JSON que passa dos `MAX_COMMAND_BYTES` (o que não é JSON tem outro limite)."""
    return isinstance(body, dict | list) and len(json.dumps(body).encode()) > MAX_COMMAND_BYTES


def _only_preset_run_domain_errors(rejection: Rejection) -> bool:
    """Só uploads fora do lote: o `input_upload_ids` ou o `select` que o preset guardou."""
    errors = rejection.field_errors()
    return bool(errors) and all(
        code == _DOMAIN_ERROR
        and (field == "body.input_upload_ids" or _SELECT_UPLOAD_FIELD.fullmatch(field) is not None)
        for field, code in errors
    )


def _is_empty_webhook_patch(rejection: Rejection) -> bool:
    """`PATCH /webhooks/{id}` exige ao menos `enabled` ou `events` não nulos."""
    if not isinstance(rejection.body, dict):
        return False
    has_update = (
        rejection.body.get("enabled") is not None or rejection.body.get("events") is not None
    )
    return not has_update and rejection.field_errors() == {("body", "value_error")}


_ANY_OPERATION = "*"

_RULES = (
    # O PostgreSQL não guarda NUL em text nem em jsonb, e o JSON Schema não tem como proibi-lo em
    # todo texto; o decodificador dos comandos o recusa com 400 (`json_command`).
    _Rule(_ANY_OPERATION, _BAD_REQUEST, "JSON_INVALID", lambda rejection: _has_nul(rejection.body)),
    # O teto do corpo em bytes (`json_command`) é do envelope, não de um campo: o JSON Schema não
    # tem como limitar o tamanho serializado, e as listas de nomes de coluna passam dele mesmo com
    # o `maxLength` de cada nome.
    _Rule(
        _ANY_OPERATION,
        _CONTENT_TOO_LARGE,
        "BODY_TOO_LARGE",
        lambda rejection: _exceeds_command_limit(rejection.body),
    ),
    _Rule("POST /api/v1/uploads", _UNPROCESSABLE, "VALIDATION_FAILED", _only_unpublished_names),
    _Rule(
        "POST /api/v1/uploads", _UNPROCESSABLE, "VALIDATION_FAILED", _only_oversized_common_files
    ),
    # O fuzzer repete a mesma Idempotency-Key com outro corpo: o lote que a chave já criou, não o
    # schema, decide (como o `If-Match` vencido dos presets).
    _Rule(
        "POST /api/v1/uploads",
        _UNPROCESSABLE,
        "IDEMPOTENCY_KEY_REUSED",
        lambda rejection: rejection.has_header("Idempotency-Key"),
    ),
    _Rule(
        "POST /api/v1/artifacts/{artifact_id}/reuse",
        _UNPROCESSABLE,
        "IDEMPOTENCY_KEY_REUSED",
        lambda rejection: rejection.has_header("Idempotency-Key"),
    ),
    # A chave só é exigida sem `validate_only`, e OpenAPI não tem parâmetro condicional. Enviada
    # no formato publicado, a recusa seria defeito.
    _Rule(
        "POST /api/v1/runs",
        _BAD_REQUEST,
        "IDEMPOTENCY_KEY_INVALID",
        lambda rejection: not rejection.has_header("Idempotency-Key"),
    ),
    # Uploads de 1 a `max_inputs` da versão, exceto com `validate_only` (depende da receita e da
    # query), e as regras cruzadas dos parâmetros (`name_prefix` só com `indexed`, valor do filtro
    # conforme o operador, colunas repetidas), que os validadores do catálogo aplicam.
    _Rule("POST /api/v1/runs", _UNPROCESSABLE, "VALIDATION_FAILED", _only_run_domain_errors),
    # Os ids gerados não são uploads prontos da conta; existência não é assunto de schema.
    _Rule("POST /api/v1/runs", _UNPROCESSABLE, "INPUT_NOT_AVAILABLE", lambda _rejection: True),
    # O cursor é opaco e assinado com HMAC: um texto gerado ao acaso nunca é válido.
    _Rule(
        "GET /api/v1/runs",
        _BAD_REQUEST,
        "BAD_REQUEST",
        lambda rejection: "cursor" in rejection.query,
    ),
    # A soma dos tamanhos do lote (512 MiB) não é expressável por item.
    _Rule(
        "POST /api/v1/uploads",
        _UNPROCESSABLE,
        "VALIDATION_FAILED",
        _only_errors(("body.items", "invalid")),
    ),
    # O conteúdo tem de ter o tamanho declarado na intenção, que a spec do PUT não conhece; acima de
    # `MAX_FILE_BYTES` (só vídeo), também a assinatura de MP4, MOV ou WebM, que bytes gerados
    # ao acaso não têm.
    _Rule(
        "PUT /api/v1/uploads/{upload_id}/content",
        _UNPROCESSABLE,
        "VALIDATION_FAILED",
        _only_errors(("body", "size_mismatch"), ("body", "signature_mismatch")),
    ),
    _Rule(
        "PUT /api/v1/uploads/{upload_id}/content",
        _CONTENT_TOO_LARGE,
        "BODY_TOO_LARGE",
        lambda _rejection: True,
    ),
    # Presets: o nome não aceita controles nem formato invisível, e os parâmetros seguem as mesmas
    # regras cruzadas do catálogo que `POST /runs`.
    _Rule("POST /api/v1/presets", _UNPROCESSABLE, "VALIDATION_FAILED", _only_preset_domain_errors),
    _Rule(
        "PUT /api/v1/presets/{preset_id}",
        _UNPROCESSABLE,
        "VALIDATION_FAILED",
        _only_preset_domain_errors,
    ),
    # A revisão no `If-Match` segue o formato, mas não é a atual: o estado do recurso, não o
    # schema, decide (1.6: obsoleto → 412).
    _Rule(
        "PUT /api/v1/presets/{preset_id}",
        _PRECONDITION_FAILED,
        "PRECONDITION_FAILED",
        lambda rejection: rejection.has_header("If-Match"),
    ),
    _Rule(
        "DELETE /api/v1/presets/{preset_id}",
        _PRECONDITION_FAILED,
        "PRECONDITION_FAILED",
        lambda rejection: rejection.has_header("If-Match"),
    ),
    _Rule(
        "POST /api/v1/presets/{preset_id}/runs",
        _PRECONDITION_FAILED,
        "PRECONDITION_FAILED",
        lambda rejection: rejection.has_header("If-Match"),
    ),
    # Execução a partir de preset: os mesmos limites de entradas e a mesma existência de uploads
    # de `POST /runs`.
    _Rule(
        "POST /api/v1/presets/{preset_id}/runs",
        _UNPROCESSABLE,
        "VALIDATION_FAILED",
        _only_preset_run_domain_errors,
    ),
    _Rule(
        "POST /api/v1/presets/{preset_id}/runs",
        _UNPROCESSABLE,
        "INPUT_NOT_AVAILABLE",
        lambda _rejection: True,
    ),
    # Nos testes com estado, o upload já falhou (conteúdo de tamanho errado) ou foi excluído.
    _Rule("PUT /api/v1/uploads/{upload_id}/content", _GONE, "GONE", lambda _rejection: True),
    # Webhooks: política anti-SSRF/URL HTTPS na porta 443, limites/replay de idempotência, patch
    # vazio (nem `enabled` nem `events`) e ping de teste em endpoint pausado dependem do domínio ou
    # do estado do recurso.
    _Rule(
        "POST /api/v1/webhooks",
        _UNPROCESSABLE,
        "VALIDATION_FAILED",
        _only_errors(("body.url", _DOMAIN_ERROR)),
    ),
    _Rule("POST /api/v1/webhooks", _CONFLICT, "STATE_CONFLICT", lambda _rejection: True),
    _Rule(
        "PATCH /api/v1/webhooks/{webhook_id}",
        _UNPROCESSABLE,
        "VALIDATION_FAILED",
        _is_empty_webhook_patch,
    ),
    _Rule(
        "POST /api/v1/webhooks/{webhook_id}/test",
        _CONFLICT,
        "STATE_CONFLICT",
        lambda _rejection: True,
    ),
)


def is_expected_rejection(rejection: Rejection) -> bool:
    if rejection.problem is None:
        return False
    code = rejection.problem.get("code")
    return any(
        rule.operation in {rejection.operation, _ANY_OPERATION}
        and rule.status == rejection.status
        and rule.code == code
        and rule.applies(rejection)
        for rule in _RULES
    )


def is_expected_missing_header(
    operation: str, header: str, status: int, problem: Mapping[str, Any] | None
) -> bool:
    """`If-Match` ausente nos presets é 428 (1.6, RFC 6585); o check espera 400 ou 422."""
    return (
        operation in _PRESET_WITH_IF_MATCH
        and header.lower() == _IF_MATCH
        and status == _PRECONDITION_REQUIRED
        and problem is not None
        and problem.get("code") == "PRECONDITION_REQUIRED"
    )


def is_expected_oversized_command(
    status: int, problem: Mapping[str, Any] | None, body: Any
) -> bool:
    """Comando acima do teto de bytes é recusado com 413 antes da validação do schema.

    Vale também para o check `negative_data_rejection`, que só espera 4xx de validação: o coverage
    do Schemathesis manda lista acima do `maxItems` com textos longos, o corpo passa dos 64 KiB e
    a resposta é o 413 que a spec publica. Só vale se o corpo enviado realmente passa do teto.
    """
    return (
        status == _CONTENT_TOO_LARGE
        and problem is not None
        and problem.get("code") == "BODY_TOO_LARGE"
        and _exceeds_command_limit(body)
    )


def is_expected_read_after_delete(
    operation: str, status: int, body: Mapping[str, Any] | None
) -> bool:
    """Upload excluído continua legível pelo dono, com `availability: deleted` (1.6).

    O check `use_after_free` espera 404 depois do DELETE; aqui a exclusão é adiada (ADR 007) e o
    estado é justamente o que o GET informa. Excluído que voltasse como disponível seria defeito.
    """
    return (
        operation == _GET_UPLOAD
        and status == _OK
        and body is not None
        and body.get("availability") == "deleted"
    )


def normalize_integral_floats(body: Any) -> Any:
    """`17478.0` → `17478`, em qualquer nível do JSON.

    Para o JSON Schema, `17478.0` é `integer`; o Pydantic em modo estrito (`json_command`) o
    recusa de propósito, e clientes reais (`JSON.stringify`) nunca o escrevem. Normalizar o corpo
    gerado mantém o caso de teste útil em vez de recusá-lo pela notação do número.
    """
    if isinstance(body, dict):
        return {key: normalize_integral_floats(value) for key, value in body.items()}
    if isinstance(body, list):
        return [normalize_integral_floats(item) for item in body]
    if isinstance(body, float) and body.is_integer():
        return int(body)
    return body
