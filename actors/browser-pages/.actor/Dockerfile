# Keep the base image, compiler version, and release digests in sync with Containerfile.
FROM docker.io/library/debian:trixie-20261218-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979 AS toolchain

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates clang curl \
    && useradd --create-home --uid 1000 blood \
    && install -d -o blood -g blood /opt/blood /work

USER blood
ARG BLOOD_VERSION=0.0.29
ARG BLOOD_SHA256_AMD64=9b79537d6096747979ea1d63d92a14aacd4a041ab8e1b4c6e8e74329ab421083
ARG BLOOD_SHA256_ARM64=7d89c373b932ae318c022644e7101fa9a2cd792ff293e76012c19abcc5b51025
RUN set -eu; \
    case "$(dpkg --print-architecture)" in \
        amd64) host=linux-x86_64; sha="$BLOOD_SHA256_AMD64" ;; \
        arm64) host=linux-arm64; sha="$BLOOD_SHA256_ARM64" ;; \
        *) echo "BLOOD has no Linux build for $(dpkg --print-architecture)" >&2; exit 1 ;; \
    esac; \
    curl -fsSL --proto '=https' --retry 3 -o /tmp/blood.tar.gz \
        "https://github.com/anomalyco/blood/releases/download/v${BLOOD_VERSION}/blood-${BLOOD_VERSION}-${host}.tar.gz"; \
    echo "$sha  /tmp/blood.tar.gz" | sha256sum -c -; \
    tar -xzf /tmp/blood.tar.gz -C /opt/blood; \
    rm /tmp/blood.tar.gz; \
    /opt/blood/blood --version

ENV PATH="/opt/blood:${PATH}"
ENV BLOOD_PKG_CACHE=/opt/blood/pkgs

# Fetch dependencies from package.lock before building offline.
FROM toolchain AS dependencies
USER root
RUN apt-get update && apt-get install -y --no-install-recommends git
USER blood
WORKDIR /opt/blood/deps
COPY --chown=blood:blood workspace.blood package.lock ./
COPY --chown=blood:blood .actor/package.blood ./.actor/
RUN blood pkg fetch

WORKDIR /work
COPY --chown=blood:blood workspace.blood package.lock ./
COPY --chown=blood:blood .actor/*.blood .actor/launcher.c ./.actor/
RUN clang -O2 -Wall -Wextra -Werror .actor/launcher.c -o /work/actor \
    && blood check --offline \
    && blood lint --offline \
    && blood test --offline \
    && blood build --release --offline example.main -o /work/actor-bin

FROM docker.io/library/debian:trixie-20261218-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979 AS actor
RUN apt-get update && apt-get install -y --no-install-recommends chromium chromium-sandbox \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 1000 blood
COPY --from=dependencies /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/ca-certificates.crt
COPY --from=dependencies /work/actor /usr/local/bin/actor
COPY --from=dependencies /work/actor-bin /usr/local/bin/actor-bin
USER blood
WORKDIR /home/blood
CMD ["/usr/local/bin/actor"]

# The offline test server runs in the same network namespace as Chromium.
FROM actor AS tests
USER root
RUN apt-get update && apt-get install -y --no-install-recommends python3
USER blood

FROM actor
