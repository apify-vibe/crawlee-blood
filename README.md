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

## Run the example Actor offline

The [page-title Actor](examples/actor.blood) takes 1 to 100 start URLs,
visits each distinct page and saves its final URL and title. It uses public
HTTPS by default. A page without a title gets an empty string.

Run `scripts/test.sh actor` for the [local shop and API stub tests](scripts/test_actor.py).
The full suite also runs them. Both use loopback without credentials.
See the [Actor guide](docs/actor.md) for the input, storage layout and limits.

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

The HTML parser follows the WHATWG tree construction rules, with scripting off.
A [test](crawlee/tests/markup/README.md) compares its trees with Chromium's on 1,910
sources, four of them real pages and 1,745 from web-platform-tests. 1,895 are the
same, and [the other 15](crawlee/tests/markup/differences.json) are listed with reasons.
The parser drops comments and the doctype.

Selectors cover lists, all four combinators, attribute comparisons, escapes, `:is()`,
`:where()`, `:not()`, `:has()`, `:root`, `:empty`, and the `-child` and `-of-type`
pseudo-classes. A [test](crawlee/tests/selector_tests.blood) runs 189 selectors on six
pages and finds the same elements as Chromium's `querySelectorAll`. Namespaces,
`:nth-child(… of …)`, and pseudo-classes for state, such as `:checked`, fail as
unsupported. `:nth-child()` slows down with thousands of siblings.

HTTP assumes UTF-8 and doesn't decompress responses. `BrowserCrawler` reuses one
Chromium tab and passes rendered body text to the handler. A URL or text over 1 MiB fails.

This port lacks session pools, proxies, robots.txt handling, sitemaps,
throttling, autoscaling, adaptive crawling, and automatic crawl recovery.
See the [comparison with Crawlee for Rust](docs/gaps.md) for priorities and estimates.

## Local crawl benchmarks

On 10,000 product pages with a limit of four simultaneous requests, BLOOD
finished in 1.56 seconds, JavaScript in 10.77 seconds, and Python in 15.05 seconds.
Each crawler followed the same links and extracted the URL, name, and price.
All 60 runs across both workloads returned the expected rows with one GET per page.

Each cell shows the median of five runs. Wall time includes process startup,
crawling, output, and shutdown. Peak RSS measures the client's resident memory.

| Request limit | Pages | Client | Pages/s | Wall (s) | Client CPU (s) | Peak RSS (MiB) | Install (MiB) |
|---:|---:|:---|---:|---:|---:|---:|---:|
| 1 | 1,000 | BLOOD | 13,729.21 | 0.07 | 0.02 | 3.04 | 1.44 |
| 1 | 1,000 | JavaScript | 424.00 | 2.36 | 1.86 | 273.54 | 23.50 |
| 1 | 1,000 | Python | 1,162.24 | 0.86 | 0.76 | 63.73 | 36.90 |
| 1 | 10,000 | BLOOD | 14,451.33 | 0.69 | 0.22 | 9.54 | 1.44 |
| 1 | 10,000 | JavaScript | 1,038.38 | 9.63 | 10.24 | 335.64 | 23.50 |
| 1 | 10,000 | Python | 1,599.33 | 6.25 | 5.37 | 93.10 | 36.90 |
| 4 | 1,000 | BLOOD | 6,116.91 | 0.16 | 0.07 | 4.42 | 1.63 |
| 4 | 1,000 | JavaScript | 421.28 | 2.37 | 1.99 | 293.71 | 23.50 |
| 4 | 1,000 | Python | 611.99 | 1.63 | 1.72 | 69.29 | 36.90 |
| 4 | 10,000 | BLOOD | 6,409.79 | 1.56 | 0.69 | 10.29 | 1.63 |
| 4 | 10,000 | JavaScript | 928.20 | 10.77 | 12.83 | 352.38 | 23.50 |
| 4 | 10,000 | Python | 664.51 | 15.05 | 16.03 | 102.54 | 36.90 |

Compare clients within each workload. The [single-request run](bench/results/2026-12-31T232906Z-3334414a811f.md)
used small static pages and a serial server. The [four-request rerun](bench/results/2027-01-01T004013Z-1920f0ab3e2c.md)
used a threaded server and 5,357–5,520 bytes of HTML per page, including a
gallery, specifications, and reviews. These changes prevent isolating the
effect of concurrency. The [VM checks](bench/results/2027-01-01T004013Z-1920f0ab3e2c.load.md)
showed no competing containers during the rerun.

BLOOD led all five medians at both sizes in both workloads. It gives up HTML
and selector coverage compared with Cheerio and Beautiful Soup. It also waits
for the slowest page in each batch before running handlers. Loopback traffic
doesn't capture delays on public sites.

Each client shared four CPUs and 4 GiB with the Python server. Server delays count
toward wall time, while CPU and RSS cover only the client. Install size counts
the BLOOD executable or the dependencies for JavaScript and Python, excluding
Node.js and Python themselves.

See the [method, raw samples, ranges, and host load](bench/README.md).
Run `bench/run.sh` and `bench/run.sh --concurrency 4` separately to repeat the two workloads.

## What it is based on

Crawlee is a web scraping and browser automation library. This repository rewrites its two editions:

- [Crawlee for JavaScript and TypeScript](https://github.com/apify/crawlee)
- [Crawlee for Python](https://github.com/apify/crawlee-python)

If you want a crawler that works today, use one of those.

## License

[Apify](https://apify.com) and its contributors develop Crawlee. This fork keeps Crawlee's [Apache License 2.0](LICENSE) and copyright notices. See [NOTICE](NOTICE) for credits to both upstream projects.

BLOOD is a separate project with its own [license](https://github.com/anomalyco/blood/blob/v0.0.29/LICENSE).
