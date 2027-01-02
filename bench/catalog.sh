#!/usr/bin/env bash
# Run only offline checks unless given an explicit destination and the exact clean revision.
set -euo pipefail
cd "$(dirname "$0")/.."
usage() {
    echo 'Usage: bench/catalog.sh --test | --test-full | --package | --live REVISION (testingurl | hosted ORIGIN | amazon --permitted ASIN... )' >&2
    exit 2
}
revision=$(git rev-parse HEAD)
case "${1:-}" in
    --test|--test-full) [[ $# == 1 ]] || usage; mode=$1 ;;
    --package)
        [[ $# == 1 ]] || usage
        # One self-contained build context. No storage, account configuration or checkout metadata.
        tar -cf - LICENSE NOTICE -C bench fixture.py -C store .actor/actor.json .actor/Dockerfile generate.py server.mjs
        exit ;;
    --live) [[ $# -ge 3 && $2 == "$revision" ]] || usage; mode=live; shift ;;
    *) usage ;;
esac
if [[ $mode == live ]]; then
    changes=$(git status --porcelain --untracked-files=all)
    [[ -z $changes ]] || { echo "Use a clean checkout" >&2; exit 2; }
    case "$2" in
        testingurl) [[ $# == 2 ]] || usage ;;
        hosted) [[ $# == 3 && $3 =~ ^https://[a-z0-9-]+\.runs\.apify\.net$ ]] || usage ;;
        amazon) [[ $# == 13 && $3 == --permitted ]] || usage ;;
        *) usage ;;
    esac
fi

engine="${CONTAINER_ENGINE:-podman}"
toolchain=$("$engine" build -q -f Containerfile -t localhost/crawlee-blood-toolchain .)
base=$("$engine" build -q -f bench/Containerfile -t localhost/crawlee-bench bench)
image=$("$engine" build -q --build-arg "BENCH=$base" -f bench/rust/Containerfile bench/rust)
run=("$engine" run --rm --init --read-only --cap-drop ALL --security-opt no-new-privileges
    --memory 3g --memory-swap 3g --pids-limit 256 --cpus 3 --tmpfs /tmp:rw,exec,nosuid,nodev,size=1g -i)
if [[ $engine == podman || $engine == */podman ]]; then run+=(--http-proxy=false); fi
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
files=(bench/catalog.py bench/test_catalog.py bench/public.py bench/fixture.py bench/store/server.mjs bench/store/generate.py
       bench/js/catalog.mjs bench/python/catalog.py)
sources() {
    local all=(workspace.blood package.lock crawlee examples bench/blood "${files[@]}")
    if [[ $mode == live ]]; then git archive "$revision" -- "${all[@]}"; else tar -cf - "${all[@]}"; fi
}
sources |
    "${run[@]}" --network none -e BLOOD_OFFLINE=1 "$toolchain" bash -ec '
        export HOME=/tmp/home
        mkdir -p "$HOME/.cache/blood" /tmp/src
        cd /tmp/src
        tar -xf -
        cp bench/blood/catalog_rules.blood crawlee/
        cp bench/blood/catalog.blood bench/blood/catalog_policy.blood examples/
        blood build --release --offline examples.catalog_probe.main -o /tmp/catalog >&2
        blood build --release --offline examples.catalog_policy.main -o /tmp/policy >&2
        clang -O2 -Wall -Wextra -Werror bench/blood/meter.c -o /tmp/meter
        tar -cf - "$@" -C /tmp catalog policy meter
    ' build "${files[@]}" > "$work/bundle.tar"

execute() {
    local network=$1
    shift
    "${run[@]}" --network "$network" --entrypoint sh "$image" -ec '
        mkdir /tmp/web
        cd /tmp/web
        tar -xf -
        ln -s /bench/js/node_modules bench/js/node_modules
        exec python "$@"
    ' web "$@" < "$work/bundle.tar"
}
if ! said=$(execute none bench/test_catalog.py "$mode") || [[ $said != passed ]]; then
    echo "Offline catalog tests failed or did not finish." >&2
    exit 1
fi
if [[ $mode != live ]]; then exit 0; fi

set -C
out="bench/results/$(date -u +%Y-%m-%dT%H%M%SZ)-${revision:0:12}.catalog-$2.json"
status=0
execute bridge bench/catalog.py "$@" > "$work/report" || status=$?
if [[ ! -s $work/report ]]; then echo "No report. Check preflight and container output." >&2; exit 1; fi
cat "$work/report" > "$out"
echo "Report saved to $out" >&2
exit "$status"
