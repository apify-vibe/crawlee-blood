#!/usr/bin/env bash
# Crawls 12 pages of books.toscrape.com with BLOOD and Crawlee for JS, Python and Rust, see bench/public.py.
#
#   bench/public.sh --test                             offline only, in the same container as the live run
#   bench/public.sh --live FULL_COMMIT_SHA [ADDRESS]   one authorized run from that clean revision
#
# ADDRESS is a public IPv4 address of the site, for a machine whose DNS gives out private ones.
# The live run saves its report in bench/results. It makes at most 49 requests, all to that one site.
set -euo pipefail
cd "$(dirname "$0")/.."
usage() {
    echo "Usage: bench/public.sh --test | --live FULL_COMMIT_SHA [ADDRESS]" >&2
    exit 2
}
revision=$(git rev-parse HEAD)
address=()
if [[ $# == 1 && $1 == --test ]]; then
    mode=test
elif [[ ( $# == 2 || $# == 3 ) && $1 == --live && $2 == "$revision" ]]; then
    mode=live
    if [[ $# == 3 ]]; then
        [[ $3 =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || usage
        address=(--add-host "books.toscrape.com:$3")
    fi
    if [[ -n $(git status --porcelain --untracked-files=all) ]]; then
        echo "Live checks require a clean checkout." >&2
        exit 2
    fi
else
    usage
fi

engine="${CONTAINER_ENGINE:-podman}"
toolchain=$("$engine" build -q -f Containerfile -t localhost/crawlee-blood-toolchain .)
image=$("$engine" build -q -f bench/Containerfile -t localhost/crawlee-bench bench)
image=$("$engine" build -q --build-arg "BENCH=$image" -f bench/rust/Containerfile bench/rust)
run=("$engine" run --rm --init --read-only --cap-drop ALL --security-opt no-new-privileges
    --memory 3g --memory-swap 3g --pids-limit 256 --cpus 3 --tmpfs /tmp:rw,exec,nosuid,nodev,size=1g -i)
# Podman would hand the proxy settings of this machine to the container.
if [[ ${engine##*/} == podman ]]; then run+=(--http-proxy=false); fi

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
files=(bench/public.py bench/public.sh bench/test_public.py bench/js/public.mjs bench/python/public_crawl.py)
sources() {
    local all=(workspace.blood package.lock crawlee examples bench/blood "${files[@]}")
    # Exactly the commit, without files that Git ignores. The tests also run before there is one.
    if [[ $mode == live ]]; then git archive "$revision" -- "${all[@]}"; else tar -cf - "${all[@]}"; fi
}
sources |
    "${run[@]}" --network none -e BLOOD_OFFLINE=1 "$toolchain" bash -ec '
        export HOME=/tmp/home
        install -d -m 700 "$HOME" "$HOME/.cache" "$HOME/.cache/blood" /tmp/src
        cd /tmp/src
        tar -xf -
        cp bench/blood/public_rules.blood crawlee/
        cp bench/blood/public.blood examples/
        blood build --release --offline examples.public_probe.main -o /tmp/probe >&2
        tar -cf - "$@" -C /tmp probe
    ' build "${files[@]}" > "$work/bundle.tar"

# The tests and the live run use the same binary and container. They differ only in the network, the address of the
# site and the last arguments. No host mounts, source tree or credentials.
in_container() {
    "${run[@]}" "${network[@]}" --entrypoint sh "$image" -ec '
        mkdir /tmp/web
        cd /tmp/web
        tar -xf -
        ln -s /bench/js/node_modules bench/js/node_modules
        exec python "$@"
    ' web "$@" < "$work/bundle.tar"
}

# Some VPNs and proxies make the DNS of a machine say this. The tests expect a clear refusal.
network=(--network none --add-host books.toscrape.com:198.18.0.7)
# The status alone isn't enough. Podman can lose the connection to its container and still end with 0.
if ! said=$(in_container bench/test_public.py) || [[ $said != passed ]]; then
    echo "FAILED: the offline tests didn't pass or didn't finish." >&2
    exit 1
fi
if [[ $mode == test ]]; then exit 0; fi

mkdir -p bench/results
set -C
base="bench/results/$(date -u +%Y-%m-%dT%H%M%SZ)-${revision:0:12}.public"
status=0
network=(--network bridge ${address[@]+"${address[@]}"})
in_container bench/public.py --live "$revision" > "$base.json.partial" || status=$?
if ! "${run[@]}" --network none -v "$PWD/bench/public.py:/public.py:ro" --entrypoint python "$image" /public.py --markdown \
    < "$base.json.partial" > "$base.md.partial"; then
    echo "FAILED: the live run ended with status $status and without a report. It gave this:" >&2
    cat "$base.json.partial" >&2
    rm "$base.json.partial" "$base.md.partial"
    exit 1
fi
mv "$base.json.partial" "$base.json"
mv "$base.md.partial" "$base.md"
cat "$base.md"
echo "Saved $base.json and $base.md" >&2
if (( status )); then echo "FAILED: not every client got every page." >&2; fi
exit "$status"
