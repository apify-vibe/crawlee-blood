#!/usr/bin/env bash
# Requires the local Podman images built for scripts/test.sh. No image pulls or builds.
# bench/public.sh --test                  offline only
# bench/public.sh --live FULL_COMMIT_SHA  one authorized run from that clean revision
# The JSON lines report bytes of decoded text. Null means HttpCrawler didn't
# expose the field, e.g. a redirect that stopped before reaching the handler.
set -euo pipefail
cd "$(dirname "$0")/.."
revision=$(git rev-parse HEAD)
if [[ $# == 1 && $1 == --test ]]; then
    mode=test
elif [[ $# == 2 && $1 == --live && $2 == "$revision" ]]; then
    mode=live
    changes=$(git status --porcelain --untracked-files=all)
    if [[ -n $changes ]]; then
        echo "Live checks require a clean checkout." >&2
        exit 2
    fi
else
    echo "Usage: bench/public.sh --test | --live FULL_COMMIT_SHA" >&2
    exit 2
fi

toolchain=$(podman image inspect --format '{{.Id}}' localhost/crawlee-blood-toolchain)
fixture=$(podman image inspect --format '{{.Id}}' localhost/crawlee-bench)
run=(podman run --rm --init --pull=never --http-proxy=false --read-only --cap-drop ALL
    --security-opt no-new-privileges --memory 3g --memory-swap 3g --pids-limit 256
    --cpus 3 --tmpfs /tmp:rw,exec,nosuid,nodev,size=1g -i)

sources() {
    local probe=(bench/blood/public.blood bench/blood/public_rules.blood bench/test_public.py)
    if [[ $mode == live ]]; then
        git archive "$revision" -- workspace.blood package.lock crawlee examples "${probe[@]}"
    else
        git ls-files -z -- workspace.blood package.lock crawlee examples |
            tar -cf - --null -T - "${probe[@]}"
    fi
}

# The online container receives only the exact binary that passed the loopback
# tests. No host mounts, source tree, credentials or runtime package downloads.
verify() {
    sources | "${run[@]}" --network none -e BLOOD_OFFLINE=1 "$toolchain" bash -ec '
        export HOME=/tmp/home
        install -d -m 700 "$HOME" "$HOME/.cache" "$HOME/.cache/blood" /tmp/src
        cd /tmp/src
        tar -xf -
        cp bench/blood/public_rules.blood crawlee/
        cp bench/blood/public.blood examples/
        blood build --release --offline examples.public_probe.main -o /tmp/probe >&2
        tar -cf - bench/test_public.py -C /tmp probe
    ' | "${run[@]}" --network none --entrypoint sh "$fixture" -ec '
        cd /tmp
        tar -xf -
        python bench/test_public.py >&2
        if [ "$1" = live ]; then tar -cf - probe; fi
    ' verify "$mode"
}

if [[ $mode == test ]]; then
    verify
else
    verify | "${run[@]}" --network bridge "$toolchain" bash -ec '
        cd /tmp
        tar -xf -
        echo "{\"revision\":\"$1\"}"
        exec ./probe --live
    ' probe "$revision"
fi
