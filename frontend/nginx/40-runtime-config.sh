#!/bin/sh
# Runs at container start (nginx image runs /docker-entrypoint.d/*.sh).
# Writes /config.js from environment variables, so the same image works for
# any environment. Values are checked first: they end up inside JavaScript.
set -eu

check() {
  # $1 = name, $2 = value, $3 = allowed characters (grep -E class)
  if ! printf '%s' "$2" | grep -Eq "^[$3]*$"; then
    echo "40-runtime-config: $1 has characters that aren't allowed" >&2
    exit 1
  fi
}
check API_URL "$API_URL" 'A-Za-z0-9:/._-'
check GOOGLE_CLIENT_ID "$GOOGLE_CLIENT_ID" 'A-Za-z0-9._-'

HTML_DIR="${HTML_DIR:-/usr/share/nginx/html}"   # overridable for local tests
cat > "$HTML_DIR/config.js" <<JS
window.__MEMOORY_CONFIG__ = { apiUrl: "${API_URL}", googleClientId: "${GOOGLE_CLIENT_ID}" };
JS
echo "40-runtime-config: wrote config.js (API_URL=${API_URL})"
