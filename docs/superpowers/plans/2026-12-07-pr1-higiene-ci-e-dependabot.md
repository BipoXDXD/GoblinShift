# PR 1 — Higiene de Dependências, Build SPA Multi-Arch & Release Gate

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Zerar os 2 alertas Dependabot abertos (`#6` `minimatch` em `web` e `#7` `glob` em `tools/spectral`), eliminar emulação QEMU `arm64` no estágio Node de `docker/web.Dockerfile` e adicionar retry transitório na GitHub API em `deploy/coolify/release/gate.py`.

**Architecture:** Três frentes totalmente independentes (lockfiles npm, Dockerfile multi-arch + contrato pytest, e cliente HTTP do release gate + `unittest`), permitindo implementação em paralelo e revisão independente com rollback trivial.

**Tech Stack:** npm 12 / Node 24.22.3 (`web`, `tools/spectral`), Spectral OWASP, Docker BuildKit (`$BUILDPLATFORM`), Python 3.12 (`http.client`, `unittest`, `pytest`).

**Spec:** `docs/superpowers/specs/2026-12-07-higiene-ci-vitrine-v3-e-onboarding-design.md`

## Global Constraints

- Preservar `web/vendor/picomatch-4.0.7-backport4.tgz` e passar `python3 scripts/picomatch_backport.py verify .` sem alterar a política de supply-chain.
- Rodar operações npm com Node `24.22.3` (`npm 12`) e `--ignore-scripts` (nunca executar lifecycle scripts de pacotes).
- Manter estágio final `nginx` de `docker/web.Dockerfile` sem `--platform=$BUILDPLATFORM` e com digest SHA-256 fixado.
- Retry em `gate.py` apenas para `{429, 500, 502, 503, 504}` e `http.client.HTTPException`/`OSError`, máximo 3 tentativas, backoff curto limitado, nunca vazar `GH_TOKEN` nem mascarar `4xx` ou falhas de `validate(...)`.
- Nunca usar `git add -A`/`.` nem `--no-verify`; commitar apenas arquivos do escopo.

## Review Focus

- `tools/spectral` com `glob >= 14.0.6` pode quebrar silenciosamente o carregamento do ruleset caso `@rollup/plugin-commonjs` chame API removida do `glob@7` → provar em runtime com `./scripts/openapi-owasp.sh` em spec válida (`exit 0`) e spec com violação OWASP sintética (`exit != 0`).
- `web/package-lock.json` pode perder campos `"libc"` ou reescrever `picomatch` ao rodar `npm install` → validar `git diff --stat`, `python3 scripts/picomatch_backport.py verify .` e ausência de `minimatch` `>=7 <11.0.10`.
- `docker/web.Dockerfile` com `--platform=$BUILDPLATFORM` precisa passar `tests/test_nginx_spa.py` e `tests/test_web_image_build_context.py` sem quebrar parsing de `FROM`.
- `gate.py` recebendo `429` com `Retry-After` gigante (ex.: `3600`) ou inválido (`"abc"`) não pode travar o release → limitar teto do `Retry-After` (ex.: `<= 10s`) e fazer fallback seguro para o backoff padrão.
- `gate.py` falhando na última tentativa precisa fechar sempre a conexão (`finally: connection.close()`) e levantar `ValueError` sem expor o valor de `GH_TOKEN`.

---

### Task 1: Zerar Dependabot `#6` (`minimatch >= 11.0.10` em `web`) e `#7` (`glob >= 14.0.6` em `tools/spectral`)

**Files:**
- Modify: `web/package.json:88-97`
- Modify: `web/package-lock.json`
- Modify: `tools/spectral/package.json`
- Modify: `tools/spectral/package-lock.json`

**Interfaces:**
- Consumes: `scripts/picomatch_backport.py`, `scripts/openapi-owasp.sh`
- Produces: lockfiles atualizados com zero resoluções vulneráveis de `minimatch` (`11.0.0..11.0.9`) e `glob` (`<14.0.6`).

- [ ] **Step 1: Atualizar `web/package.json` overrides para `minimatch >= 11.0.10`**

Ajustar `overrides` em `web/package.json` substituindo `"minimatch@>=7 <11": "^11.0.7"` por `"minimatch@>=7 <12": "^11.0.10"` (mantendo `minimatch@3.x` e `5.x` onde exigidos fora da faixa `>=7`, ou verificando que nenhuma versão `<11.0.10` da família vulnerável permaneça). Regenerar `web/package-lock.json` via `npm --prefix web install --package-lock-only --ignore-scripts` com Node `v24.22.3` / `npm 12`.

- [ ] **Step 2: Verificar `web` lockfile, `picomatch` e build**

Run:
```bash
python3 -c 'import json; p=json.load(open("web/package-lock.json"))["packages"]; print([(k,v["version"]) for k,v in p.items() if k.endswith("/minimatch")])'
python3 scripts/picomatch_backport.py verify .
npm --prefix web ci --ignore-scripts
npm --prefix web run typecheck && npm --prefix web run lint && npm --prefix web run build
```
Expected: todas as entradas `minimatch` `11.x` em `>= 11.0.10` (zero `11.0.8`/`11.0.9`), `picomatch_backport.py verify` OK, `typecheck`/`lint`/`build` verdes.

- [ ] **Step 3: Atualizar `tools/spectral/package.json` e `tools/spectral/package-lock.json` para `glob >= 14.0.6`**

Adicionar `"overrides": { "glob": "^14.0.6" }` (ou atualizar `@stoplight/spectral-cli` se versão mais recente já remover `glob@7`) em `tools/spectral/package.json` e regenerar `tools/spectral/package-lock.json` com `npm --prefix tools/spectral install --package-lock-only --ignore-scripts`.

- [ ] **Step 4: Validar `tools/spectral` em runtime (positivo + negativo controlado)**

Run:
```bash
python3 -c 'import json; p=json.load(open("tools/spectral/package-lock.json"))["packages"]; print([(k,v["version"]) for k,v in p.items() if k.endswith("/glob")])'
npm --prefix tools/spectral ci --ignore-scripts
./scripts/openapi-owasp.sh web/openapi/openapi.json
```
E rodar um teste negativo efêmero com spec temporária sem `security` / `servers: ["http://..."]` em `/tmp` (removendo depois) confirmando que `./scripts/openapi-owasp.sh` retorna código `!= 0` com diagnósticos OWASP reais.
Expected: `glob` resolvido em `>= 14.0.6`, spec do repo sai com `0`, spec violadora falha com erro OWASP real.

- [ ] **Step 5: Commit atômico da Task 1**

```bash
git add web/package.json web/package-lock.json tools/spectral/package.json tools/spectral/package-lock.json
git commit -m "chore(deps): resolve alertas Dependabot glob e minimatch"
```

---

### Task 2: Eliminar Emulação QEMU `arm64` no Build da SPA (`docker/web.Dockerfile`)

**Files:**
- Modify: `docker/web.Dockerfile:1-16`
- Modify: `tests/test_nginx_spa.py:122-127`
- Test: `tests/test_nginx_spa.py`, `tests/test_web_image_build_context.py`

**Interfaces:**
- Consumes: digest fixado de `node:26.13.1-trixie-slim@sha256:...`
- Produces: estágio `build` nativo no host runner (`--platform=$BUILDPLATFORM`) com saída estática `/web/dist/` copiada para o estágio final `nginx` multi-arch.

- [ ] **Step 1: Atualizar o teste de contrato primeiro (TDD — RED)**

Em `tests/test_nginx_spa.py::test_estagio_node_do_build_e_fixado_por_digest`, atualizar o regex para:
```python
r"^FROM --platform=\$BUILDPLATFORM node:26\.\d+\.\d+-trixie-slim@sha256:[0-9a-f]{64} AS build$"
```

- [ ] **Step 2: Rodar o teste e confirmar falha esperada**

Run: `uv run pytest tests/test_nginx_spa.py -k test_estagio_node_do_build_e_fixado_por_digest -v`
Expected: FAIL (linha atual não possui `--platform=$BUILDPLATFORM`).

- [ ] **Step 3: Atualizar linha 5 de `docker/web.Dockerfile`**

Alterar `FROM node:26.13.1-trixie-slim@sha256:... AS build` para `FROM --platform=$BUILDPLATFORM node:26.13.1-trixie-slim@sha256:... AS build`, mantendo o digest idêntico e o `FROM nginx:...` inalterado.

- [ ] **Step 4: Rodar os testes de contrato de imagem web**

Run: `uv run pytest tests/test_nginx_spa.py tests/test_web_image_build_context.py -k "not integracao" -v`
Expected: PASS (0 skips).

- [ ] **Step 5: Commit atômico da Task 2**

```bash
git add docker/web.Dockerfile tests/test_nginx_spa.py
git commit -m "ci(web): compila SPA no BUILDPLATFORM sem emulação QEMU arm64"
```

---

### Task 3: Retry Transitório com Backoff Curto em `deploy/coolify/release/gate.py`

**Files:**
- Modify: `deploy/coolify/release/gate.py:84-103`
- Modify: `deploy/coolify/release/test_gate.py`

**Interfaces:**
- Consumes: `http.client.HTTPSConnection`, `time.sleep`, `os.environ["GH_TOKEN"]`
- Produces: constantes `API_MAX_ATTEMPTS = 3`, `API_RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})`, `API_RETRY_BASE_SECONDS = 1.0`, `API_MAX_RETRY_AFTER_SECONDS = 10.0` e função `api(path: Any) -> Any` com retry apenas em falhas transitórias.

- [ ] **Step 1: Escrever os testes unitários em `deploy/coolify/release/test_gate.py` (TDD — RED)**

Adicionar classe `GateApiRetryTests(unittest.TestCase)` cobrindo:
1. `test_api_retries_transient_502_then_succeeds`: primeira resposta `502`, segunda `200` com JSON válido → retorna JSON e chama `sleep(1.0)` uma vez.
2. `test_api_retries_connection_timeout_then_succeeds`: primeira chamada levanta `TimeoutError` (ou `http.client.RemoteDisconnected`), segunda retorna `200` → retorna JSON.
3. `test_api_respects_capped_retry_after_on_429`: resposta `429` com `Retry-After: 999` → dorme no máximo `10.0` s e faz retry; `Retry-After: invalid` cai no backoff exponencial padrão.
4. `test_api_raises_after_max_attempts_on_persistent_502_without_token_leak`: 3 respostas `502` → levanta `ValueError` citando status `502` e nunca contendo `GH_TOKEN`.
5. `test_api_does_not_retry_non_transient_4xx`: resposta `403` ou `404` → falha imediatamente sem chamar `sleep` e com apenas 1 chamada HTTP.

- [ ] **Step 2: Rodar `unittest` e confirmar falha esperada**

Run: `python3 -m unittest discover -s deploy/coolify/release -p "test_gate.py" -v`
Expected: FAIL nos novos testes de retry.

- [ ] **Step 3: Implementar retry transitório em `deploy/coolify/release/gate.py`**

Atualizar `api(path: Any) -> Any` com helper `_retry_delay(attempt: int, retry_after: str | None) -> float` garantindo:
- `connection.close()` sempre no `finally` de cada tentativa;
- retry até `API_MAX_ATTEMPTS` (`3`) em `response.status in API_RETRY_STATUSES` ou `(http.client.HTTPException, OSError)`;
- falha imediata em qualquer outro status `!= 200` com `ValueError(f"GitHub gate API request failed (HTTP {response.status})")`;
- erro final após esgotar tentativas de rede sem incluir segredos.

- [ ] **Step 4: Rodar toda a suíte `deploy/coolify/release` e testes de segurança de workflow**

Run:
```bash
python3 -m unittest discover -s deploy/coolify/release -v
uv run pytest tests/test_security_workflows.py tests/test_ci_deploy_workflow.py -v
```
Expected: PASS (0 skips).

- [ ] **Step 5: Commit atômico da Task 3**

```bash
git add deploy/coolify/release/gate.py deploy/coolify/release/test_gate.py
git commit -m "fix(release-gate): adiciona retry curto para erros 5xx e rede transitórios"
```
