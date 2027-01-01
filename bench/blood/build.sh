#!/usr/bin/env bash
# Runs in the offline toolchain container. Only the tar stream goes to stdout.
set -euo pipefail
export HOME=/tmp/home
install -d -m 700 "$HOME" "$HOME/.cache" "$HOME/.cache/blood" /tmp/src
cd /tmp/src
cp -R /work/{workspace.blood,package.lock,crawlee,examples} .
case "${1-1}" in
    1) ;;
    4)
        # Reuse the example's extraction and loopback guard in the temporary copy.
        shop=examples/shop.blood
        sed -i '
            s/args\[1\] != "1"/args[1] != "4"/
            s|/p/0 1"|/p/0 4"|
            s/crawler\.run(mut context)/provide { std.tasks.PoolTasks } { crawler.run_concurrent(mut context, 4) }/
        ' "$shop"
        grep -Fq 'args[1] != "4"' "$shop"
        grep -Fq 'crawler.run_concurrent(mut context, 4)' "$shop"
        ;;
    *) echo "Expected concurrency 1 or 4" >&2; exit 2 ;;
esac
blood --version > /tmp/compiler.txt
blood build --release --offline examples.shop.main -o /tmp/client >&2
clang -O2 -Wall -Wextra -Werror /work/bench/blood/meter.c -o /tmp/meter
tar -C /tmp -cf - client compiler.txt meter
