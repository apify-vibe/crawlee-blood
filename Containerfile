# The pinned BLOOD toolchain. To upgrade, change BLOOD_VERSION and both SHA-256 values here,
# update `toolchain` in workspace.blood and regenerate package.lock in the same commit.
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

# Fetch the locked sources during the build. Tests run offline without Git.
FROM toolchain AS dependencies
USER root
RUN apt-get update && apt-get install -y --no-install-recommends git
USER blood
WORKDIR /opt/blood/deps
COPY --chown=blood:blood workspace.blood package.lock ./
COPY --chown=blood:blood crawlee/package.blood ./crawlee/
COPY --chown=blood:blood examples/package.blood ./examples/
RUN blood pkg fetch

FROM toolchain
USER root
RUN apt-get update && apt-get install -y --no-install-recommends chromium \
    && rm -rf /var/lib/apt/lists/*
USER blood
COPY --from=dependencies --chown=blood:blood /opt/blood/pkgs /opt/blood/pkgs
WORKDIR /work
