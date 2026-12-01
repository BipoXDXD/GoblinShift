#!/usr/bin/env bash
# Segredos da aplicação no lugar antes do deploy seguir (docs/GoblinShiftPlan.md; README,
# "Segredos do login"). Só o deploy/release.sh, morto, o chama: a publicação pelo Coolify não
# passa por aqui. Rodava antes do `migrate`: assim um segredo faltando parava o deploy sem mexer
# no banco, em vez de derrubar a API nova.
#
# - Confere primeiro todos os arquivos do operador, sem ler o conteúdo. Cursor e user.hash
#   precisam manter os valores anteriores, migrados pela Tarefa 27; nunca são gerados aqui.
# - Só depois gera, uma vez, CSRF, cookie de login e token OTLP em arquivo, ao lado do app.env
#   (#442, 34a); nunca troca um arquivo não vazio que já existe.
#
# Uso: deploy/app-secrets.sh <app.env>
set -euo pipefail

env_file="${1:?uso: app-secrets.sh <app.env>}"
secrets_dir=$(dirname "$env_file")

failed=0
for name in cursor_secret user_hash_secret google_client_secret github_client_secret; do
  file="$secrets_dir/$name"
  if [[ ! -s "$file" ]]; then
    echo "falta $file (ausente ou vazio): prepare o valor existente com read -rs (README, \"Segredos do login\", Tarefa 27)" >&2
    failed=1
  elif [[ ! -r "$file" || -z "$(find "$file" -perm -004)" ]]; then
    echo "a API não consegue ler $file: use modo 644 dentro do diretório 700 (chmod 644 $file)" >&2
    failed=1
  fi
done
[[ "$failed" -eq 0 ]] || exit "$failed"

# Modo 644 dentro do diretório 700, como o db_password: o container lê com o UID da aplicação.
for name in csrf_secret login_cookie_secret otlp_token; do
  file="$secrets_dir/$name"
  [[ -s "$file" ]] && continue
  key=$(openssl rand -hex 32)
  tmp=$(mktemp "$secrets_dir/.$name.XXXXXX")
  printf '%s' "$key" >"$tmp"
  chmod 644 "$tmp"
  mv -f "$tmp" "$file"
done
