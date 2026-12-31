#!/usr/bin/env bash
# Usage: bench/run.sh [--smoke|--example]
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ $# -gt 1 || ( $# -eq 1 && $1 != --smoke && $1 != --example ) ]]; then
    echo "Usage: bench/run.sh [--smoke|--example]" >&2
    exit 2
fi
revision=$(git rev-parse HEAD)
if [[ $# -eq 0 ]] && [[ -n $(git status --porcelain -- . ':!bench/results') ]]; then
    echo "Commit changes before recording measurements, or use --smoke." >&2
    exit 1
fi

engine="${CONTAINER_ENGINE:-podman}"
toolchain=$("$engine" build -q -f Containerfile -t localhost/crawlee-blood-toolchain .)
image=$("$engine" build -q -f bench/Containerfile -t localhost/crawlee-bench bench)
run=("$engine" run --rm --init --network none --read-only --cap-drop ALL
    --security-opt no-new-privileges --memory 4g --memory-swap 4g --cpus 4
    --pids-limit 512 --tmpfs /tmp:rw,exec,nosuid,nodev,size=2g)

# Only the client, meter and compiler version cross from the builder to the runner.
# The two containers share neither a writable mount nor a network.
measure() {
    "${run[@]}" -e BLOOD_OFFLINE=1 \
        -v "$PWD/workspace.blood:/work/workspace.blood:ro" \
        -v "$PWD/package.lock:/work/package.lock:ro" \
        -v "$PWD/crawlee:/work/crawlee:ro" \
        -v "$PWD/examples:/work/examples:ro" \
        -v "$PWD/bench/blood:/work/bench/blood:ro" \
        "$toolchain" bash /work/bench/blood/build.sh |
    "${run[@]}" -i --entrypoint sh "$image" -ec '
        mkdir /tmp/blood
        tar -xf - -C /tmp/blood
        exec python /bench/measure.py "$@"
    ' benchmark "$revision" "$@"
}

if [[ ${1:-} == --example ]]; then
    measure --example
    exit 0
elif [[ ${1:-} == --smoke ]]; then
    "${run[@]}" --entrypoint python "$image" /bench/test_fixture.py
    measure --smoke
    exit 0
fi

mkdir -p bench/results
base="bench/results/$(date -u +%Y-%m-%dT%H%M%SZ)-${revision:0:12}"
set -C
measure > "$base.json.partial"
"${run[@]}" -i "$image" --markdown < "$base.json.partial" > "$base.md.partial"
mv "$base.json.partial" "$base.json"
mv "$base.md.partial" "$base.md"
cat "$base.md"
echo "Saved $base.json and $base.md" >&2
