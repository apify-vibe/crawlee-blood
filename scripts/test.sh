#!/usr/bin/env bash
# Builds the pinned BLOOD image and runs the suite in it, without network.
#
#   scripts/test.sh                  blood check, blood lint and every test
#   scripts/test.sh test -k NAME     any single blood command instead
#
# CONTAINER_ENGINE=docker|podman picks the engine. Default: the first one that answers.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

engine="${CONTAINER_ENGINE:-}"
if [ -z "$engine" ]; then
    for candidate in podman docker; do
        if "$candidate" info >/dev/null 2>&1; then
            engine="$candidate"
            break
        fi
    done
fi
if [ -z "$engine" ]; then
    echo "test.sh: neither podman nor docker answers" >&2
    exit 69
fi

image=localhost/crawlee-blood-toolchain
"$engine" build -t "$image" -f Containerfile . >&2

exec "$engine" run --rm --init \
    --network none --read-only --cap-drop ALL --security-opt no-new-privileges \
    --memory 4g --memory-swap 4g --cpus 4 --pids-limit 512 \
    --tmpfs /tmp:rw,exec,nosuid,nodev,size=2g \
    -e BLOOD_OFFLINE=1 -v "$PWD:/work:ro" \
    "$image" bash scripts/in-container.sh "$@"
