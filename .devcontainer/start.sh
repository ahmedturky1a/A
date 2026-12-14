#!/usr/bin/env bash
# Runs every time the codespace starts: starts the server, opens a public address for it and publishes
# that address to the branch "ccs-server" of this repository, where the app finds it by itself.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
RUN=/tmp/ccs; mkdir -p "$RUN"
DATA="$HOME/ccs-data"; mkdir -p "$DATA"
pkill -f "cloudflared tunnel" 2>/dev/null; pkill -f "uvicorn app.main:app" 2>/dev/null; sleep 1

# 1. Public address (changes on every start).
: > "$RUN/tunnel.log"
setsid nohup "$HOME/.local/bin/cloudflared" tunnel --no-autoupdate --url http://127.0.0.1:8000 \
  > "$RUN/tunnel.log" 2>&1 < /dev/null &
URL=""
for _ in $(seq 1 90); do
  URL=$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' "$RUN/tunnel.log" | head -1)
  [ -n "$URL" ] && break; sleep 1
done
[ -z "$URL" ] && echo "Could not open a public address; see $RUN/tunnel.log" >&2

# 2. The server. The JWT secret is made once and kept in the codespace, never in the repository.
[ -f "$DATA/jwt_secret" ] || head -c 48 /dev/urandom | base64 | tr -d '\n/+=' > "$DATA/jwt_secret"
export CCS_ENV=development CCS_JOB_EXECUTOR=inline CCS_AUTO_CREATE_TABLES=false \
  CCS_JWT_SECRET="$(cat "$DATA/jwt_secret")" \
  CCS_DATABASE_URL="sqlite:///$DATA/db.sqlite" CCS_LOCAL_STORAGE_ROOT="$DATA/store" CCS_WORK_DIR="$DATA/work" \
  CCS_PUBLIC_BASE_URL="${URL:-http://127.0.0.1:8000}" \
  CCS_PIPER_BIN="$HOME/piper/bin/piper" CCS_PIPER_VOICES_DIR="$HOME/piper/voices" CCS_HYPERFRAMES_ENABLED=false
cd "$ROOT/backend"
"$HOME/ccs-venv/bin/alembic" upgrade head > "$RUN/migrate.log" 2>&1
setsid nohup "$HOME/ccs-venv/bin/uvicorn" app.main:app --host 127.0.0.1 --port 8000 --proxy-headers \
  --forwarded-allow-ips '*' > "$RUN/server.log" 2>&1 < /dev/null &
for _ in $(seq 1 60); do curl -fs http://127.0.0.1:8000/health > /dev/null && break; sleep 1; done

# 3. Tell the app where the server is.
if [ -n "$URL" ] && [ -n "${GITHUB_TOKEN:-}" ] && [ -n "${GITHUB_REPOSITORY:-}" ]; then
  T=$(mktemp -d); (
    cd "$T" && git init -q && git checkout -q -b ccs-server
    printf '{"url": "%s", "updated": "%s"}\n' "$URL" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > server.json
    git add server.json && git -c user.name="Creative Studio server" -c user.email="server@users.noreply.github.com" \
      commit -qm "Server address" \
    && git push -qf "https://x-access-token:${GITHUB_TOKEN}@github.com/${GITHUB_REPOSITORY}.git" ccs-server \
    && echo published > "$RUN/published"
  ) > "$RUN/publish.log" 2>&1; rm -rf "$T"
fi

{
  echo "================================================================"
  echo " Claude Creative Studio server is running"
  echo " Address for the app:  ${URL:-(not available, see $RUN/tunnel.log)}"
  [ -f "$RUN/published" ] && echo " The app finds this address by itself (tap 'Find my server')."
  echo " Keep this tab open while you use the app."
  echo "================================================================"
} | tee "$RUN/banner.txt"
