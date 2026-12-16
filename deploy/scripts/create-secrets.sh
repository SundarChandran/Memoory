#!/usr/bin/env bash
# Creates the "memoory-secrets" Secret in the cluster. Run once, on the VM.
#
#   ./deploy/scripts/create-secrets.sh                  # first time
#   ./deploy/scripts/create-secrets.sh --update-api-key # replace only the Anthropic key
#
# Passwords are generated here and stored only in the cluster: never in Git,
# never on screen. The Anthropic key is typed in (hidden).
#
# It refuses to overwrite an existing Secret: a new Postgres password would no
# longer match the one the database was created with.
set -euo pipefail

NS=memoory
NAME=memoory-secrets

read_api_key() {
  local key
  read -rsp "Anthropic API key (input hidden): " key
  echo >&2
  # Keys are letters, digits, "-" and "_"; anything else is a paste mistake.
  if [[ ! "$key" =~ ^[A-Za-z0-9_-]{20,}$ ]]; then
    echo "That doesn't look like an API key." >&2
    exit 1
  fi
  printf '%s' "$key"
}

if [[ "${1:-}" == "--update-api-key" ]]; then
  key="$(read_api_key)"
  # Via a private temp file, so the key never appears in command-line arguments.
  umask 077
  patch="$(mktemp)"
  trap 'rm -f "$patch"' EXIT
  printf '{"stringData":{"ANTHROPIC_API_KEY":"%s"}}' "$key" > "$patch"
  kubectl -n "$NS" patch secret "$NAME" --type merge --patch-file "$patch"
  # Pods read env vars only at start.
  kubectl -n "$NS" rollout restart deployment/backend
  echo "API key updated; backend restarting."
  exit 0
fi

if kubectl -n "$NS" get secret "$NAME" >/dev/null 2>&1; then
  echo "Secret $NAME already exists; not touching it." >&2
  echo "To change only the API key: $0 --update-api-key" >&2
  exit 1
fi

kubectl get namespace "$NS" >/dev/null 2>&1 || kubectl create namespace "$NS"

api_key="$(read_api_key)"
# Hex: safe inside a URL (DATABASE_URL) with no escaping.
pg_password="$(openssl rand -hex 24)"
s3_secret="$(openssl rand -hex 24)"
jwt_secret="$(openssl rand -hex 48)"

# Through a private temp file, not command-line arguments (those show in `ps`).
umask 077
tmp="$(mktemp)"
trap 'rm -f "$tmp"' EXIT
cat > "$tmp" <<VALUES
POSTGRES_PASSWORD=${pg_password}
DATABASE_URL=postgresql+psycopg://memoory:${pg_password}@postgres:5432/memoory
S3_SECRET_KEY=${s3_secret}
JWT_SECRET=${jwt_secret}
ANTHROPIC_API_KEY=${api_key}
VALUES

kubectl -n "$NS" create secret generic "$NAME" --from-env-file="$tmp"
echo "Created secret $NAME with keys: POSTGRES_PASSWORD DATABASE_URL S3_SECRET_KEY JWT_SECRET ANTHROPIC_API_KEY"
