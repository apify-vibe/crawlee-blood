#!/usr/bin/env bash
# Usage: bench/run.sh [--smoke] [--delayed] [--concurrency 1|4], bench/run.sh --final or bench/run.sh --example
#
# --final makes all four full measurements and compares them. It saves the results and then fails if four
# requests take BLOOD longer than one at 1,000 or 10,000 pages, including the delayed 1,000.
set -euo pipefail
cd "$(dirname "$0")/.."
usage() {
    echo "Usage: bench/run.sh [--smoke] [--delayed] [--concurrency 1|4], bench/run.sh --final or bench/run.sh --example" >&2
    exit 2
}
mode=full
concurrency=
delayed=
while (( $# )); do
    case "$1" in
        --example|--final) [[ $# == 1 && $mode == full && -z $concurrency && -z $delayed ]] || usage
            mode=${1#--} ;;
        --smoke) [[ $mode == full ]] || usage
            mode=smoke ;;
        --delayed) [[ -z $delayed ]] || usage
            delayed=--delayed ;;
        --concurrency) [[ -z $concurrency && ( ${2:-} == 1 || ${2:-} == 4 ) ]] || usage
            concurrency=$2
            shift ;;
        *) usage ;;
    esac
    shift
done
concurrency=${concurrency:-1}
revision=$(git rev-parse HEAD)
# The containers read the checkout while they build, so this runs again after each measurement.
require_clean() {
    local head changes
    head=$(git rev-parse HEAD)
    changes=$(git status --porcelain --untracked-files=all -- . "$@")
    if [[ $head != "$revision" || -n $changes ]]; then
        echo "The checkout isn't exactly $revision. Commit changes before recording measurements, or use --smoke." >&2
        exit 1
    fi
}
if [[ $mode == final ]]; then
    # Results of an earlier run would look like part of this one.
    require_clean
elif [[ $mode == full ]]; then
    require_clean ':!bench/results'
fi

engine="${CONTAINER_ENGINE:-podman}"
toolchain=$("$engine" build -q -f Containerfile -t localhost/crawlee-blood-toolchain .)
image=$("$engine" build -q -f bench/Containerfile -t localhost/crawlee-bench bench)
if [[ $mode != example ]]; then
    image=$("$engine" build -q --build-arg "BENCH=$image" -f bench/rust/Containerfile bench/rust)
fi
run=("$engine" run --rm --init --network none --read-only --cap-drop ALL
    --security-opt no-new-privileges --memory 4g --memory-swap 4g --cpus 4
    --pids-limit 512 --tmpfs /tmp:rw,exec,nosuid,nodev,size=2g)

# Only the client, meter and compiler version cross from the builder to the runner.
# The two containers share neither a writable mount nor a network.
measure() {
    if [[ -n $delayed ]]; then set -- "$delayed" "$@"; fi
    "${run[@]}" -e BLOOD_OFFLINE=1 \
        -v "$PWD/workspace.blood:/work/workspace.blood:ro" \
        -v "$PWD/package.lock:/work/package.lock:ro" \
        -v "$PWD/crawlee:/work/crawlee:ro" \
        -v "$PWD/examples:/work/examples:ro" \
        -v "$PWD/bench/blood:/work/bench/blood:ro" \
        "$toolchain" bash /work/bench/blood/build.sh "$concurrency" |
    "${run[@]}" -i --entrypoint sh "$image" -ec '
        mkdir /tmp/blood
        tar -xf - -C /tmp/blood
        exec python /bench/measure.py "$@"
    ' benchmark "$revision" "$concurrency" "$@"
}

if [[ $mode == example ]]; then
    measure --example
    exit 0
elif [[ $mode == smoke ]]; then
    "${run[@]}" --entrypoint python "$image" /bench/test_fixture.py
    "${run[@]}" --entrypoint python "$image" /bench/test_run.py
    measure --smoke
    exit 0
fi

mkdir -p bench/results
set -C
reports=()
measured=()
# One full measurement with the current $concurrency and $delayed. $1 goes at the end of the file names.
# The report also stays in memory, because anything could change the file before the comparison.
record() {
    local base report
    base="bench/results/$(date -u +%Y-%m-%dT%H%M%SZ)-${revision:0:12}$1"
    report=$(measure)
    require_clean ':!bench/results'
    printf '%s\n' "$report" > "$base.json.partial"
    printf '%s\n' "$report" | "${run[@]}" -i "$image" --markdown > "$base.md.partial"
    mv "$base.json.partial" "$base.json"
    mv "$base.md.partial" "$base.md"
    reports+=("$base.json")
    measured+=("$report")
    cat "$base.md"
    echo "Saved $base.json and $base.md" >&2
}
if [[ $mode == full ]]; then
    record ""
    exit 0
fi

# All four clients share one runner. The BLOOD executable arrives separately for each limit.
image_bytes=$("$engine" image inspect --format '{{.Size}}' "$image")
[[ $image_bytes =~ ^[1-9][0-9]*$ ]] || { echo "Invalid runner image size" >&2; exit 1; }
for delayed in "" --delayed; do
    for concurrency in 1 4; do record "-c$concurrency${delayed#-}"; done
done
verdict="bench/results/$(date -u +%Y-%m-%dT%H%M%SZ)-${revision:0:12}.final.md"
status=0
comparison=$(printf '%s\n' "${measured[@]}" | "${run[@]}" -i "$image" --compare "$revision") || status=$?
# 3 stands for a valid comparison that BLOOD fails. Anything else means that there is none.
if [[ $status != 0 && $status != 3 ]]; then exit "$status"; fi
summary=${verdict%.md}.json
exported=$(printf '%s\n' "${measured[@]}" | "${run[@]}" -i "$image" --summary "$revision" "$image_bytes")
require_clean ':!bench/results'
for i in "${!reports[@]}"; do
    if ! printf '%s\n' "${measured[i]}" | cmp -s - "${reports[i]}"; then
        echo "${reports[i]} isn't what was measured, so there is no verdict." >&2
        exit 1
    fi
done
printf '%s\n' "$exported" > "$summary.partial"
{
    printf '%s\n\nFrom' "$comparison"
    for report in "${reports[@]}"; do printf ' [%s](%s)' "${report##*/}" "${report##*/}"; done
    echo
    printf '\n[Machine-readable medians](%s). Shared runner image size in bytes is %s.\n' "${summary##*/}" "$image_bytes"
} > "$verdict.partial"
mv "$summary.partial" "$summary"
mv "$verdict.partial" "$verdict"
cat "$verdict"
echo "Saved $verdict and $summary" >&2
if [[ $status != 0 ]]; then
    echo "FAILED: four requests took BLOOD longer than one." >&2
    exit 1
fi
