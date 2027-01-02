# Page titles with an Apify Actor

The [example](../examples/actor.blood) accepts the following input in
`key_value_stores/default/INPUT.json` under the storage directory.

```json
{"startUrls": [{"url": "https://example.com/"}]}
```

The Actor accepts 1 to 100 individual public HTTPS URLs. It visits only the
start URLs, removes duplicate requests by URL without the fragment, and
extracts the title from static HTML. Each successful page adds one
object to the default dataset. For example, a page titled “Example Domain”
would produce this row.

```json
{"url": "https://example.com/", "title": "Example Domain"}
```

Both HTTP Actors use the first nonblank `head > title`. If none exists,
they check `og:title` and then `twitter:title` metadata in the head.
They trim surrounding whitespace and save an empty string if all three
are missing or blank. They ignore SVG icon titles and don't run JavaScript.

The URL reflects redirects. When a page fails, the Actor saves
successful rows and returns a nonzero exit code. A storage error stops
the run. Repeating a run appends new rows,
including rows for URLs seen in previous runs.

The root Actor is named `crawlee-blood-example`. It logs each start URL
without its query or fragment, the number of items saved, and completion.
The [upload filter](../.actorignore) includes the build inputs and Actor
metadata. Keep private values out of URL paths and dataset rows.

## Standalone Actors

Each directory has its own `.actor/`, workspace, lockfile, and upload filter.
Use that directory as the build context. From the repository root, run
`scripts/test-actors.sh` to build the four images and test them offline.
Only the builds need network access for dependencies.

### [HTTP link crawler](../actors/http/.actor/main.blood)

```json
{"startUrls":[{"url":"https://example.com/"}],"maxRequests":5}
```

The crawler visits public HTTPS pages and saves the final URL, title,
and first heading. It follows links only on the host of the original
request, even after a redirect to another host. Set
`maxRequests` from 1 to 100. It counts distinct requests across all seeds
and discovered links, including failed and skipped pages. Redirects and
retries stay within a request. The crawler checks robots.txt and waits
at least 500 ms between request starts on the same host.

The Actor reports failed and postponed requests. A broken discovered
link leaves successful rows intact and doesn't fail the run. A failed
start URL makes the Actor exit with an error after saving successful
rows. A 404 goes straight to the failure handler. Crawlee handles 401,
403, and 429 before the page handler runs.

### [Browser cart](../actors/browser/.actor/main.blood)

```json
{"quantity":3,"unitPriceCents":250}
```

Chromium runs the cart's JavaScript. The Actor reads the rendered body
and saves `{"summary":"Total: 750 cents"}`. Chromium's sandbox is disabled
for this built-in page. The Actor accepts only bounded integers for the
calculation. Keep external URLs, scripts, and HTML out of this example.

### [Browser page text](../actors/browser-pages/.actor/main.blood)

```json
{"startUrls":[{"url":"https://example.com/"}],"maxRequests":1}
```

Supply 1 to 10 public HTTPS URLs. `maxRequests` limits the crawl to 1 to 10
distinct requests across the start URLs and same-host links discovered from
the rendered DOM, including links created by JavaScript. The Actor waits at
least 500 ms between request starts on a host in production and pauses a host
for its `Retry-After` interval on HTTP 429 (from either a page or
`robots.txt`), deferring remaining requests for that host if the pause exceeds
the 30 s rate-limit budget.

Chromium runs as the non-root `blood` user (UID 1000). The Actor tries
Chromium's built-in Linux sandbox first and captures startup stderr in a
bounded 4 KiB circular buffer. When Chromium exits early before DevTools is
ready, the Actor reads at most the final 2 KiB of captured stderr (dropping a
truncated first line), redacts credentials (including quoted values), and
classifies the redacted capture before shortening it to a 512-byte log summary
that preserves the matched sandbox cause line. Only when that capture matches
a specific Linux Chromium sandbox failure reason (`No usable sandbox`,
`sys_chroot`, `Failed to move to new namespace`, SUID/setuid sandbox
configuration or launch failures, `namespace sandbox failed`, or a
`clone(CLONE_NEWUSER)`/`unshare` failure) does the Actor log the bounded,
redacted summary and retry once non-root with
`--no-sandbox --disable-setuid-sandbox`, relying on the Actor container itself
as the OS isolation boundary (similar to running Crawlee with
`disableBrowserSandbox` inside a non-root container such as Apify's `myuser`
browser images). Generic zygote launch or premature-exit errors (including bare sandbox mode
suffixes such as `(namespace sandbox)` or `(setuid sandbox)` without a specific
sandbox failure reason), timeouts, and other Chromium startup errors are not
retried without the sandbox and fail immediately with the bounded, redacted
stderr summary. Note that the first live Apify platform failure had
Chromium's stderr discarded, so the exact platform startup cause was not yet
observed; bounded stderr logging now surfaces it directly.

A non-dumpable three-phase launcher (`prctl(PR_SET_DUMPABLE, 0)`) separates
Actor credentials from browser execution: input fetch (`--get-input`) finishes
before Chromium starts, dataset upload (`--push-data`) runs only after
Chromium exits, and the crawl phase (`--crawl`) and Chromium receive an
explicit minimal environment containing zero `APIFY_*` credentials. Because
the launcher is non-dumpable, `/proc/<launcher>/environ` and
`/proc/<launcher>/mem` return `EACCES` to UID 1000, and input/output pass over
anonymous pipes rather than disk. Chromium stays in the crawl phase's process
group (`PR_SET_PDEATHSIG=SIGKILL`), and `SIGTERM`/`SIGINT` terminates the
phase process group and removes the temporary Chromium profile before exiting.
All browser network egress goes through a local proxy that allows only HTTPS
(`CONNECT`) to public IP addresses and dials verified IPs directly to block
loopback, metadata (`169.254.169.254`), private networks, and DNS rebinding.
CDP request interception enforces egress policy and cached RFC 9309
`robots.txt` rules across navigations, HTTP, JavaScript and meta-refresh
redirects, iframes, and subresources. Note that when `--no-sandbox` fallback
is active, an arbitrary native-code V8 escape is contained by the Actor
container and non-dumpable credential boundary rather than Chromium's
per-renderer seccomp-BPF sandbox.

Each request renders in a disposable `BrowserContext` (downloads denied, no
shared cookies or storage) and extracts the final `url`, rendered `text`, and
links from an isolated V8 world. A single per-page timeout (15 s default)
bounds `robots.txt` lookup, navigation, redirects, subresources, script
execution, and extraction. The Actor rejects rendered text larger than 1 MiB,
saves successful rows before reporting failed or postponed requests with a
nonzero exit code, and fails if no pages were rendered. Offline tests in
`scripts/test-actors.sh` run the full suite under default Podman seccomp with
`--network none --read-only --cap-drop ALL --security-opt no-new-privileges`
(exercising the sandbox-failure fallback path triggered by default seccomp
blocking `chroot`), and also verify the nested Chromium sandbox path with
`scripts/chromium-seccomp.json`.

### [Queue receipt](../actors/storage/.actor/main.blood)

```json
{"url":"https://example.com/","maxChargeMicrousd":0}
```

The Actor reads the input from the default key-value store, adds one URL
to the default platform request queue, and leaves it for a worker to fetch.
It writes the registration ID, URL, and duplicate flag to the default
dataset first. The `OUTPUT` record contains that receipt and a `charged`
flag for the explicit event in this attempt.

Charging is off by default. A positive `maxChargeMicrousd` allows a single
`request-queued` event for a new entry. The amount is in millionths of a US
dollar, up to 10,000 ($0.01). The flat event price plus any
`apify-default-dataset-item` price must fit both this cap and the run's
explicit `maxTotalChargeUsd`. The platform applies the dataset fee when
it receives the row. The Actor only calls the charge API for `request-queued`.

For charging, use a fresh pay-per-event run with no previous charges,
only these events configured, and platform usage covered by the Actor owner.
For a free or unpriced Actor, leave the input limit at zero. The example
rejects per-result pricing and any positive dataset fee with a zero limit.

Queue registration, the dataset write, charging, and the output write are separate
operations. The Actor stops at the first error. After an interrupted run,
check the queue, charges, and stored receipts before retrying. An existing
request won't trigger another explicit charge. A retry can append a
second receipt and incur a dataset fee.

## Offline checks

From the repository root, run `scripts/test.sh actor`. The first build
needs access to the pinned compiler and dependencies. Podman runs the
compiled example and [API probe](../examples/api_probe.blood) in a container
with external networking disabled. The tests use temporary storage, a local
shop, and a loopback API stub. They require no account or credentials.
Only local tests set `APIFY_TEST_LOOPBACK=1`. That mode accepts HTTP on
`127.0.0.1` and disables redirects.

Build the [runtime image](../.actor/Dockerfile) from the repository root
with `podman build -f .actor/Dockerfile -t localhost/crawlee-blood-actor .`.
The image runs the BLOOD executable as UID 1000. The Apify CLI's local
runner expects a JavaScript or Python entry point. Use the test script
for the standalone BLOOD example.

## Dependencies

The [example manifest](../examples/package.blood) pins the SDK and client to
Git commits. Crawlee itself needs neither package. Existing Actors can switch
from `crawlee.Actor` to `apify_sdk.Actor`, and from `crawlee.ApifyClient` and
`crawlee.ActorError` to their equivalents in `apify_client`. To queue a URL,
call `client.add_request(request.url, request.unique_key)`.

## What the runtime does

- [Actor.init](https://github.com/apify-vibe/apify-sdk-blood/blob/34d57701f26fe4836e67d3de5057ab489f3372a4/sdk/actor.blood) reads the run environment. Local runs
  use `APIFY_LOCAL_STORAGE_DIR` or `./storage`. `get_input` reads the default
  key-value store. `ACTOR_INPUT_KEY` or `APIFY_INPUT_KEY` can override `INPUT`.
- `push_data` writes one JSON object at a time. Local files start at
  `datasets/default/000000001.json`. Use one writer per directory.
  The item and dataset metadata are separate atomic writes.
  `exit` closes the Actor and releases the client.
- On the platform, `APIFY_IS_AT_HOME=1` selects the [API client](https://github.com/apify-vibe/apify-client-blood/blob/3c3adace8d54ca2bf0901b0738a7d5f4a2517d45/client/client.blood).
  It requires the run's `APIFY_TOKEN` and the default dataset, key-value
  store and request queue IDs. It reads `ACTOR_DEFAULT_DATASET_ID`,
  `ACTOR_DEFAULT_KEY_VALUE_STORE_ID` and `ACTOR_DEFAULT_REQUEST_QUEUE_ID`
  first, then the corresponding `APIFY_DEFAULT_*` names.
  See [Actor environment variables](https://docs.apify.com/actors/development/programming-interface/environment-variables).
- The client reads and writes JSON records, appends dataset items, and
  adds a URL and unique key to the default request queue. IDs and keys
  accept ASCII letters, digits, hyphens and underscores. The example uses
  an in-memory crawl queue. It does not poll the platform queue.
- The client sends a bearer header only to `https://api.apify.com/v2`.
  It rejects redirects and non-2xx responses and never retries a write.
  See the [API documentation](https://docs.apify.com/api/v2) for the full protocol.

**Experimental only.** BLOOD's cryptography and TLS are unaudited.
Offline tests do not verify platform authentication, live TLS or a hosted run.
