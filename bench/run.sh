#!/usr/bin/env bash
# Usage: bench/run.sh [--smoke]
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ $# -gt 1 || ( $# -eq 1 && $1 != --smoke ) ]]; then
    echo "Usage: bench/run.sh [--smoke]" >&2
    exit 2
fi
revision=$(git rev-parse HEAD)
if [[ $# -eq 0 ]] && [[ -n $(git status --porcelain -- bench ':!bench/results') ]]; then
    echo "Commit benchmark changes before recording measurements, or use --smoke." >&2
    exit 1
fi

image=$(podman build -q -f bench/Containerfile -t localhost/crawlee-bench bench)
run=(podman run --rm --init --network none --read-only --cap-drop ALL
    --security-opt no-new-privileges --memory 4g --memory-swap 4g --cpus 4
    --pids-limit 512 --tmpfs /tmp:rw,nosuid,nodev,size=2g)
if [[ $# -gt 0 ]]; then
    exec "${run[@]}" "$image" "$revision" --smoke
fi

mkdir -p bench/results
base="bench/results/$(date -u +%Y-%m-%dT%H%M%SZ)-${revision:0:12}"
set -C
"${run[@]}" "$image" "$revision" > "$base.json.partial"
"${run[@]}" -i "$image" --markdown < "$base.json.partial" > "$base.md.partial"
mv "$base.json.partial" "$base.json"
mv "$base.md.partial" "$base.md"
cat "$base.md"
echo "Saved $base.json and $base.md" >&2
