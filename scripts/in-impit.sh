#!/usr/bin/env bash
# Runs in the image with libcrawlee_impit. Start it through scripts/test.sh impit.
#
# crawlee_impit isn't a member of workspace.blood, so that nobody needs the library to build crawlee. Here
# it joins a copy of the workspace.
set -euo pipefail
export HOME=/tmp/home
install -d -m 700 "$HOME" "$HOME/.cache" "$HOME/.cache/blood" /tmp/src
cd /tmp/src
cp -R /work/{workspace.blood,package.lock,crawlee,crawlee_impit,examples} .
sed -i 's/members: \["crawlee", /&"crawlee_impit", /' workspace.blood
grep -q crawlee_impit workspace.blood

# An authority for the tests, with a certificate for a proxy and one for a page. impit
# trusts the file that SSL_CERT_FILE names.
certs=/tmp/impit-certs
install -d -m 700 "$certs"
new_key=(-newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes)
openssl req -x509 "${new_key[@]}" -days 2 -subj "/CN=Impit test CA" -keyout "$certs/ca.key" -out "$certs/ca.pem" 2> /dev/null
for name in proxy shop; do
    openssl req -new "${new_key[@]}" -subj "/CN=$name.example" -keyout "$certs/$name.key" -out "$certs/$name.csr" 2> /dev/null
    printf 'basicConstraints=critical,CA:FALSE\nsubjectAltName=DNS:%s.example,IP:127.0.0.1\n' "$name" > "$certs/$name.ext"
    openssl x509 -req -in "$certs/$name.csr" -CA "$certs/ca.pem" -CAkey "$certs/ca.key" -days 2 \
        -extfile "$certs/$name.ext" -out "$certs/$name.pem" 2> /dev/null
done
export SSL_CERT_FILE="$certs/ca.pem"

if [ $# -gt 0 ]; then exec blood "$@"; fi
for step in check lint "test -k impit"; do
    printf '\n== impit: blood %s\n' "$step"
    # Two words for the last step.
    blood $step
done
printf '\nOK: impit, check, lint and all tests of crawlee_impit. The image build ran the Rust tests.\n'
