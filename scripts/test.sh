#!/usr/bin/env bash
# Builds the pinned BLOOD image and runs the suite in it, without network.
#
#   scripts/test.sh                  check, lint, test, examples, Actor and benchmark smoke
#   scripts/test.sh actor            offline Actor and API integration tests only
#   scripts/test-actors.sh           separate standalone Actor builds and tests (builds need network)
#   scripts/test.sh reliability      soak crawls with injected faults, see reliability/README.md
#   scripts/test.sh platform         offline tests of scripts/platform-browser-pages.sh
#   scripts/test.sh public           offline tests of bench/public.sh, in the container of its live run
#   scripts/test.sh example http     crawl the loopback shop
#   scripts/test.sh example browser  render a local JavaScript page
#   scripts/test.sh impit [COMMAND]  build native/impit (needs network) and test crawlee_impit offline
#   scripts/test.sh impit-http3      the same for a library with HTTP/3, which costs more memory per client
#   scripts/test.sh impit-lock       print a Cargo.lock for a changed native/impit/Cargo.toml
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

export CONTAINER_ENGINE="$engine"
if [[ ${1:-} == example ]]; then
    if [[ $# != 2 || ( ${2:-} != http && ${2:-} != browser ) ]]; then
        echo "Usage: scripts/test.sh example http|browser" >&2
        exit 2
    fi
    if [[ $2 == http ]]; then exec bench/run.sh --example; fi
    set -- run --offline examples.browser.main
fi

if [[ ${1:-} == impit-lock ]]; then
    lock=$("$engine" build -q --target lock -f native/impit/Containerfile native/impit)
    exec "$engine" run --rm --network none "$lock"
fi

# Different worktrees can build different dependency pins under the same tag.
# Keep using this build's immutable image ID for every step in the suite.
if [[ ${1:-} == public ]]; then exec bench/public.sh --test; fi
image=$("$engine" build -q -t localhost/crawlee-blood-toolchain -f Containerfile .)

run=("$engine" run --rm --init --network none --read-only --cap-drop ALL
    --security-opt no-new-privileges --memory 4g --memory-swap 4g --cpus 4
    --pids-limit 512 --tmpfs /tmp:rw,exec,nosuid,nodev,size=2g)
if [[ ${1:-} == impit || ${1:-} == impit-http3 ]]; then
    features=
    if [[ $1 == impit-http3 ]]; then features=http3; fi
    # Not quiet, because the Rust compiler and its tests report their errors here.
    built=$(mktemp)
    "$engine" build --iidfile "$built" --build-arg "TOOLCHAIN=$image" --build-arg "FEATURES=$features" \
        -t "localhost/crawlee-impit-toolchain${features:+-$features}" \
        -f native/impit/Containerfile native/impit >&2
    image=$(cat "$built")
    rm "$built"
    exec "${run[@]}" -e BLOOD_OFFLINE=1 -v "$PWD:/work:ro" "$image" bash scripts/in-impit.sh "${@:2}"
fi
suite=(-e BLOOD_OFFLINE=1 -v "$PWD:/work:ro" "$image" bash scripts/in-container.sh)

if [[ ${1:-test} == test || ${1:-} == actor || ${1:-} == reliability || ${1:-} == platform ]]; then
    fixture=$("$engine" build -q -f bench/Containerfile -t localhost/crawlee-bench bench)
fi

if [[ $# == 0 || ${1:-} == actor ]]; then
    echo "== Actor and API on loopback"
    "${run[@]}" -e BLOOD_OFFLINE=1 -v "$PWD:/work:ro" "$image" bash -ec '
        export HOME=/tmp/home
        install -d -m 700 "$HOME" "$HOME/.cache" "$HOME/.cache/blood"
        blood build --release --offline examples.actor.main -o /tmp/actor >&2
        blood build --release --offline examples.api_probe.main -o /tmp/probe >&2
        tar -C /tmp -cf - actor probe
    ' | "${run[@]}" -i -v "$PWD/scripts/test_actor.py:/test_actor.py:ro" --entrypoint sh "$fixture" -ec '
        tar -C /tmp -xf -
        exec python /test_actor.py
    '
    if [[ $# != 0 ]]; then exit 0; fi
fi

if [[ $# == 0 || ${1:-} == reliability ]]; then
    echo "== Reliability on loopback"
    "${run[@]}" -e BLOOD_OFFLINE=1 -v "$PWD:/work:ro" "$image" bash -ec '
        export HOME=/tmp/home
        install -d -m 700 "$HOME" "$HOME/.cache" "$HOME/.cache/blood"
        blood build --release --offline examples.fault_probe.main -o /tmp/fault_probe >&2
        tar -C /tmp -cf - fault_probe
    ' | "${run[@]}" -i -v "$PWD/reliability:/reliability:ro" \
        -v "$PWD/docs/parity.md:/parity.md:ro" \
        -v "$PWD/docs/allowed-differences.md:/allowed-differences.md:ro" --entrypoint sh "$fixture" -ec '
        tar -C /tmp -xf -
        exec python /reliability/run.py "$@"
    ' reliability "${@:2}"
    if [[ $# != 0 ]]; then exit 0; fi
fi

if [[ $# == 0 || ${1:-} == platform ]]; then
    echo "== Platform check against a pretend platform"
    "${run[@]}" -v "$PWD/scripts:/scripts:ro" -v "$PWD/actors/browser-pages:/actors/browser-pages:ro" \
        --entrypoint python "$fixture" -B /scripts/test_platform_browser_pages.py
    if [[ $# != 0 ]]; then exit 0; fi
fi

if [[ ${1:-test} == test ]]; then
    # Transfer the unmodified queue between offline containers. Neither writes to the checkout.
    "${run[@]}" -v "$PWD/scripts/python_queue.py:/python_queue.py:ro" \
        --entrypoint sh "$fixture" -ec '
            /venv/bin/python /python_queue.py >&2
            tar -C /tmp -cf - python-queue
        ' | "${run[@]}" -i "${suite[@]}" "$@"
else
    "${run[@]}" "${suite[@]}" "$@"
fi

if [[ $# == 0 ]]; then
    echo "== HTTP example and four-client smoke test"
    bench/run.sh --smoke
    echo "== Small public crawl on a local site"
    bench/public.sh --test
    echo "OK: full suite"
fi
