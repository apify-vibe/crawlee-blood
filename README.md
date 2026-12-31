# Crawlee in BLOOD

This is an unofficial, experimental fork of [Crawlee](https://crawlee.dev) rewritten in [BLOOD](https://blood-lang.org).

> [!WARNING]
> **Don't use this fork in production.** BLOOD's cryptography and TLS are unaudited.
> [BLOOD v0.0.29](https://github.com/anomalyco/blood/tree/v0.0.29) is pre-alpha. BLOOD offers no backward compatibility before 1.0.
> Neither Apify nor the Crawlee team supports this fork.

## Run the suite

From the root of a clean clone, run `scripts/test.sh` with Bash, Git, and
a running Podman or Docker engine. The first build downloads the toolchain,
Chromium, and dependencies. The tests and examples run offline in containers.

The command runs BLOOD checks, lint, tests, both examples, and a 31-page
[benchmark smoke test](bench/README.md) with BLOOD, JavaScript, and Python.
The [queue test](scripts/python_queue.py) uses crawlee-python 1.11.9 in the
benchmark image to write a fresh queue for BLOOD to load. The public HTTPS
test stays off.

To run either example on its own, use

```sh
scripts/test.sh example http
scripts/test.sh example browser
```

- The [HTTP example](examples/shop.blood) starts at one product on the
  [local shop](bench/fixture.py), follows links, and prints five URLs, names,
  and prices. The runner checks each row and requires one GET per page.
- The [browser example](examples/browser.blood) opens a local page in headless
  Chromium. JavaScript replaces `Loading` with `Items in cart: 5`. The crawler
  saves the rendered text and prints it. Keep this example on trusted fixtures.
  It disables Chromium's sandbox inside the isolated container.

## What works

- `BasicCrawler` processes a FIFO queue with duplicate filtering, label routing,
  retries, failure callbacks, and crawl statistics.
- `HttpCrawler` supports GET, redirects, and same-host link discovery. It runs
  sequentially by default. `run_concurrent` fetches and parses in batches of
  up to 64 pages, then runs handlers in queue order.
- Datasets, key-value stores, and request queues run in memory. Call `save` and
  `load` explicitly. Use a dedicated storage directory because saving replaces
  the previous dataset and queue files.

## Limits

The handwritten HTML parser implements a limited subset. Selectors support
tags, classes, IDs, attributes, descendants, and children. HTTP assumes UTF-8
and doesn't decompress responses. `BrowserCrawler` reuses one Chromium tab
and passes rendered body text to the handler.

This port lacks session pools, proxies, robots.txt handling, sitemaps,
throttling, autoscaling, adaptive crawling, and automatic crawl recovery.

## What it is based on

Crawlee is a web scraping and browser automation library. This repository rewrites its two editions:

- [Crawlee for JavaScript and TypeScript](https://github.com/apify/crawlee)
- [Crawlee for Python](https://github.com/apify/crawlee-python)

If you want a crawler that works today, use one of those.

## License

[Apify](https://apify.com) and its contributors develop Crawlee. This fork keeps Crawlee's [Apache License 2.0](LICENSE) and copyright notices. See [NOTICE](NOTICE) for credits to both upstream projects.

BLOOD is a separate project with its own [license](https://github.com/anomalyco/blood/blob/v0.0.29/LICENSE).
