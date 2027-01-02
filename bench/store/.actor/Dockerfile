FROM docker.io/library/python:3.13-slim AS data
WORKDIR /build
COPY generate.py fixture.py ./
RUN python generate.py > products.ndjson

FROM docker.io/library/node:22-bookworm-slim
WORKDIR /shop
COPY --from=data /build/products.ndjson ./
COPY server.mjs LICENSE NOTICE ./
USER node
CMD ["node", "server.mjs"]
