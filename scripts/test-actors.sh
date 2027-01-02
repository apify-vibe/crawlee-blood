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
echo "== browser-pages Actor"
project="actors/browser-pages"
image=$("$engine" build -q --target tests -f "$project/.actor/Dockerfile" "$project")
# Keep --cap-drop ALL and --security-opt no-new-privileges. Podman's default seccomp
# profile gates chroot on CAP_SYS_CHROOT even inside a nested unprivileged user
# namespace; scripts/chromium-seccomp.json is that default profile with only chroot
# allowed so Chromium's namespace + chroot + seccomp-BPF sandbox runs with zero caps.
"${run[@]}" --security-opt "seccomp=$PWD/scripts/chromium-seccomp.json" -v "$PWD/scripts/test_browser_pages.py:/test.py:ro" "$image" python3 -B /test.py
echo 'OK: standalone Actors'
