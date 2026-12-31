#!/usr/bin/env bash
# Runs in the offline toolchain container. Only the tar stream goes to stdout.
set -euo pipefail
export HOME=/tmp/home
install -d -m 700 "$HOME" "$HOME/.cache" "$HOME/.cache/blood" /tmp/src
cd /tmp/src
cp -R /work/{workspace.blood,package.lock,crawlee,examples} .
blood --version > /tmp/compiler.txt
blood build --release --offline examples.shop.main -o /tmp/client >&2
clang -O2 -Wall -Wextra -Werror /work/bench/blood/meter.c -o /tmp/meter
tar -C /tmp -cf - client compiler.txt meter
