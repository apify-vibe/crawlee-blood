# Four clients on product pages

Use `bench/catalog.sh --test` for the offline checks or `bench/catalog.sh --test-full` for the same checks
with 10,000 local pages per client. Both run in containers with only loopback access. Building the images for
the first time needs the same dependencies as [the local benchmark](README.md). Nothing deploys an Actor.

## What a result means

Each size uses the same fixed list of paths for all four clients, one client process at a time. Each product
must return 200 at its original URL, with a nonempty first `title` and first `h1`. We collapse whitespace and
compare the two fields by path, in any arrival order. For TestingURL we check agreement across clients and
distinct products. For the hosted store we also check every row against the source data. The JSON includes
the manifest and field digests, errors and missing counts. Compare speeds only when `correct` is true.

Wall time includes starting a process, fetching, parsing, pacing and exiting. Throughput divides successful
pages by wall time. The same meter as the local benchmark records each client's user and system CPU time
in seconds (`cpu_s`) and peak resident memory in MiB (`peak_rss_mib`). Both exclude the runner and store,
and both are null if the process times out or exits unsuccessfully. Amazon reports availability only.
The shared policy check and list preparation happen before timing. Each size runs once.
Service load, cache warming and client startup can change the order. The clients use their own HTTP stacks.
BLOOD uses up to four workers with a fresh context per page so it can stop issuing work on a block.
The [local comparison](README.md) decides whether four requests beat one.

## Before running on a network

Only the operator with permission to run the comparison should use `--live`. Review the current rules for
the selected site first. Start from the approved clean commit. Each invocation first runs the short offline
tests, then uses a separate container with no host mounts or credentials. Reports go to
`bench/results/<UTC>-<revision>.catalog-<site>.json`. Use a clean checkout for each site. A failed
preflight stops before product requests. A partial comparison saves a report and exits unsuccessfully.

All requests identify the crawler as `CrawleeBlood/1.0 (+https://github.com/apify-vibe/crawlee-blood)`.
The launcher fetches the site's robots.txt once, requires plain UTF-8 text with a user-agent group and checks
all paths and the delay with BLOOD's parser. The clients use direct GETs, no login, no redirects and zero
request retries. A 403, 429 or apparent challenge stops that client for the rest of the site. Requests already
in flight may finish. We also skip larger sizes if a client got no valid pages. Challenge detection looks for
common markers such as CAPTCHA and Robot Check. It can
mistake ordinary text for a block. BLOOD also stops the current size on other errors.

### TestingURL

```sh
bench/catalog.sh --live "$(git rev-parse HEAD)" testingurl
```

[TestingURL](https://testingurl.dev/) invites bulk crawling of its [large catalog](https://testingurl.dev/scraping/large-catalog).
The launcher checks the guidance on the homepage and reads the linked catalog sitemap once. It requires
2,000 distinct product paths. A change to the invitation, URL structure or rate guidance may stop the run.
Use the first 1, 10, 100 and 1,000 sorted paths. The starting client rotates by one place each time.
Four requests at most can overlap. Allow at least 250 ms between starts. The 4,444 product requests
need at least 18½ minutes plus startup, network and policy checks.

### Controlled hosted store

The private Actor serves the same fixed Apache-2.0 data as [fixture.py](fixture.py), seed 1729.
The image build freezes 10,000 daypacks as static pages. No catalog downloads or access to Open Library are needed.
Create a build context from the benchmark revision and inspect it before hosting.

```sh
bench/catalog.sh --package > /tmp/crawlee-catalog.tar
tar -tf /tmp/crawlee-catalog.tar
```

Extract the archive into an empty directory. Its root contains the JavaScript server, fixture, generator, license, notices and
`.actor` directory. Build that directory as a private Actor only with separate authorization. It needs Python
3.13 in the build stage only. The Actor runs on Node.js 22 with no input, secrets or external service.
Start with 1 GB of RAM and a timeout just over two hours.
Use an ordinary run with [the container web server](https://docs.apify.com/sdk/python/docs/guides/running-webserver).
The server listens on `ACTOR_WEB_SERVER_PORT` (default 4321) and exits after two hours. The HTTPS container
URL is reachable by anyone who knows it while the run is active. Only generated pages and robots.txt are
served. Keep the URL out of shared results. Running the Actor and transferring data incur platform usage.

Pass the origin from the run, without a trailing slash. The example uses a placeholder.

```sh
bench/catalog.sh --live "$(git rev-parse HEAD)" hosted https://RUN.runs.apify.net
```

Each client takes paths `/p/0` through `/p/9999` with concurrency four and no added delay.
The store handles 40,000 product GETs plus robots.txt. Allow roughly 250 MB of uncompressed page bodies.
Stop the run when the comparison ends.

### Amazon availability only

Only use this mode if Amazon permits these requests and the current terms and robots rules allow them.
`--permitted` records the operator's confirmation. Supply ten distinct permitted public product ASINs as
separate arguments. The runner constructs only canonical `https://www.amazon.com/dp/ASIN` URLs.
There is no discovery or attempt to get past a block.

```sh
bench/catalog.sh --live "$(git rev-parse HEAD)" amazon --permitted "${asins[@]}"
```

One request at a time, five seconds between starts. At most 40 product GETs plus robots.txt.
Amazon client results contain only the client name, success count and block flag. They never enter a speed comparison.
