#!/usr/bin/env bash
# Run the plugin's tests inside the official authentik image of a given version.
# Usage: scripts/test.sh [authentik version]   (defaults to the AUTHENTIK_VERSION file)
set -euo pipefail

cd "$(dirname "$0")/.."
version="${1:-$(cat AUTHENTIK_VERSION)}"
run_id="aea-test-$$"
network="$run_id"
image="authentik-entra-assertion-test:$version"

cleanup() {
    docker rm -f "$run_id-db" >/dev/null 2>&1 || true
    docker network rm "$network" >/dev/null 2>&1 || true
}
trap cleanup EXIT

docker build --target test --build-arg "AUTHENTIK_VERSION=$version" -t "$image" .

docker network create "$network" >/dev/null
docker run -d --name "$run_id-db" --network "$network" \
    -e POSTGRES_USER=authentik -e POSTGRES_PASSWORD=authentik -e POSTGRES_DB=authentik \
    docker.io/library/postgres:18 >/dev/null
until docker exec "$run_id-db" pg_isready -U authentik >/dev/null 2>&1; do sleep 1; done

site="$(docker run --rm --entrypoint python "$image" -c \
    'import sysconfig; print(sysconfig.get_paths()["purelib"])')"

docker run --rm --network "$network" \
    -e AUTHENTIK_POSTGRESQL__HOST="$run_id-db" \
    -e AUTHENTIK_POSTGRESQL__USER=authentik \
    -e AUTHENTIK_POSTGRESQL__PASSWORD=authentik \
    -e AUTHENTIK_POSTGRESQL__NAME=authentik \
    -e AUTHENTIK_SECRET_KEY=test-only-secret-key \
    -e AUTHENTIK_LOG_LEVEL=warning \
    "$image" "$site/authentik_entra_assertion/tests"
