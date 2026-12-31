# Local crawl benchmark

From the repository root, run `bench/run.sh --smoke` to check a 31-page crawl.
Run `bench/run.sh` from a committed checkout for the full comparison. Podman
fetches the images and pinned dependencies at build time. The measurement
container has no external network. It writes results to stdout and the
launcher saves the JSON and Markdown under `bench/results/<UTC timestamp>-<commit>`.

## Workload

The fixture generates the HTML once per size with seed 1729. A four-way tree
links 1,000 or 10,000 products on loopback. Each crawler starts at the root,
follows the same-host links, extracts the first `h1` and `span.price`, and
writes URL, name and price as a tab-separated row. Each run must produce
every expected row and make exactly one GET per page. The harness stops on
a mismatch, a nonzero exit or a 15-minute timeout.

Concurrency is one. Retries, session pools, robots checks and persistent
storage are off. The JavaScript client uses the last 3.x API so it can disable
sessions. The Python client uses BeautifulSoup with the Python HTML parser.
This workload measures a small local site and excludes public network latency.

## Measurement

Each client starts in a fresh process and directory. The harness rotates
the starting order across five runs per size. The JSON includes every sample.
The table shows medians and ranges. Avoid simultaneous CPU-heavy jobs on the VM.

- Wall time includes startup, crawling, extraction, output and shutdown.
  Throughput divides the number of verified pages by that time.
- Linux `wait4` reports the client's user plus system CPU time and peak RSS.
  Fixture generation, validation and the loopback server are outside those
  measurements. The server and crawler share a four-CPU, 4 GiB container.
- Install size sums regular files in `node_modules` or the virtual environment's
  `site-packages`, excluding symlinks, bytecode, package managers and runtimes.
  It is constant across runs. Sizes use binary MiB.
- The report records architecture, kernel, CPU quota and memory limit as
  seen by the container. Host background load and filesystem caches can vary.
