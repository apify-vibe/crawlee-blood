#!/usr/bin/env bash
# Build each independent Actor in its own context. Run with only loopback available.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
engine="${CONTAINER_ENGINE:-podman}"
run=("$engine" run --rm --init --network none --read-only --cap-drop ALL
    --security-opt no-new-privileges --memory 2g --memory-swap 2g --cpus 2
    --pids-limit 256 --tmpfs /tmp:rw,exec,nosuid,nodev,size=512m)
fixture=$("$engine" build -q -f bench/Containerfile bench)
for name in http storage browser; do
    echo "== $name Actor"
    project="actors/$name"
    image=$("$engine" build -q -f "$project/.actor/Dockerfile" "$project")
    if [[ $name == browser ]]; then
        "${run[@]}" -i -e HOME=/tmp -e APIFY_LOCAL_STORAGE_DIR=/tmp/storage "$image" sh -e <<'BROWSER'
mkdir -p /tmp/storage/key_value_stores/default
input=/tmp/storage/key_value_stores/default/INPUT.json
echo '{"quantity":3,"unitPriceCents":250}' > "$input"
actor
grep -F 'Total: 750 cents' /tmp/storage/datasets/default/000000001.json
echo '{"quantity":"<script>","unitPriceCents":250}' > "$input"
if actor; then exit 1; fi
BROWSER
    else
        tests=HttpTests
        if [[ $name == storage ]]; then tests=StorageTests; fi
        "${run[@]}" "$image" tar -C /usr/local/bin -cf - actor |
            "${run[@]}" -i -v "$PWD/scripts/test_standalone.py:/test.py:ro" --entrypoint sh "$fixture" -ec '
                tar -C /tmp -xf -
                exec python /test.py "$1"
            ' test "$tests"
    fi
done
echo "== browser-pages Actor (default container seccomp / platform fallback path)"
project="actors/browser-pages"
image=$("$engine" build -q --target tests -f "$project/.actor/Dockerfile" "$project")
# Run the full offline suite under strict default container isolation (--cap-drop ALL,
# no-new-privileges, default seccomp) to exercise the exact container-boundary fallback
# path used on the Apify platform when Chromium's nested sandbox cannot start.
"${run[@]}" -v "$PWD/scripts/test_browser_pages.py:/test.py:ro" "$image" python3 -B /test.py
echo "== browser-pages Actor (nested Chromium sandbox path)"
# Also verify Attempt 1 launches Chromium with its full built-in Linux sandbox when the
# runtime permits chroot inside a nested unprivileged user namespace (still zero caps).
"${run[@]}" --security-opt "seccomp=$PWD/scripts/chromium-seccomp.json" -e REQUIRE_CHROMIUM_SANDBOX=1 -v "$PWD/scripts/test_browser_pages.py:/test.py:ro" "$image" python3 -B /test.py BrowserPagesTests.test_sandbox_and_credential_environment_isolation
echo 'OK: standalone Actors'
