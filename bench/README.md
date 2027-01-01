# Local crawl benchmark

From a clean checkout, run these commands separately. Both request limits
use the same threaded server and the same product pages.

```sh
bench/run.sh --smoke
bench/run.sh --smoke --concurrency 4
bench/run.sh --concurrency 1
bench/run.sh --concurrency 4
```

The smoke tests check the validator and run each client on 31 pages. The
default limit is one. At that limit the smoke test also runs the five-product
HTTP example. Each full command measures five runs per client at two sizes
for 30 samples. Keep other work off the VM while timing.

The runner uses Podman by default. Set `CONTAINER_ENGINE=docker` to use Docker.
The build downloads the images and dependencies. The measurement container
has no external network. The launcher saves the raw JSON and Markdown under
`bench/results/<UTC timestamp>-<commit>`.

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
links 1,000 or 10,000 products on loopback. Each crawler starts at the root,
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

Retries, session pools, robots checks, and persistent storage are off.
The JavaScript client uses the last 3.x API so it can disable
sessions. The Python client uses BeautifulSoup with the Python HTML parser.
This workload measures a small local site and excludes public network latency.

The BLOOD client permits plain HTTP on loopback, collects rows in memory,
and prints them after the crawl. The other clients print each row from
their handlers. The timer includes output for all three clients.

The pinned toolchain builds the [HTTP example](../examples/shop.blood)
offline in release mode. For concurrency four, the [builder](blood/build.sh)
changes only the temporary copy to accept four and call `run_concurrent`
with `std.tasks.PoolTasks`. BLOOD fetches and parses a batch before handling
its pages in queue order. JavaScript and Python set minimum, desired, and
maximum concurrency to the requested value.

Compare `fixture_sha256` for the same page count across both reports to
verify identical input. The digest covers sorted paths and their HTML,
each prefixed with its byte length as an eight-byte big-endian integer.
The JSON also records HTML byte counts and the peak number of simultaneous
GETs, from handler entry until the server prepares the response headers.

For each concurrent crawl, the server holds back the first four related
products until all four requests arrive. A five-second timeout or a peak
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
- Linux `wait4` reports the client's user plus system CPU time and peak RSS.
  The C program forks each client so the Python fixture's memory before
  exec does not inflate the peak. The harness tests this with a 32 MiB
  allocation and checks that a failed process stops the run.
  The meter excludes fixture generation and validation. Server CPU time and
  memory stay outside the client metrics. Wall time includes waiting for the
  server, which shares a four-CPU, 4 GiB container with the crawler.
- Install size sums regular files in `node_modules` or the virtual environment's
  `site-packages`, excluding symlinks, bytecode, Node.js and Python themselves.
  For BLOOD it counts the release executable, including any linked runtime
  code. All sizes exclude the compiler, system libraries and container images.
  Sizes use binary MiB and stay constant across runs.
- The report records architecture, kernel, CPU quota and memory limit as
  seen by the container. Host background load and filesystem caches can vary.
