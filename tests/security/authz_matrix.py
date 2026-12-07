"""Matriz de autorização: toda rota da API, com a política de acesso de cada uma (1.6 e 3.6).

Negar por padrão: toda rota exige credencial, salvo as marcadas `PUBLIC`, que formam a allowlist
explícita. `test_authz_matrix.py` enumera as rotas registradas no app e exige igualdade com as
entradas: rota nova sem entrada reprova a suíte, e entrada sem rota também.
"""

import re
from dataclasses import dataclass
from enum import Enum, auto
from uuid import uuid4

from goblinshift.identity import Scope

# Casa também `{run_id:uuid}`, `{file_path:path}`, `{runId}` e `{upload_id2}`; `path_params` falha
# fechado se sobrar `{` sem casar, para nenhuma rota escapar da fitness por causa do formato.
PATH_PARAM = re.compile(r"\{(?P<name>[^}:]+)(?::[^}]*)?\}")


def path_params(path: str) -> list[str]:
    names = [match["name"] for match in PATH_PARAM.finditer(path)]
    if path.count("{") != len(names):
        raise ValueError(f"parâmetro de caminho fora do formato em {path}")
    return names


def id_params(path: str) -> list[str]:
    """Parâmetros do caminho que identificam um recurso (os que não têm valor nomeado na rota)."""
    named = NAMED_PATH_VALUES.get(path, {})
    return [name for name in path_params(path) if name not in named]


def fill_path(path: str, resource_id: str | None = None) -> str:
    """Caminho concreto: valor nomeado da rota, senão `resource_id`, senão um UUID novo."""
    named = NAMED_PATH_VALUES.get(path, {})
    path_params(path)
    return PATH_PARAM.sub(
        lambda match: named.get(match["name"]) or resource_id or str(uuid4()), path
    )


class Policy(Enum):
    # Allowlist: responde sem credencial.
    PUBLIC = auto()
    # Sem credencial, mas a mutação exige o par CSRF (cookie e header) da própria origem.
    CSRF_ONLY = auto()
    # Sessão ou qualquer chave válida, sem escopo específico.
    ANY_CREDENTIAL = auto()
    # Sessão (que tem todos os escopos) ou chave com o escopo da regra.
    SCOPE = auto()
    # Só sessão web; chave → 403 FORBIDDEN.
    SESSION = auto()
    # Sessão com login no provedor há no máximo 10 min; antiga → 401 REAUTH_REQUIRED.
    RECENT_SESSION = auto()


@dataclass(frozen=True)
class Rule:
    policy: Policy
    scope: Scope | None = None
    # Parâmetro do caminho que identifica um recurso com dono: outra conta recebe 404.
    resource_param: str | None = None
    # Escopos exigidos além de `scope`; faltar qualquer um deles também é 403.
    also_requires: frozenset[Scope] = frozenset()

    def __post_init__(self) -> None:
        if (self.policy is Policy.SCOPE) != (self.scope is not None):
            raise ValueError("escopo existe só, e sempre, na política SCOPE")

    @property
    def required_scopes(self) -> frozenset[Scope]:
        return self.also_requires | ({self.scope} if self.scope is not None else set())


def _scope(scope: Scope, resource_param: str | None = None) -> Rule:
    return Rule(Policy.SCOPE, scope=scope, resource_param=resource_param)


API = "/api/v1"

# Parâmetros de caminho que não são ids, por rota: um valor da allowlist da própria rota. Todo
# outro parâmetro identifica um recurso com dono e precisa ser o `resource_param` da regra.
NAMED_PATH_VALUES: dict[str, dict[str, str]] = {
    "/docs/assets/{name}": {"name": "swagger-init.js"},
    "/auth/login/{provider}": {"provider": "google"},
    "/auth/callback/{provider}": {"provider": "google"},
    f"{API}/catalog/{{recipe_id}}/versions/{{version}}": {
        "recipe_id": "csv-janitor",
        "version": "1",
    },
}

MATRIX: dict[tuple[str, str], Rule] = {
    # Infraestrutura e documentação (Swagger UI servido da própria origem: test_api_docs.py).
    ("GET", "/livez"): Rule(Policy.PUBLIC),
    ("GET", "/readyz"): Rule(Policy.PUBLIC),
    ("GET", "/docs"): Rule(Policy.PUBLIC),
    ("GET", "/docs/assets/{name}"): Rule(Policy.PUBLIC),
    ("GET", "/openapi.json"): Rule(Policy.PUBLIC),
    # Estado do serviço (D9 do plano de paridade): só níveis, para quando o login falha.
    ("GET", f"{API}/status"): Rule(Policy.PUBLIC),
    # Login (Frente A): o estado do login protege o callback, não uma credencial.
    ("GET", "/auth/login/{provider}"): Rule(Policy.PUBLIC),
    ("GET", "/auth/callback/{provider}"): Rule(Policy.PUBLIC),
    # Sem sessão válida também responde 204, o estado final é o mesmo (Frente B), mas só com o
    # par CSRF: outro site não manda o navegador apagar os dados da origem.
    ("POST", "/auth/logout"): Rule(Policy.CSRF_ONLY),
    ("POST", "/auth/logout-all"): Rule(Policy.SESSION),
    # Conta.
    ("GET", f"{API}/me"): Rule(Policy.ANY_CREDENTIAL),
    ("DELETE", f"{API}/me"): Rule(Policy.RECENT_SESSION),
    # A exportação leva o histórico da conta: o mesmo cuidado da exclusão.
    ("GET", f"{API}/me/export"): Rule(Policy.RECENT_SESSION),
    # O aceite dos termos é um ato da pessoa no navegador (ADR 029).
    ("POST", f"{API}/me/terms/accept"): Rule(Policy.SESSION),
    ("POST", f"{API}/me/terms:accept"): Rule(Policy.SESSION),
    ("POST", f"{API}/telemetry/client"): Rule(Policy.SESSION),
    # Chaves pela sessão.
    ("GET", f"{API}/api-keys"): Rule(Policy.SESSION),
    ("POST", f"{API}/api-keys"): Rule(Policy.RECENT_SESSION),
    ("DELETE", f"{API}/api-keys/{{key_id}}"): Rule(Policy.SESSION, resource_param="key_id"),
    # Webhooks pela sessão (ADR 076).
    ("GET", f"{API}/webhooks"): Rule(Policy.SESSION),
    ("POST", f"{API}/webhooks"): Rule(Policy.RECENT_SESSION),
    ("PATCH", f"{API}/webhooks/{{webhook_id}}"): Rule(Policy.SESSION, resource_param="webhook_id"),
    ("DELETE", f"{API}/webhooks/{{webhook_id}}"): Rule(Policy.SESSION, resource_param="webhook_id"),
    ("POST", f"{API}/webhooks/{{webhook_id}}/rotate-secret"): Rule(
        Policy.RECENT_SESSION, resource_param="webhook_id"
    ),
    ("POST", f"{API}/webhooks/{{webhook_id}}/test"): Rule(
        Policy.SESSION, resource_param="webhook_id"
    ),
    ("GET", f"{API}/webhooks/{{webhook_id}}/deliveries"): Rule(
        Policy.SESSION, resource_param="webhook_id"
    ),
    # Catálogo de receitas.
    ("GET", f"{API}/catalog"): Rule(Policy.ANY_CREDENTIAL),
    ("GET", f"{API}/catalog/{{recipe_id}}/versions/{{version}}"): Rule(Policy.ANY_CREDENTIAL),
    # Arquivos.
    ("POST", f"{API}/uploads"): _scope(Scope.FILES_WRITE),
    ("PUT", f"{API}/uploads/{{upload_id}}/content"): _scope(Scope.FILES_WRITE, "upload_id"),
    ("GET", f"{API}/uploads/{{upload_id}}"): _scope(Scope.FILES_READ, "upload_id"),
    ("DELETE", f"{API}/uploads/{{upload_id}}"): _scope(Scope.FILES_WRITE, "upload_id"),
    ("GET", f"{API}/artifacts/{{artifact_id}}"): _scope(Scope.FILES_READ, "artifact_id"),
    ("GET", f"{API}/artifacts/{{artifact_id}}/download"): _scope(Scope.FILES_READ, "artifact_id"),
    ("GET", f"{API}/artifacts/{{artifact_id}}/preview"): _scope(Scope.FILES_READ, "artifact_id"),
    ("GET", f"{API}/artifacts/{{artifact_id}}/source-preview"): _scope(
        Scope.FILES_READ, "artifact_id"
    ),
    ("POST", f"{API}/artifacts/{{artifact_id}}/reuse"): Rule(
        Policy.SCOPE,
        scope=Scope.FILES_READ,
        resource_param="artifact_id",
        also_requires=frozenset({Scope.FILES_WRITE}),
    ),
    # Presets.
    ("GET", f"{API}/presets"): _scope(Scope.PRESETS_READ),
    ("POST", f"{API}/presets"): _scope(Scope.PRESETS_WRITE),
    ("GET", f"{API}/presets/{{preset_id}}"): _scope(Scope.PRESETS_READ, "preset_id"),
    ("PUT", f"{API}/presets/{{preset_id}}"): _scope(Scope.PRESETS_WRITE, "preset_id"),
    ("DELETE", f"{API}/presets/{{preset_id}}"): _scope(Scope.PRESETS_WRITE, "preset_id"),
    ("POST", f"{API}/presets/{{preset_id}}/runs"): Rule(
        Policy.SCOPE,
        scope=Scope.RUNS_WRITE,
        resource_param="preset_id",
        also_requires=frozenset({Scope.PRESETS_READ}),
    ),
    # Execuções.
    ("POST", f"{API}/runs"): _scope(Scope.RUNS_WRITE),
    ("GET", f"{API}/runs"): _scope(Scope.RUNS_READ),
    ("GET", f"{API}/runs/{{run_id}}"): _scope(Scope.RUNS_READ, "run_id"),
    ("GET", f"{API}/runs/{{run_id}}/results"): _scope(Scope.RUNS_READ, "run_id"),
    ("POST", f"{API}/runs/{{run_id}}/cancel"): _scope(Scope.RUNS_WRITE, "run_id"),
    ("DELETE", f"{API}/runs/{{run_id}}/artifacts"): _scope(Scope.FILES_WRITE, "run_id"),
}


def entries(*policies: Policy) -> list[tuple[str, str, Rule]]:
    """Entradas das políticas pedidas (todas, sem argumento), em ordem estável."""
    return [
        (method, path, rule)
        for (method, path), rule in sorted(MATRIX.items())
        if not policies or rule.policy in policies
    ]
