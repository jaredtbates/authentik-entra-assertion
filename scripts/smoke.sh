#!/usr/bin/env bash
# Boot the real image (server, with a volume at /data as most deployments have) and check
# the plugin loaded: its migration ran, and its API and federation routes are mounted.
# Usage: scripts/smoke.sh [image]   (defaults to building the final stage locally)
set -euo pipefail

cd "$(dirname "$0")/.."
run_id="aea-smoke-$$"
network="$run_id"
image="${1:-}"
if [ -z "$image" ]; then
    image="authentik-entra-assertion:smoke"
    docker build --build-arg "AUTHENTIK_VERSION=$(cat AUTHENTIK_VERSION)" -t "$image" .
fi

cleanup() {
    docker logs "$run_id-server" >"${SMOKE_LOG:-/dev/null}" 2>&1 || true
    docker rm -f "$run_id-server" "$run_id-db" >/dev/null 2>&1 || true
    docker volume rm "$run_id-data" >/dev/null 2>&1 || true
    docker network rm "$network" >/dev/null 2>&1 || true
}
trap cleanup EXIT

docker network create "$network" >/dev/null
docker run -d --name "$run_id-db" --network "$network" \
    -e POSTGRES_USER=authentik -e POSTGRES_PASSWORD=authentik -e POSTGRES_DB=authentik \
    docker.io/library/postgres:18 >/dev/null
until docker exec "$run_id-db" pg_isready -U authentik >/dev/null 2>&1; do sleep 1; done

docker run -d --name "$run_id-server" --network "$network" \
    -v "$run_id-data:/data" \
    -e AUTHENTIK_POSTGRESQL__HOST="$run_id-db" \
    -e AUTHENTIK_POSTGRESQL__USER=authentik \
    -e AUTHENTIK_POSTGRESQL__PASSWORD=authentik \
    -e AUTHENTIK_POSTGRESQL__NAME=authentik \
    -e AUTHENTIK_SECRET_KEY=smoke-test-only-secret-key \
    "$image" server >/dev/null

exec_py() { docker exec "$run_id-server" python -c "$1"; }

echo "Waiting for the server to become ready..."
for _ in $(seq 1 180); do
    if exec_py "import urllib.request as u; u.urlopen('http://localhost:9000/-/health/ready/')" \
        >/dev/null 2>&1; then
        break
    fi
    if [ -z "$(docker ps -q -f "name=$run_id-server")" ]; then
        echo "Server exited"; docker logs "$run_id-server" 2>&1 | tail -40; exit 1
    fi
    sleep 2
done

status() {
    exec_py "
import urllib.request as u, urllib.error as e
try:
    print(u.urlopen('http://localhost:9000$1').status)
except e.HTTPError as err:
    print(err.code)"
}

fail=0
check() {
    local got
    got="$(status "$1")"
    if [ "$got" = "$2" ]; then echo "ok   $1 -> $got"; else echo "FAIL $1 -> $got (want $2)"; fail=1; fi
}

# Unauthenticated: 403 means the route exists; 404 would mean the plugin isn't mounted
check /api/v3/sources/client_assertions/ 403
check /source/oauth/federation/no-such-source/.well-known/openid-configuration 404

migrations="$(docker exec "$run_id-server" ak showmigrations authentik_entra_assertion 2>/dev/null \
    | grep -v '^{')"
echo "$migrations"
grep -q '\[X\] 0001_initial' <<<"$migrations" || { echo "FAIL migration not applied"; fail=1; }

exit "$fail"
