#!/usr/bin/env bash
# Lint OWASP da spec OpenAPI com Spectral (#442).
#
# Uso: scripts/openapi-owasp.sh [SPEC]
#
# Executa `@stoplight/spectral-cli` com o ruleset `tools/spectral/.spectral.yaml` e falha em
# diagnósticos de severidade `error` (`--fail-severity=error`).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RULESET="${REPO_ROOT}/tools/spectral/.spectral.yaml"
SPECTRAL_BIN="${SPECTRAL_BIN:-${REPO_ROOT}/tools/spectral/node_modules/.bin/spectral}"

if [[ $# -gt 1 ]]; then
  echo "uso: $0 [SPEC]" >&2
  exit 2
fi

spec="${1:-${REPO_ROOT}/web/openapi/openapi.json}"

if [[ ! -f "$spec" ]]; then
  echo "arquivo não encontrado: $spec" >&2
  exit 2
fi

if [[ ! -f "$RULESET" ]]; then
  echo "ruleset não encontrado: $RULESET" >&2
  exit 2
fi

if [[ ! -x "$SPECTRAL_BIN" ]]; then
  echo "spectral não encontrado em $SPECTRAL_BIN; rode: npm --prefix tools/spectral ci --ignore-scripts" >&2
  exit 1
fi

exec "$SPECTRAL_BIN" lint --ruleset "$RULESET" --fail-severity=error "$spec"
