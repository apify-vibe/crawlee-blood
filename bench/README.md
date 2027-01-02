# Local crawl benchmark

For TestingURL, the controlled hosted store and the Amazon availability check, see [the catalog benchmark](CATALOG.md).

For the final comparison, run this from a clean checkout:

```sh
bench/run.sh --final
```

It makes the four full measurements below one after the other and then compares them in
`bench/results/<UTC timestamp>-<commit>.final.md`. **It fails if four requests take BLOOD longer
than one**, by the median of five runs, on 1,000 or 10,000 pages or with the delay. The results are saved
before that, so a failed comparison can be looked at. If one of them changes
before the comparison, there is no verdict. It refuses to start if anything in the checkout isn't
committed, earlier results included. If the commit or a file changes while it measures, it stops.

The matching `.final.json` contains the commit, machine and runtime versions, `blood_timing_passed`
and 48 rows in `medians`. Select a row by `client`, `pages`, `concurrency` and `response_delay_ms`.
Each row gives the fixture digest and the medians of five verified samples. The four raw reports
keep every sample. The separate [catalog runs](CATALOG.md) have their own results and timing rules.

Each part also runs by itself, without the comparison. Both request limits
use the same threaded server and the same product pages.

```sh
bench/run.sh --smoke
bench/run.sh --smoke --concurrency 4
bench/run.sh --concurrency 1
bench/run.sh --concurrency 4
bench/run.sh --delayed --concurrency 1
bench/run.sh --delayed --concurrency 4
```

The smoke tests check the validator and the comparison, and run each client on 31 pages. The
default limit is one. At that limit the smoke test also runs the five-product
HTTP example. By default, each full command measures five runs per client
at 1, 10, 100, 1,000 and 10,000 pages for 100 samples. Startup can dominate
the three small sizes. They must pass the same correctness checks, but
their timings cannot fail the comparison. Keep other work off the VM while timing.

With `--delayed`, the shop waits 2 ms before sending the headers of each
product page. Requests can wait in parallel. Each full command runs only
the 1,000-page case for 20 samples. Compare it with the same 1,000 pages
at the same request limit without the delay. The JSON records the requested
wait in `response_delay_ms`. The operating system can wake a worker later.

The runner uses Podman by default. Set `CONTAINER_ENGINE=docker` to use Docker.
The build downloads the images and dependencies. The measurement container
has no external network. The launcher saves the raw JSON and Markdown under
`bench/results/<UTC timestamp>-<commit>`. A full comparison records 240 samples.

The [Rust build](rust/Containerfile) adds the [fourth client](rust/src/main.rs)
to the local benchmark image, and [the one](rust/src/bin/public.rs) of the small crawl below. It pins [crawlee-rs at 21ee2b5](https://github.com/apify/crawlee-rs/tree/21ee2b517e9b00686a91cf2354a425dfad188a91)
in Cargo.toml, fetches the locked dependencies, then runs `cargo build --release --frozen`
offline. The reports include the resolved commit, compiler and executable size.
The HTTP example alone skips this build.

## Small crawl of a real site

```sh
bench/public.sh --test
bench/public.sh --live FULL_COMMIT_SHA
```

The live run crawls the same 12 pages of `books.toscrape.com` with Crawlee JS, Crawlee for Python, BLOOD and Crawlee
Rust, one client after the other. The run looks robots.txt up once before that and stops if a page isn't allowed.
Each client gets one page at a time, with two seconds between two starts, without retries or redirects. That makes at
most 49 requests. If a client gets less than half of the pages, the next ones don't start.

The report has the wall time, the part of it that went into pages and how many pages came with all their products.
**One run on a real site is noisy.** It shows that the clients work there, and not which one is faster.

The tests run in the same container without a network. They are part of `scripts/test.sh`. If the DNS of the machine
gives the site a private address, as some VPNs do, BLOOD refuses it. Then add a public address as the last argument.

## Same shop with reusable server threads at cea983c

The [shop server](fixture.py) reuses up to 16 threads for each page count.
The previous server started a thread for each connection. Since the shop
closes each connection after one GET, that added thread creation to every page.

All three clients now use the same pool. Spare workers let the server
detect requests above the limit of four.

All 60 runs passed the row, GET, and request peak checks. The SHA-256
digests match those at `1c46844` for both page counts. The
[host and VM checks](results/2027-01-01T203058Z-cea983c87dc6.load.md)
showed no competing jobs in the log or container samples.

| Request limit | Median and range | Five samples per client and size |
|---:|---|---|
| 1 | [Report](results/2027-01-01T203058Z-cea983c87dc6.md) | [JSON](results/2027-01-01T203058Z-cea983c87dc6.json) |
| 4 | [Report](results/2027-01-01T203413Z-cea983c87dc6.md) | [JSON](results/2027-01-01T203413Z-cea983c87dc6.json) |

At 10,000 pages, BLOOD took 1.40–1.43 seconds with one request and
1.54–1.80 seconds with four. Median client CPU time rose from 0.53 to
0.83 seconds.

The Python process that runs the shop also used more CPU
time in every four-request BLOOD run than in any single-request BLOOD
run at this size. The JSON records that cost in `harness_cpu_s`.

At four requests, JavaScript and Python took 7.00 and 17.11 seconds
respectively (medians), compared with 7.10 and 17.29 on the old server.
BLOOD's median peak RSS at four fell from 18.29 to 15.17 MiB. The server,
BLOOD's queue storage, and link handling all changed between revisions.
These results can't tell us how much each change contributed.

## Same shop with a new thread per GET at 1c46844

At `1c46844`, with Crawlee 4.0.2 for JavaScript and 1.11.9 for Python, all 60
runs passed the row, GET and request peak checks. The SHA-256 digests match
across limits at each size, and those of `8a79a74`. Pages range from 6,267 to
6,638 bytes. The [host and VM checks](results/2027-01-01T190355Z-1c46844a341b.load.md)
found no competing jobs in the log or live samples.

| Request limit | Median and range | Five samples per client and size |
|---:|---|---|
| 1 | [Report](results/2027-01-01T190355Z-1c46844a341b.md) | [JSON](results/2027-01-01T190355Z-1c46844a341b.json) |
| 4 | [Report](results/2027-01-01T190721Z-1c46844a341b.md) | [JSON](results/2027-01-01T190721Z-1c46844a341b.json) |

At 10,000 pages, raising the limit from one to four reduced median wall
time for JavaScript (9.86 to 7.10 seconds) and Python (18.47 to 17.29). BLOOD
showed no clear speedup: its median was 1.64 and then 1.65 seconds, and the
ranges overlap. Its median CPU time rose from 0.53 to 0.81 seconds.
At 1,000 pages BLOOD's median rounded to 0.17 seconds at both limits. These runs
came in sequence, with the single-request runs first.

## Same shop at 8a79a74 with Crawlee 3.18.4

At `8a79a74`, all 60 runs passed the row, GET and request peak checks.
The SHA-256 digests match across limits at each size. Pages range from
6,267 to 6,638 bytes. The [host and VM checks](results/2027-01-01T110410Z-8a79a745900b.load.md)
found no competing jobs in the log or live samples.

| Request limit | Median and range | Five samples per client and size |
|---:|---|---|
| 1 | [Report](results/2027-01-01T110410Z-8a79a745900b.md) | [JSON](results/2027-01-01T110410Z-8a79a745900b.json) |
| 4 | [Report](results/2027-01-01T110744Z-8a79a745900b.md) | [JSON](results/2027-01-01T110744Z-8a79a745900b.json) |

At 10,000 pages, raising the limit from one to four reduced median wall
time for JavaScript (12.77 to 11.25 seconds) and Python (18.02 to 16.83).
BLOOD stayed fastest, but its median changed from 1.58 to 1.60 seconds.
At 1,000 pages Python took longer at four, and BLOOD's median rounded
to 0.17 seconds at both limits. These runs came in sequence, with the
single-request runs first. Host load rose during the second run.

## Earlier fixtures

These runs used the original handwritten parser and different pages at each
request limit. Keep them separate from the `daypack-v2` comparison.

### Threaded shop at 1920f0a

All 30 runs reached four simultaneous requests and passed the row and GET
checks. At 10,000 pages, BLOOD took 1.56 seconds of wall time, JavaScript
10.77 seconds, and Python 15.05 seconds (medians). See the
[table](results/2027-01-01T004013Z-1920f0ab3e2c.md),
[raw samples](results/2027-01-01T004013Z-1920f0ab3e2c.json), and
[host and VM checks](results/2027-01-01T004013Z-1920f0ab3e2c.load.md).

This rerun replaces the first threaded run at `06b22b7`. Two Playwright
jobs and four film compiles shared the VM during that run. See its
[table](results/2027-01-01T000500Z-06b22b7e1b4d.md),
[raw samples](results/2027-01-01T000500Z-06b22b7e1b4d.json), and
[host load](results/2027-01-01T000500Z-06b22b7e1b4d.load.md).

### Small shop at 3334414

On 10,000 local pages, median client CPU time was 0.22 seconds for BLOOD,
5.37 seconds for Python, and 10.24 seconds for JavaScript. All 30 runs passed
the extraction and GET checks. See the [table](results/2026-12-31T232906Z-3334414a811f.md),
[raw samples](results/2026-12-31T232906Z-3334414a811f.json), and
[load readings](results/2026-12-31T232906Z-3334414a811f.load.md).

No other containers appeared in the Podman samples. Host process data
was unavailable. These measurements cover a single request at a time
on small, static pages with a handwritten HTML parser in BLOOD.

### Small shop on a shared VM

At [`e67db5e`](results/2026-12-31T222517Z-e67db5e803ca.md), the median
client CPU time for 10,000 pages was 0.37 seconds for BLOOD, 12.27 seconds
for Python, and 26.05 seconds for JavaScript. All [30 samples](results/2026-12-31T222517Z-e67db5e803ca.json)
passed the checks for extracted rows and GET counts.

Other jobs used the VM during this run. The single-threaded Python server
also limits throughput because each client waits for a response before
requesting the next page. BLOOD ranged from 4,816.74 to 13,749.49 pages
per second at 10,000 pages. Use the ranges when comparing wall times.

## Workload

The fixture generates the HTML once per size with seed 1729. A four-way tree
links up to 10,000 products on loopback. Each crawler starts at the root,
follows the same-host links, extracts the first `h1` and `span.price`, and
writes URL, name and price as a tab-separated row. Each run must produce
every expected row and make exactly one GET per page. The harness stops on
a mismatch, a nonzero exit or a 15-minute timeout.

Each `daypack-v2` listing includes a gallery, color options, a specifications
table, ten reviews, and JSON-LD. Crawlers must combine nested text, decode
named and numeric references in names and prices, and follow encoded links.
Every third heading lacks a closing `</span>`. A stray `</strong>` appears
in the delivery details. An inline script and a comment contain fake
headings, prices, and links. Following either fake link fails the GET check.
Clients parse static HTML without running JavaScript or fetching images.

Retries, robots checks, and persistent storage are off. BLOOD uses its
default session pool at both request limits. The [earlier run at `35e134a`](results/2027-01-02T103455Z-35e134a19e34.final.md)
used the old default with no pool. At four requests, BLOOD now assigns
sessions before starting workers for each batch. Without a pool it reused
workers across batches. The shop sends no cookies.

Python disables its session pool. The [JavaScript client](js/crawl.mjs)
uses Crawlee 4.0.2, which always has a pool. It disables response cookie
saving and fetches with the default HTTP client `impit`, which Crawlee 4
uses if `@crawlee/impit-client` is installed, so the install size includes it.
The runs at `8a79a74` and before used Crawlee 3.18.4 without a session pool.
CheerioCrawler calls htmlparser2's `parseDocument` and then loads the
resulting document into Cheerio. The
[Python client](python/crawl.py) uses Beautiful Soup with `html.parser`.
Rust's `HtmlCrawler` uses reqwest and scraper (html5ever). Like JavaScript,
it keeps a session pool with response cookie saving disabled. It uses
in-memory services and runs on Tokio's multithreaded runtime.
The BLOOD client uses its own tree builder and `pkg/html` for character
references. These timings include the full crawler and its parser choices.
The [Chromium tests](../crawlee/tests/markup/README.md) check more difficult
markup and a wider range of selectors separately.

The BLOOD client permits plain HTTP on loopback, collects rows in memory,
and prints them after the crawl. The other clients print each row from
their handlers. The timer includes output for all four clients.

The pinned toolchain builds the [HTTP example](../examples/shop.blood)
offline in release mode. For concurrency four, the [builder](blood/build.sh)
changes only the temporary copy to accept four and call `run_concurrent`
with `std.tasks.PoolTasks`. BLOOD fetches and parses a batch before handling
its pages in queue order. This uses a fixed limit of four. Adaptive scaling
stays off. JavaScript and Rust set minimum, initial and maximum concurrency
to the requested value. Python sets minimum, desired and maximum to that value.

Compare `fixture_sha256` for the same page count across both reports to
verify identical input. The digest covers sorted paths and their HTML,
each prefixed with its byte length as an eight-byte big-endian integer.
The JSON also records HTML byte counts and the peak number of simultaneous
GETs, from handler entry until the server prepares the response headers.

At a limit of four, the single-page crawl still has only one GET and must
peak at one. For larger crawls at that limit, the server holds back the
first four related products until all four requests arrive. A five-second timeout or a peak
other than four invalidates the run. This wait counts toward wall time.
The check proves overlap once per crawl. Clients can run below the cap
elsewhere, especially at the start and end of the tree.

## Measurement

Each client starts in a fresh process and directory. The harness rotates
the starting order across five runs per size. Each JSON sample includes UTC
timestamps around the meter process for comparison with other jobs' logs.
The meter uses a monotonic clock for elapsed time. The table shows medians
and ranges.

- Wall time includes startup, crawling, extraction, output and shutdown.
  Throughput divides the number of verified pages by that time.
- `first_page_ms` runs from the same start as wall time until the shop starts sending the body
  of `/p/0`, after any configured delay. The meter and the shop use the same monotonic clock.
  This measures startup through the first response. It excludes parsing and extraction.
  Clients buffer output differently, so the first line printed would measure different work.
- Linux `wait4` reports the client's user plus system CPU time and peak RSS.
  The C program forks each client so the Python fixture's memory before
  exec does not inflate the peak. The harness tests this with a 32 MiB
  allocation and checks that a failed process stops the run.
  The meter excludes fixture generation and validation. Server CPU time and
  memory stay outside the client metrics. Wall time includes waiting for the
  server, which shares a four-CPU, 4 GiB container with the crawler.
- Each JSON sample from the pooled server records `harness_cpu_s` separately.
  It measures CPU time in the Python process, including the shop's threads,
  while the parent launches
  the meter, waits for it, and reads its results. It excludes the client,
  page generation, and row validation. The server and client can work at
  the same time, so subtracting this value from wall time would give a
  misleading estimate of client work.
- Install size sums regular files in `node_modules` or the virtual environment's
  `site-packages`, excluding symlinks, bytecode, Node.js and Python themselves.
  For BLOOD and Rust it counts the release executable, including any linked runtime
  code. `total_mib` adds the client script and runtime for JavaScript and Python. It counts
  the Node executable, or the Python executable, libpython and the standard library without
  global site packages. Both measures exclude compilers, system libraries and container layers.
  Sizes use binary MiB. BLOOD builds a separate executable at each request limit.
- `runner_image_bytes` in the final JSON comes from the container engine's image inspect
  `Size` field. All four clients share this runner image. It includes the fixture, JavaScript,
  Python and Rust. The launcher streams the BLOOD executable and the meter into temporary
  storage at run time. Use `total_mib` for client comparisons.
- The report records architecture, kernel, CPU quota and memory limit as
  seen by the container. Host background load and filesystem caches can vary.
