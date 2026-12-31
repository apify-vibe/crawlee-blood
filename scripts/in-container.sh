#!/usr/bin/env bash
# Runs inside the image. Start it through scripts/test.sh.
set -uo pipefail

# BLOOD refuses a cache whose nearest existing parent belongs to someone else, and /tmp is root's.
export HOME=/tmp/home
install -d -m 700 "$HOME" "$HOME/.cache" "$HOME/.cache/blood" || exit 1

if [[ ${1:-test} == test ]]; then
    tar -xf - -C /tmp || exit 1
fi

if [ $# -gt 0 ]; then
    exec blood "$@"
fi

blood --version || exit 1
failed=()
for step in check lint test; do
    printf '\n== blood %s\n' "$step"
    start=$SECONDS
    if [ "$step" = test ] && [ ! -x /usr/bin/chromium ]; then
        echo "Skipping chromium tests because /usr/bin/chromium is missing"
        blood test --skip-tag chromium || failed+=("$step")
    else
        blood "$step" || failed+=("$step")
    fi
    printf '== %s: %ss\n' "$step" "$((SECONDS - start))"
done

if [ ${#failed[@]} -gt 0 ]; then
    printf '\nFAILED: %s\n' "${failed[*]}"
    exit 1
fi
printf '\nOK: check, lint, test\n'

printf '\n== Browser example\n'
exec blood run --offline examples.browser.main
