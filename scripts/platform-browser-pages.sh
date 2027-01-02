#!/usr/bin/env bash
# Checks on the Apify platform that actors/browser-pages runs the JavaScript of a real page.
#
#   scripts/platform-browser-pages.sh --test                  offline tests with a pretend platform, no token
#   scripts/platform-browser-pages.sh --live FULL_COMMIT_SHA  one real check of that commit
#
# --live needs APIFY_TOKEN in the environment and a clean checkout. It creates a private Actor with a random
# name, builds it, runs it once on https://quotes.toscrape.com/js/ with at most two pages, and deletes the run,
# its storages and the Actor again. It never publishes anything.
# The token goes by name into the one container that talks to the API, never into a build, a file or the output.
set +x
# Before any other command, so that none of them gets it. This shell still has it.
export -n APIFY_TOKEN
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
usage() {
    echo 'Usage: scripts/platform-browser-pages.sh --test | --live FULL_COMMIT_SHA' >&2
    exit 2
}
if [[ $# == 1 && $1 == --test ]]; then
    exec scripts/test.sh platform
fi
[[ $# == 2 && $1 == --live ]] || usage
revision=$(git rev-parse HEAD)
if [[ $2 != "$revision" ]]; then
    echo "The checkout is at $revision." >&2
    usage
fi
changes=$(git status --porcelain --untracked-files=all)
if [[ -n $changes ]]; then
    echo 'The live check requires a clean checkout.' >&2
    exit 2
fi
if [[ -z ${APIFY_TOKEN:-} ]]; then
    echo 'Expected APIFY_TOKEN in the environment.' >&2
    exit 2
fi
engine="${CONTAINER_ENGINE:-podman}"

scripts/test.sh platform >&2
image=$("$engine" build -q -f bench/Containerfile bench)
echo "Checking $revision. The build can take some minutes without any output." >&2
status=0
git archive "$revision" -- actors/browser-pages |
    APIFY_TOKEN="$APIFY_TOKEN" "$engine" run --rm --init -i --read-only --cap-drop ALL --security-opt no-new-privileges \
        --memory 512m --cpus 1 --pids-limit 64 --tmpfs /tmp:rw,nosuid,nodev,size=16m -e APIFY_TOKEN \
        -v "$PWD/scripts/platform_browser_pages.py:/check.py:ro" --entrypoint python "$image" -I -B /check.py \
        2>/dev/null || status=$?
# The check itself ends with 0 or 1.
if (( status > 1 )); then
    echo 'The check did not start, or something killed it. Look in Console for Actors that start with' >&2
    echo 'blood-browser-pages-check- and for a run of one, and delete them.' >&2
fi
exit "$status"
