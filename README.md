# Crawlee in BLOOD

Use [Crawlee](https://crawlee.dev) in [BLOOD](https://blood-lang.org) to crawl HTTP pages or render them in Chromium.

## Run the suite

From the root of a clean clone, run `scripts/test.sh` with Bash, Git, and
a running Podman or Docker engine. The first build downloads the toolchain,
Chromium, and dependencies. The tests and examples run offline in containers.

The command runs BLOOD checks, lint, tests, both examples, and a 31-page
[benchmark smoke test](bench/README.md) with BLOOD, JavaScript, Python, and Rust.
The [queue test](scripts/python_queue.py) uses crawlee-python 1.11.9 in the
benchmark image to write a fresh queue for BLOOD to load. The public HTTPS
test stays off.

The suite also runs the [reliability tests](reliability/README.md): soak crawls
against a server that times out, resets connections and cuts pages off, and a
[comparison with both Crawlees](docs/parity.md) on 188 scenarios. It fails for a difference from Crawlee for
JavaScript that [allowed-differences.md](docs/allowed-differences.md) doesn't list, and for a listed one that is gone.
See [compatibility mode](#match-crawlee-in-specific-cases) for the cases where the defaults differ.
`scripts/test.sh reliability` runs only these.

`scripts/test.sh` doesn't include the optional [impit package](#look-like-a-browser-in-tls-and-http2-with-impit).
Run `scripts/test.sh impit` for it, which ends with `OK: impit` if everything passed. Its first run
downloads and compiles Rust packages, and the tests then run offline. Both have to pass before a push.
After a change in `native/impit`, run `scripts/test.sh impit-http3` too.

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

`BrowserCrawler.run` and `rendered_text` require a DNS provider for BLOOD's
proxy and robots.txt checks. `std.sys.Host` supplies it. Programs that list
providers individually need `std.sys.Dns.Live` for live lookups. Chromium
resolves names separately.

## Run the example Actor offline

The [page-title Actor](examples/actor.blood) takes 1 to 100 start URLs,
visits each distinct page, and saves its final URL and title. It uses public
HTTPS by default. For the title, the Actor takes the first nonblank value
from `head > title`, then `og:title`, then `twitter:title`. If all three are
missing or blank, it saves an empty string.

Run `scripts/test.sh actor` for the [local shop and API stub tests](scripts/test_actor.py).
The full suite also runs them. Both use loopback without credentials.
See the [Actor guide](docs/actor.md) for the input, storage layout and limits.
The [example package](examples/package.blood) pins the separate
[Actor SDK](https://github.com/apify-vibe/apify-sdk-blood) and
[API client](https://github.com/apify-vibe/apify-client-blood) to Git commits.
The crawler library itself needs neither package.

Run [`scripts/test-actors.sh`](scripts/test-actors.sh) to build the
[standalone Actors](docs/actor.md#standalone-actors) and test them offline.
The tests cover link discovery, JavaScript rendering, and queue receipts with optional event charging.

### What ran on the Apify platform

At [`a55250e`](https://github.com/apify-vibe/crawlee-blood/tree/a55250ede002cae0fa84ad3104412debe28bb7cf),
the private [browser-pages Actor](docs/actor.md#browser-page-text) saved two pages.
The [platform check](scripts/platform-browser-pages.sh) found the quote followed by
its author on `https://quotes.toscrape.com/js/` in the order produced by page
JavaScript. The check removed the Actor, run and storage afterward.

Chromium couldn't create a Linux namespace on Apify. The Actor retried as a
non-root user with Chromium's own sandbox disabled. The Actor container
provided isolation for this run.

At [`3f25aee`](https://github.com/apify-vibe/crawlee-blood/tree/3f25aeedbbe80cb44bb3223d50ae4a7addc81efd),
the page-title example and all four standalone Actors built and ran successfully as private Actors.
The standalone Actors used Crawlee at `b0ef1df`. The storage run skipped charging.
Those runs didn't test the later changes to proxy selection and browser fingerprints.

## What works

- `BasicCrawler` processes a FIFO queue with normalized URL deduplication (`Request.new`
  normalizes HTTP(S) keys via `normalize_url` and `compute_unique_key`, dropping fragments,
  default ports, trailing slashes, empty queries and `utm_*` parameters and sorting remaining
  query parameters while keeping `Request.url` intact; pass `keep_url_fragment: true` to
  distinguish fragments or `Request.with_key` for an exact custom key; upgrading an existing
  persisted queue can revisit a URL once if its old raw key differs from the normalized key,
  while explicit keys stay unchanged), label routing,
  retries, failure callbacks, and crawl statistics.
- `HttpCrawler` supports custom HTTP requests, redirects, configurable link
  discovery (`enqueue_links` and `enqueue_links_with`), and forefront queue
  placement (`add_forefront` / `add_requests_forefront`). It runs sequentially
  by default. `run_concurrent` fetches and parses in batches of up to 64 pages,
  then runs handlers in queue order. The loaded `page.url` omits the fragment.
  The original `request_url` keeps it. If a valid redirect chain exceeds
  `max_redirects` (10 by default), the crawler uses the normal retry budget
  for requests it can replay.
- Handlers return `RouteError.Permanent` for a failure that no retry can fix.
  `on_retry` runs before each retry and can change the request or stop it.
  `HttpCrawler` doesn't retry an invalid URL, a refused address or a bad certificate.
- `HttpCrawler` can [pace requests by domain](#pace-http-requests-by-domain).
  HTTP 429 pauses that domain and cuts its concurrency. Other domains can
  continue, and the pause doesn't spend a retry.
- Datasets, key-value stores, and request queues run in memory. Call `save` and
  `load` explicitly, or [crawl with checkpoints](#continue-after-a-crash). Use a
  dedicated storage directory because saving replaces the previous dataset and queue files.

### Discover and filter links

`context.enqueue_links(label)` queues every `a[href]` on the host of
`context.request_url`. For more control, use `context.enqueue_links_with`
with `EnqueueLinksOptions`:

```blood
let _ = context.enqueue_links_with(crawlee.EnqueueLinksOptions {
    strategy: .SameDomain
    selector: "nav a[href]"
    include: ["https://shop.example/products/**"]
    include_regex: [r#"(?i)/sale/\d+$"#]
    exclude: ["**/reviews"]
    exclude_regex: [r#"[?&]preview=1(&|$)"#]
    limit: .Some(20)
    label: .Some("PRODUCT")
    user_data: .Some(std.json.Value.parse(r#"{"source":"nav"}"#)?)
    transform: .Some(rewrite_request)
    forefront: true
})
```

- `strategy` accepts `.SameOrigin`, `.SameHostname` (default), `.SameDomain`
  (by the registries in the [Public Suffix List](crawlee/pacing_suffixes.blood), so all of `github.io` is one
  domain), and `.All`. Links inside of a `template` count too. Non-HTTP(S) links (`mailto:`, `javascript:`, `data:`, `ftp:`) and
  missing, empty, or malformed `href` values are always skipped.
- Relative links resolve against `base_url` when set, or `context.page.url`
  (respecting the first `<base href>` element). `strategy` always compares
  against `context.request_url` (before redirects). An invalid CSS `selector`
  returns `0`.
- The new request keeps the strategy in `Request.enqueue_strategy`. If its page redirects to a URL that the strategy
  doesn't allow, compared with the link, the crawler skips it without calling the handler, like both Crawlees.
  Requests from a `SitemapRequestLoader` keep its `enqueue_strategy` in the same way. Requests that you create have
  none until you set it, so they can redirect anywhere.
- A link must pass `strategy` and match at least one inclusion if you gave
  any. Either kind of exclusion wins over both kinds of inclusion.
- `include` and `exclude` match whole resolved URLs with case-insensitive
  minimatch globs. Use `*` or `?` within a segment and `**` to cross slashes.
  For example, change an old `*/reviews` filter to `**/reviews`. Wildcards
  skip leading dots. You can use classes like `[a-z]`, braces like `{red,blue}`
  or `{1..5}`, extglobs like `@(tea|coffee)`, and a leading `!` to negate a
  glob. The crawler trims globs and ignores blank ones.
- `include_regex` and `exclude_regex` search the resolved URL with regular
  expressions. Give the source without delimiters. Use `^` and `$` to anchor
  the match and a leading `(?i)` to ignore case. BLOOD's bounded PCRE engine
  supports lookaround and backreferences. Its lookbehind and backtracking
  limits apply. BLOOD rejects unknown letter escapes such as `\a`, some
  lookbehinds such as `(?<=a+)b`, and references to missing or potentially
  unset groups. A pattern that fails to compile makes the call return `0`.
  If a matcher exhausts its work budget, the crawler skips that URL.
- `transform` (`fn(Request) -> Option<Request>`) runs
  after `label` and `user_data` are applied and can modify or drop (`.None`)
  each candidate before deduplication. A transform that rewrites `request.url`
  owns updating `unique_key` and any host or filter checks for the new URL.
  `limit` counts newly queued requests.
- `forefront: true` (and `RequestQueue.add_forefront` /
  `Context.add_requests_forefront` / `HttpContext.add_requests_forefront`)
  places new requests at the front of the queue, preserving batch order while
  putting later calls ahead of earlier ones. Forefront additions honor
  `max_depth`, roll back cleanly on handler failure, and persist in
  `QueueState.forefront_requests` across `RequestQueue.save`/`load` and
  checkpoints.

### Send a request or stream a download

```blood
let request = crawlee.Request.with_key("https://example.org/search", "search:books")
request.method = "POST"
request.headers.insert("Content-Type", "application/json")
request.payload = .Some(r#"{"query":"books"}"#)
let _ = context.add_requests([request])
```

GET is the default. GET and HEAD reject bodies. POST, PUT, PATCH, DELETE
and OPTIONS accept UTF-8 text via `payload` or raw bytes via `payload_bytes`.
If you omit `Content-Type` from `headers`, text goes out without that header
and raw bytes default to `application/octet-stream`.
Setting both `payload` and `payload_bytes` on one request fails validation.
Queue deduplication still uses the request key, so give different searches
distinct keys. Queue files store headers, text payloads and base64-encoded
binary payloads (in `payload_base64`, omitted for non-binary requests) without
encryption. Keep credentials out of them.

By default, the HTTP crawler skips retries for POST and PATCH. A redirect to a different
origin drops caller headers and fails if it would forward a nonempty body.
With robots enabled the crawler sets its own user agent.

For binary data use [`crawlee.download(request, options, max_bytes)`](crawlee/download.blood)
with a callback that accepts a byte slice and returns `true` to continue.
It delivers up to 16 KiB per call and returns response metadata and the
byte count on success. Discard partial output on error or cancellation.
This standalone operation checks redirects and optional robots rules,
and runs outside the queue, pacing and retry loop.

`download` and `fetch` don't ask for compression. They deliver the bytes as the
server sends them, and `Content-Encoding` in the returned headers says if they are
compressed. Only `fetch` with [impit](#look-like-a-browser-in-tls-and-http2-with-impit) asks
for it like a browser, and then unpacks the answer.

### Match Crawlee in specific cases

`HttpCrawlerOptions.crawlee_compat` defaults to `false`. Setting it to `true`
enables all the changes below together. In these [loopback scenarios](docs/parity.md#safe-by-default-crawlee-compat-mode-matches),
the results then match both Crawlee for JavaScript and Crawlee for Python, except for the last
two in the table, where those two differ.

| Scenario | Default | With `crawlee_compat` |
|---|---|---|
| A POST gets a 500 once | Fail without replaying the POST | Retry the POST |
| A handler sends an extra POST and then returns `HandlerFailed` | Fail the parent request | Retry the parent, which can send the POST again |
| A queued page redirects to another origin | Drop caller headers | Forward custom headers such as `X-Test` |
| A synchronous handler succeeds after its deadline | Roll back the attempt and retry if possible | Accept the result |
| A page redirects to a path disallowed by `robots.txt` | Check the target and skip it | Check only the queued URL and follow the redirect |
| The same redirect with a gzip-compressed `robots.txt` | Unpack the rules and skip the target | Unpack the rules but check only the queued URL |
| A proxy answers a plain HTTP page with 407 | Count it as a refusal and retry, with another proxy if there is one | Give the proxy's error page to the handler, like Crawlee for JavaScript. Crawlee for Python fails the request |
| A page gets a 429 | Pause the host as long as `Retry-After` asks for and keep the retries | Retry at once, before other requests, and count it as a retry, like Crawlee for JavaScript |

The [compressed pages table](#compressed-pages) covers the other four cases.

**Without the pause, a server that is overloaded gets the next request at once.** If you set
`same_domain_delay_ms` or any of the `throttling` options, the crawler pauses in compatibility mode too. Crawlee for
JavaScript does the same with `sameDomainDelaySecs` or a `ThrottlingRequestManager`. A 429 for `robots.txt` counts as
a site without rules in this mode.

**A retry can repeat a write.** A server may have created an order before
returning 500. POST retries require `HandlerFailed` or a 429, and remaining
`max_request_retries`. PATCH and interrupted writes keep their usual safeguards.

**A redirect can expose custom headers to another site.** Keep credentials
out of custom headers. The transport still strips `Authorization` and `Cookie`
on a change of origin and refuses to forward a nonempty body. Downloads and
`send_request` keep their usual redirect checks.

### Compressed pages

`HttpCrawler` asks for `gzip`, `deflate`, `br` and `zstd` and [unpacks](crawlee/decompress.blood)
pages and `robots.txt` before decoding the text, with and without a proxy.
Handlers see the headers without `Content-Encoding` and `Content-Length`,
which describe the compressed bytes. An answer without a body keeps both. An
`Accept-Encoding` header on the request replaces the default. A request with a
`Range` header asks for none.

| Answer | What happens |
|---|---|
| Cut off or damaged | The attempt fails and is retried |
| Other bytes after a complete `gzip` page | They are ignored, unless they look like another, damaged part of the page |
| Larger than `max_decoded_bytes`, before or after unpacking | The request fails at once. Reading and unpacking stop at the limit. A refusal such as 429 still counts by its status |
| More than five codings at once | The request fails at once |
| Another coding, such as `compress`, or a malformed `Content-Encoding` | The handler gets the body as it came, with both headers. A `robots.txt` like that allows nothing, and the request fails at once |

The statistics count the status of these answers too.

The following decoding rules apply to queued pages and extra requests from handlers.
The crawler always uses the default decoding rules for `robots.txt`.

| Page | By default | With `crawlee_compat` |
|---|---|---|
| A `gzip` file in several parts | All parts are read | Only the first part is read, so the page ends early |
| `Content-Encoding: x-gzip`, `GZIP` or `identity, gzip` | The same as `gzip` | The handler gets the compressed bytes as text |
| Several codings, such as `deflate, gzip` | Up to five are undone, and more are refused | The handler gets the compressed bytes as text, however many there are |
| `deflate` without the zlib header | It is read | The attempt fails and is retried |

Sitemap requests ask for the same codings. `max_decompressed_bytes` is their limit, and a
sitemap with an unknown or malformed coding is read as it came.

By default a page can have any size, as in Crawlee for JavaScript. **Set `max_decoded_bytes` if you crawl
sites that you don't trust**, because a compressed page of 10 MB can unpack to 10 GB and fill the memory. It limits
the bytes on the wire and the unpacked ones. A `robots.txt` never has more than 8 MiB.

`timeout_ms`, 30 seconds by default, is the limit for a page with all its redirects and its body. Your handler has
[its own limit](#limit-the-time-of-a-handler).

A `deflate` answer without the zlib header works too. Like `br`, it has
no checksum, so damage in it can go unnoticed. If its first two bytes look like a zlib
header, it's read as zlib and counts as damaged. The format allows such bytes, but
compressors don't write them.

### Send an extra request from a handler

Every crawler supports extra HTTP calls from inline handlers (`run_sequential_with_handler`,
`run_with_handler`, `run_with_handler_and_checkpoints`, `run_autoscaled_with_handler`,
`run_autoscaled_with_handler_and_checkpoints`) and from capability-bearing service layers
(`HttpHandler`, `BasicHandler`, `BrowserHandler`) via `run*_with_service*` in
[`crawlee/send_request.blood`](crawlee/send_request.blood). Stored `Router` functions remain
pure because BLOOD functions must declare their services in `needs`; an inline handler or
service layer can delegate pure labels to `crawler.dispatch(request, mut context)`.

```blood
let stats = crawler.run_sequential_with_handler(mut context) { _request, visit =>
    let result = try visit.send_request(crawlee.Request.new("https://example.org/details"))
    let details = result?
    visit.push_data(std.json.Value.Str(details.body.clone()))
    .Ok(())
}
```

Use `visit.send_request_with(SendRequestOptions { ... })` on `HttpContext`, or
`context.send_request` / `context.send_request_with` on `Context` in `BasicCrawler` and
`BrowserCrawler`, to inherit the active request's URL, headers, proxy, robots cache, and
session while overriding individual fields (`url`, `method`, `headers`, `payload`,
`payload_bytes`, `timeout_ms`, `max_redirects`, `follow_redirects`, `use_session_pool`,
`proxy_url`, `direct`, or `client`). Changing the method to GET or HEAD without setting a
body drops any inherited payload.

The call uses the page's proxy and session cookies, including cookies set by earlier calls.
It returns a separate `Page` and uses the same address rules and
timeout as a page fetch. Even in compatibility mode, it drops custom headers
on cross-origin redirects and checks each target when robots rules are on. If you send a GET,
check `page.status` yourself. A 5xx response returns a page so the handler
can decide whether to fail the attempt. [Proxy refusals](#use-proxies) still
fail, as do 5xx responses to writes that redirect to GET.

Extra calls run immediately, outside queue limits, pacing, and statistics.
They have no separate retries. Returning the error from the handler applies
the parent request's retry rules, including a pause on the parent's host for
`RateLimited`. By default, once you send a POST or PATCH, the crawler won't retry the
parent. Rolling back handler writes can't undo HTTP calls or cookie changes.

### Choose browser headers for an HTTP request

Use a [browser fingerprint](crawlee/fingerprint.blood) to generate a fresh
map of `User-Agent`, `Accept` and `Accept-Language` headers for a new request.
For just the user-agent string, call `profile.user_agent()`.

```blood
let profile = crawlee.BrowserFingerprint.FirefoxLinux
let request = crawlee.Request.new("https://example.org/")
request.headers = profile.headers()
request.headers.insert("Accept-Language", "cs")
let _ = context.add_requests([request])
```

Assigning the map replaces existing headers. To fill only missing headers
on pages and `HttpContext.send_request` calls, enable session headers instead.

```blood
let options = crawlee.HttpCrawlerOptions {
    session_pool: .Some(crawlee.SessionPoolOptions {
        fingerprint: .Some(crawlee.BrowserFingerprint.FirefoxLinux.fingerprint())
    })
    use_fingerprint_headers: true
}
```

By default, each new session picks one of 12 profiles at random and keeps
it for its lifetime. Set `fingerprint` to give new sessions the same hints.
You can also supply a `SessionFingerprint` with just a browser, platform, or
device. The crawler uses the first matching profile in the
[profile list](crawlee/fingerprint.blood). Empty or incompatible hints
add no headers.

In an HTTP handler, `if visit.session is .Some(session)` gives you a copy.
Read its hints with `session.fingerprint()`. To change the session itself,
call `visit.set_session_fingerprint(.Some(profile.fingerprint()))`. Extra
requests and later pages on that session use the new hints. Requests
already in flight keep their original headers.

Session headers are off by default. When enabled, explicit request headers
take precedence. By default, a redirect to another origin, even from HTTP
to HTTPS on the same host, drops all three headers. Queued pages in
compatibility mode can forward them. With robots enabled, the crawler
sends `User-Agent: CrawleeBlood`. The profiles use fixed sample versions
and leave the TLS handshake, HTTP transport, and Chromium unchanged.

### Look like a browser in TLS and HTTP/2 with impit

Sites can tell a crawler from a browser by its TLS handshake and its HTTP/2 settings. BLOOD's own
transport has no option for either. [impit](https://github.com/apify/impit) has: it sends what
Chrome or Firefox would, and it's the default HTTP client of Crawlee for JavaScript.

impit runs native Rust code with your program's permissions. BLOOD can't check that code.
impit includes its own TLS implementation and more than 200 Rust packages.
Without impit, Crawlee uses no native code and builds without Rust.

```blood
provide { std.sys.Host, std.tasks.PoolTasks, http.DnsLookup, crawlee_impit.Native } {
    let impit = crawlee_impit.start()?
    defer impit.stop()
    let options = crawlee.HttpCrawlerOptions {
        native_transport: .Some(impit.transport())
    }
    // Make the crawler with these options and run it in here.
}
```

Each session looks like one version of its browser for as long as it lives, also after a restart:
Chrome 100 to 142 or Firefox 128 to 144. Edge and Safari sessions look like Chrome, as in Crawlee.
impit also sends the headers of that version, so leave `use_fingerprint_headers` off. Headers of a
request win over them. Without a session pool every page looks like Chrome 142.

`crawlee_impit.Options` can set one browser for all requests, more headers, a local address, a
second try without a browser, and `ignore_tls_errors`, which accepts every certificate.

To build it, run `scripts/test.sh impit`. That compiles [`native/impit`](native/impit) in a container
with the revision of impit that Crawlee for Rust uses,
`de686e2df9f15c155df87856933e1defd40b455c`, and tests it offline. [`Cargo.lock`](native/impit/Cargo.lock)
pins everything else. For your own program, install `libcrawlee_impit.so` from that build in
`/usr/local/lib`, add the package `crawlee_impit` to your workspace, and depend on it with
`allow_ffi: true`. This works on Linux only so far.

- The library listens on two ports of 127.0.0.1 until `stop`. Both want a random key, which stays in
  the process. The crawler sends its requests to one. The other makes the connections.
- **The crawler still decides where a request goes.** It looks up the host, refuses plain HTTP and
  private addresses unless `client` allows them, and hands impit the addresses. impit can't connect to
  any other. If a later lookup gives other addresses, impit opens a new connection, even while an old
  one is still open. The exception is a proxy with `https://`: impit looks up its name again, because
  it needs the name for the certificate.
- Redirects, cookies, sessions, proxies, retries and robots.txt work as before. robots.txt is read
  through impit too, as the browser of the session that gets the page. With robots rules on, both still say
  `User-Agent: CrawleeBlood`, the name that the rules are checked for. Crawlee for Rust sends the browser's user
  agent instead.
- `crawlee.fetch` takes the transport as its last argument, looks like Chrome 142 and unpacks the answer.
- Sitemaps have a `native_transport` of their own, in `SitemapOptions` and `SitemapDiscoverOptions`. They look
  like Chrome 142 too and still say `User-Agent: CrawleeBlood`.
- `download` uses the `native_transport` of its options and looks like Chrome 142 as well, except that it asks for
  no compression. With `tls_bypass_transport`, only HTTPS hops through a proxy with `ignore_tls_errors: true`
  route through impit (without a browser fingerprint). In both modes, the sink gets the bytes while they arrive,
  as without impit.
- Pages are unpacked by BLOOD, with the same limits and the same `crawlee_compat` rules as without impit. The
  build turns unpacking in impit off through a [small patch](native/impit/patches/impit-client-hook.patch).
- **HTTPS requests with different browser fingerprints can delay each other.**
  impit shares HTTP/2 settings across the process. A Firefox request can wait for a Chrome request
  to receive its response headers. This wait counts toward `timeout_ms`.
  HTTPS requests with matching settings can run together, but a second Chrome request
  queues behind a Firefox request that's already waiting. Plain HTTP skips this queue.
- The fingerprints are impit's, and they aren't perfect. Its Chrome 124 sends no GREASE values, unlike
  its other Chrome versions for sessions.
- **HTTP/3 is off by default.** Build the library with `scripts/test.sh impit-http3` and enable it
  with `crawlee_impit.Options { http3: true }`. Proxied requests never use HTTP/3.
  The [Rust loopback tests](native/impit/src/http3_tests.rs) check that a direct request switches
  to HTTP/3 after the server advertises it in `Alt-Svc` and connects only to approved addresses.
  impit also asks the system's DNS servers for HTTPS records. The tests don't cover discovery
  through those records or what happens when a firewall blocks UDP.
  Don't rely on automatic fallback to HTTP/2.

### Extract text and structured data

Use the [parsed document](crawlee/html/html.blood) in an `HttpCrawler` handler.
As in Crawlee for JavaScript, the crawler takes pages sent as `text/html`, `application/xhtml+xml`, `text/xml`,
`application/xml` or `application/json`. Any other type fails the request without a retry. List more in
`additional_mime_types`, such as `["text/plain"]`, or `["*/*"]` for all. If the server sends no valid
`Content-Type`, the extension in the URL decides, and without one the page is refused, also an empty 204. XML types are parsed as
XML, everything else as HTML.

If a site doesn't say which encoding its pages have, set `suggest_response_encoding`, such as `.Some("windows-1250")`.
It replaces the default of UTF-8. If the site says something wrong, `force_response_encoding` decides for all pages.
A label that nobody knows fails the pages that need it.
For saved HTML, start with `crawlee.html.parse(source)`.

```blood
let text = context.page.document.to_text()
let graph = context.page.document.parse_open_graph()
let items = context.page.document.extract_microdata() ?? []
let blocks = context.page.document.extract_json_ld()
```

- `to_text()` returns body text with line breaks between blocks and tabs after
  table cells. It preserves whitespace inside `pre`, then trims both ends of
  the result. It skips scripts, styles, and templates. If the source omits
  `<body>`, it includes the title too.
  For XML, use `crawlee.html.parse_xml(source).to_text()`. Tag names keep
  their case, so `<br/>` adds a line break and `<BR/>` does not. The HTTP
  crawler selects this mode for XML media types, including XHTML. If the
  media type is missing or invalid, the crawler uses XML for `.xml`,
  `.xhtml`, and `.xht` paths and HTML for `.html` and `.htm` paths.
  BLOOD visits nested `body` elements once to bound the output size.
- `parse_open_graph()` returns a JSON object with the built-in crawlee-rs
  fields. For example, `og:image` and `og:image:width` become
  `{"image":{"imageValue":"photo.jpg","width":"640"}}`.
  To add fields, call `parse_open_graph_with` with a list of
  `crawlee.html.OpenGraphProperty` values. Set `name` to the full metadata
  name, such as `twitter:card`, and `output_name` to the JSON key you want.
  Use `children` for nested fields. Built-in fields take precedence when
  present. The helper raises `OpenGraphLimit` above 32 levels, 100,000
  custom fields and matched values combined, or 16 MiB of custom keys,
  names, and matched content.
- `extract_microdata()` returns top-level JSON items with `properties` and
  optional `type` and `id`. It follows `itemref`, keeps nested items under their
  property names, and leaves relative URLs intact. Both Open Graph and microdata
  keep repeated values in arrays in document order.
- `extract_json_ld()` returns one JSON object or array per valid inline
  `application/ld+json` script. It skips malformed blocks and preserves
  duplicates and `@graph` without fetching external contexts.

The [microdata reader](crawlee/html/microdata.blood) reports `MicrodataLimit`
if expansion exceeds 32 item levels, 100,000 items and property values combined,
1,000,000 node visits, or 16 MiB of names, references, and values before
whitespace collapse. Each repeated visit counts, even when several items
reference the same subtree. The example uses an empty list on failure.
See the [loopback test](crawlee/tests/page_data_tests.blood) for how to save the results.

### Extract contacts and social profiles

In an HTTP handler, call `context.page.parse_handles()` to reuse the parsed
document. For saved HTML, use `crawlee.html.parse_handles_from_html(source)`.
If you also need the document and its plain text, use
`crawlee.html.parse_handles_from_html_with_data(source)`.

```blood
let result = crawlee.html.parse_handles_from_html_with_data(
    "<a href='mailto:team@example.org'>Email</a> <p>Call 212-555-0100</p>"
)
assert result.handles.emails == ["team@example.org"]
assert result.handles.phones.is_empty()
assert result.handles.phones_uncertain == ["212-555-0100"]
```

- `emails` includes recipients from `mailto:` links and addresses in individual
  text nodes, including scripts. An address split across elements won't match.
- `phones` comes from `tel:`, `telephone:`, `phone:`, and `callto:` links.
  `phones_uncertain` contains possible numbers from `to_text()`. Check these
  before using them. A long product ID can look like a phone number.
- The [profile matcher](crawlee/html/profile_match.blood) scans the original
  markup, including comments. It returns `linked_ins`, `twitters` (including X),
  `instagrams`, `facebooks`, `youtubes`, `tiktoks`, `pinterests`, and `discords`.
  Some matches include videos, boards, or invitations. A LinkedIn URL ending
  in `/in/example/details/` stops at `/in/example/`.

Each list keeps the original case and formatting, sorts the matches, and
removes exact duplicates. The extractor makes no requests to verify matches.

The [contact scanner](crawlee/html/contact_match.blood) limits quoted email
names to 256 bytes and accepts only IPv4 addresses in brackets. It skips
template contents when reading links and text. The profile scanner treats
host dots literally, skips overlapping matches, and rejects overlong IDs.
It looks for a YouTube video ID within the first 8,192 bytes of the query.

### Keep retries from duplicating rows

All three crawlers roll back a failed handler's in-memory dataset appends,
key-value writes and newly queued requests. The handler can read its writes
while it runs. A successful sibling in the same HTTP batch keeps its results.
The `on_retry` callback has its own transaction. Returning `Skipped` or
`Critical` also rolls back the handler or callback's writes, so resuming
a stopped request won't duplicate a row. Writes from `on_failed` stay.

A crawler can't run inside a handler or callback on the same context. Such a
run returns at once without requests. Add the requests instead.

Use the storage methods on the supplied context. Replacing the whole context
or a storage object bypasses this protection. File writes, API calls and other
external effects need their own safeguards against duplicates.

### Give one request its own options

```blood
let order = crawlee.Request.new("https://example.org/search")
order.method = "POST"
order.payload = .Some(r#"{"page":2}"#)
order.use_extended_unique_key()
order.max_retries = .Some(5)
```

- `max_retries` counts instead of the crawler's `max_request_retries`. With `no_retry` the first failure is the last,
  also if `on_retry` sets it. `on_failed` then gets the request as `on_retry` left it. Neither makes a POST go out again that wouldn't otherwise, and a pause after a 429 still
  costs no retry.
- `use_extended_unique_key()` puts the method and a hash of the payload into the key, so the queue takes several forms
  for one URL. Call it after setting both.
- With `always_enqueue` the queue takes the request even if it knows the URL. It puts 17 characters in front of the
  key. This works everywhere, also in handlers and in the `transform` of `enqueue_links_with`. Only a `RequestList`
  refuses it, because it is filled before there is a queue. Call `request.draw_key()?` for a seed instead, which puts
  a random id in front of the key.
- With `skip_navigation` the handler runs without a page. In an `HttpCrawler` `page.status` is 0 and `page.body` and
  `page.document` are empty, in a `BrowserCrawler` the text is empty. The request still gets a session and a proxy and
  is skipped if robots.txt forbids its URL.

Checkpoints save all of this in the fields that Crawlee for JavaScript uses. JavaScript has the last option too, but
fails the request if its handler reads the response.

### Handle a failed attempt

All three crawlers accept these `RouteError` variants from a request handler.

- `Session` uses the request's retry budget. Unless the [session pool](#keep-cookies-and-change-sessions) is off,
  `HttpCrawler` and `BrowserCrawler` retire the session, so the next attempt gets
  another one. Otherwise use `on_retry` to replace session information.
- `Skipped` marks the request handled and increments `requests_skipped`.
- `Critical` stops dispatch and sets `CrawlStats.critical_error` to the message.
  Interrupted requests stay queued unless the HTTP crawler already started a
  POST or PATCH. Those writes may have reached the server. The crawler counts
  each as failed and calls `on_failed` with `Permanent`. Check the server
  before resubmitting them.

You can also return `Skipped` or `Critical` from `on_retry`. Both bypass
`on_failed` except when `Critical` interrupts a started HTTP write, as above.
Other errors from `on_retry` end the request and go to `on_failed`.
If you match every variant, add the three new cases. `CrawlStats` and
`BrowserRun` now own the error message, so they no longer implement `Copy`.

### Hear about skipped requests

Set `on_skipped` to learn which requests a crawler leaves out, like `onSkippedRequest` in Crawlee for JavaScript:

```blood
fn note_skipped(request: crawlee.Request, reason: crawlee.SkipReason, mut context: crawlee.Context) {
    context.push_data(.Str("${request.url}: $reason"))
}

crawler.on_skipped(note_skipped)
```

- `RobotsTxt`: robots.txt forbids the page, or one that it redirects to.
- `Redirect`: the page redirects to a URL that the strategy of its link doesn't allow.
- `Filters`, `Transform` and `Limit`: `enqueue_links_with` left the link out because of its strategy or patterns,
  its `transform` or its `limit`.
- `Limit`: `max_requests` ended the run first. The request stays in the queue for another run.
- `Depth`: the request would be deeper than `max_depth`.
- `Manual`: a handler or `on_retry` returned `RouteError.Skipped`. The reason has its message.

The crawler calls it after the handler ends, also after one that fails. The retry then reports the same links again.
What the callback adds to the queue isn't reported.

### Run hooks around the navigation

Hooks run before and after `HttpCrawler` loads a page, like `preNavigationHooks` and `postNavigationHooks` in Crawlee
for JavaScript:

```blood
fn add_token(mut context: crawlee.NavigationContext) -> Result<(), crawlee.RouteError> {
    context.request.headers.insert("X-Token", "abc")
    .Ok(())
}

fn refuse_empty(mut request: crawlee.Request, mut context: crawlee.HttpContext) -> Result<(), crawlee.RouteError> {
    if context.page.body.is_empty() { return .Err(.HandlerFailed { message: "${request.url} is empty" }) }
    .Ok(())
}

crawler.add_pre_navigation_hook(add_token)
crawler.add_post_navigation_hook(refuse_empty)
```

- A hook before the navigation gets the request, its session and its proxy. robots.txt allows the page by then. It can
  change the method, the headers, the payload, the label and `user_data`. The handler and later attempts see these
  changes. A hook that changes the URL or the key fails the attempt.
- `context.request.skip_navigation = true` calls the handler without loading the page. It skips the other hooks too.
  If a hook after the navigation sets it, the handler gets an empty page, and nobody judges the status.
- A hook after the navigation also gets pages whose status is an error, and can put another page in `context.page`.
  The crawler judges the status after the last hook.
- Hooks run one after the other, in the order in which you added them. An error fails the attempt like an error of the
  handler, and what the hooks wrote is undone.
- The hooks and the page share `timeout_ms`. A hook before the navigation can add time with `extend_timeout`, one after
  it with `context.crawl.extend_handler_timeout`. BLOOD can't interrupt a hook, so one that takes too long fails the
  attempt when it returns.

#### Use the open page in a browser hook

The hooks of `BrowserCrawler` get the open tab, so they can set cookies, run JavaScript or solve a challenge:

```blood
let run = crawler.run_with_inline_hooks(mut context, { page, request, _ =>
    try {
        page.set_cookie(request.url, "consent", "yes")?
        page.add_init_script("window.isCrawler = true")?
        page.wait_until = .DomContentLoaded
    }
}, { page, _, _ =>
    try {
        if page.status() == .Some(403) { page.reload()? }
        let _ = page.evaluate("document.querySelector('#more')?.click()")?
    }
}) { request, text, inner =>
    inner.push_data(.Str("${request.url}: $text"))
    .Ok(())
}?
```

- `evaluate` returns the value of the script as JSON and waits for a promise. `send` takes any command of the
  [Chrome DevTools Protocol](https://chromedevtools.github.io/devtools-protocol/).
- `reload` and `goto` load a page in the same tab, and its status replaces the one before.
- `wait_until` ends the navigation at `.Load` (default), `.DomContentLoaded` or `.NetworkIdle`.
- The hooks and the page share ten seconds. `page.extend_timeout` adds more.
- The session keeps the cookies that a hook sets. Init scripts count for one attempt.
- To keep the stored page handler, provide a layer for `BrowserHooks` and call `run_with_hooks`, or
  `run_with_hooks_and_checkpoints`.

### Choose which answers are errors

By default `HttpCrawler` and `BrowserCrawler` try a page again after status 500 and above, and after 401 and 403,
which also retire the session. The handler gets every other status, 404 too. Four options change that, with the
meaning they have in Crawlee for JavaScript:

```blood
let options = crawlee.HttpCrawlerOptions {
    ignore_http_error_status_codes: [503]
    additional_http_error_status_codes: [404]
    blocked_status_codes: [401, 403, 429, 451]
    retry_on_blocked: true
}
```

- `ignore_http_error_status_codes` gives the handler the pages of these server errors.
- `additional_http_error_status_codes` makes more of them errors, which are tried again. They win over the ignored ones.
- `blocked_status_codes` replaces the list of those that retire the session. Without 403 in it the handler gets
  such a page.
- `retry_on_blocked` also looks for pages that Cloudflare, AWS WAF, Google or Incapsula show instead of the real one.
  They count as blocked with any status.

A 429 always [pauses its host](#pace-http-requests-by-domain), whatever the lists say. Only with `crawlee_compat`, and
without a delay or `throttling` options of your own, the lists decide about it too. With such options a 429 costs the
session nothing. Without them it retires the session if 429 is on the blocked list and not an additional error.
Extra requests of a handler keep the defaults.

### Limit the time of a handler

Set `request_handler_timeout_ms` in `HttpCrawlerOptions` or, for `BasicCrawler`
and `BrowserCrawler`, in `CrawlerOptions`. The default is 60,000 (60 seconds),
as in Crawlee. Zero means no limit.

`BasicCrawler.run` needs a clock for it, and a random source for its sessions. Use
`provide { std.sys.Clock.Live, std.sys.Random.Live }`. Each attempt starts with a fresh limit.
Call `context.extend_handler_timeout(500)` to add half a second, or
`visit.crawl.extend_handler_timeout(500)` in an HTTP handler. Extensions add
up and never carry over to a retry. Zero stays unlimited.

**For a hard deadline, use `run_isolated` with a live clock.** It runs a trusted
executable for each attempt. If the worker hangs, the crawler stops its process
group, reaps it, and continues. A timeout counts as `HandlerFailed`. The crawler
undoes rows, key-value writes, and queued requests, then retries within the
request's budget. External effects such as a POST can't be undone.

```blood
let command = std.sys.command("/opt/my-crawler/handle-page")
let stats = crawler.run_isolated(mut context, command)
```

All three crawlers accept a command in place of their usual handler.
Supply `std.sys.SystemProcess` in addition to the usual services. HTTP also
needs `std.tasks.Tasks` and accepts a fourth argument for concurrency.
The browser returns a `BrowserRun` and can fail just as in `run`.

The [worker protocol](crawlee/handler_process.blood) uses one JSON object
per line. Read stdin through EOF before writing to stdout. The input has
`request` (including headers and payload) and `body` (decoded HTTP body,
rendered browser text, or an empty string for Basic). The executable inherits
the caller's environment by default. Give it only data it may read.

Each output line requests one operation. Flush extensions before the deadline.

```jsonl
{"extend_ms":500}
{"row":{"title":"First page"}}
{"set":{"lastPage":1}}
{"enqueue":{"url":"https://example.org/2","uniqueKey":"page-2"}}
```

Exit with code 0 to commit. A nonzero exit, malformed output, a missing final
newline, or more than 8 MiB of output fails the attempt. The crawler discards
stderr. Keep the command's own timeout at zero so extensions can take effect.

**In-process callbacks must return.** BLOOD 0.0.29 waits for cancelled tasks
to finish. A synchronous infinite loop in a router or inline callback still
blocks the crawl. Inline handlers with a clock can poll
`context.handler_timed_out()`. By default a late success rolls back and counts
as a timeout. With `crawlee_compat`, the HTTP crawler accepts a synchronous
handler's late success. Explicit errors still roll back, and the isolated
handler process still has a deadline.

- The limit includes extra requests made inside the handler. Fetching, parsing
  and rendering the initial page and waiting for the rest of a batch don't count.
- An error that comes late keeps its meaning. `Critical` still stops the run,
  `Skipped` still skips the request, and `Permanent` isn't retried.
- `on_retry` and `on_failed` have no limit. Crawlee for JavaScript and Python
  stop waiting for theirs after twice the handler's limit, but at least 5 minutes.
- Crawlee for JavaScript and Python can only stop waiting while a handler awaits
  something. Both accept a [late synchronous success](docs/parity.md).
  `HttpCrawler` accepts it only in compatibility mode.

### Keep cookies and change sessions

All three crawlers have a session pool, as in Crawlee for JavaScript. Set `session_pool` to change its limits,
or to `.None` to turn it off:

```blood
let options = crawlee.HttpCrawlerOptions {
    session_pool: .Some(crawlee.SessionPoolOptions { max_pool_size: 20 })
}
let crawler = crawlee.HttpCrawler.new(move router, options)
```

`HttpCrawler` gives each attempt a session, which keeps
cookies between requests and across redirects. Without the pool every request starts without cookies. A failure adds 1 to its error
score, a success takes off 0.5, and at 3 the session is blocked. Status 401, 403
or 429 retires it at once, so the next attempt gets another one. With `same_domain_delay_ms` or `throttling` a
429 leaves it alone. You can
[choose other status codes](#choose-which-answers-are-errors). By default a
session lasts for 50 uses or 50 minutes.

- The crawler makes new sessions until the pool is full, 1,000 by default, and
  then picks a random one. Use `max_pool_size: 1` if all pages need the same cookies.
- Handlers read `context.session`. They can call `context.mark_session_bad()`,
  `context.mark_session_good()` or `context.retire_session()`, and add a cookie
  with `context.set_session_cookie(url, "name=value")`.
- `Skipped` and `Critical` don't change the score. Session changes stay when a
  failed handler's writes are rolled back.
- A `Cookie` header on a request replaces the session's cookies for its own origin.
- A site can't set a cookie for a whole public suffix, such as `co.uk` or `github.io`.
  If its host is the suffix itself, the cookie stays with that host, as in a browser.
- Checkpoints save the pool only with `persist_enabled: true`, see
  [Save the sessions too](#save-the-sessions-too). Otherwise a restarted crawl
  begins with new sessions and no cookies.

`reuse` in the pool's options decides which session an attempt gets. `.Random` and
`.RoundRobin` fill the pool up to `max_pool_size` first, then pick at random or in turn.
`.UseUntilFailure` stays with the oldest usable session and makes a new one only when
there is none. After a proxy failed, a retry passes over the sessions with that proxy.

Add a session of your own before the crawl, such as one with the cookies of a login,
and name it in the requests that need it:

```blood
let ann = crawlee.Session.new("ann")?
let _ = ann.set_cookie("https://shop.example/", "login=...; Path=/")
context.add_session(move ann)?
let request = crawlee.Request.new("https://shop.example/orders")
request.session_id = .Some("ann")
```

If the pool doesn't have that session, or it's blocked or used up, the attempt fails
before the page is asked for. The robots.txt check comes first, so a forbidden page is
skipped even then. No other session takes its place. Requests without a `session_id` can
get your session too. Add sessions between crawls, not in a handler.

A session from `Session.new` can have limits of its own: pass `SessionPoolOptions` as
the second argument. `session.set_user_data` keeps a JSON value with it. In a handler
read `context.session` and change the value with `context.set_session_user_data`.
Checkpoints save both **as plain text** if the pool has `persist_enabled`.

The callbacks of `on_retry` and `on_failed` have the session of the failed attempt in
`context.current_session()`, before the error changes its score. They can mark or retire it
with `context.mark_session_good()`, `context.mark_session_bad()` and `context.retire_session()`.

The pool can set up its own sessions with a function:

```blood
fn start(mut session: crawlee.Session) -> Result<(), crawlee.RouteError> {
    let _ = session.set_cookie("https://shop.example/", "currency=EUR; Path=/")
    .Ok(())
}
let pool = crawlee.SessionPoolOptions { max_pool_size: 20, create: crawlee.create_session(start) }
```

It gets each new session before its first request, and each one from a checkpoint with all
that was saved. It can also call `set_user_data`, `set_limits` and `set_fingerprint`. It
can't send requests, see below for that. If it returns an error for a new session, the attempt fails with that
error. For one from a checkpoint the run ends with a `critical_error` before the first request,
and the saved sessions stay as they were. To drop a session there, call `session.retire()`.

A session can also log in by itself. Pass a function to the run, which may send requests:

```blood
let options = crawlee.HttpCrawlerOptions { session_pool: .Some(crawlee.SessionPoolOptions { max_pool_size: 5 }) }
let crawler = crawlee.HttpCrawler.new(move router, options)
let stats = crawler.run_with_session_setup(mut context, 4) { session =>
    // One from a checkpoint may still have its login.
    if session.cookie_header("https://shop.example/") is .Some(_) { return .Ok(()) }
    let login = crawlee.Request.new("https://shop.example/login")
    login.method = "POST"
    login.headers.insert("Content-Type", "application/x-www-form-urlencoded")
    login.payload = .Some("user=ann&password=$password")
    match try session.send_request(login, options) {
        .Ok(_) => .Ok(())
        .Err(error) => .Err(error)
    }
}
```

`session.send_request` uses the cookies, the proxy and the browser headers of the session, and impit if the
options have it. The function runs after `create`, for the same sessions and with the same rules
for errors. Sessions are set up one at a time, and no other request starts until one is done. Sessions that
you add yourself are left alone.
With robots rules on, a new session is set up only once robots.txt allows its page. If the proxies come from
`from_entries` or a function of the run, which choose before the lookup, it's set up before that.

All three crawlers have `run_with_session_setup`, and `run_with_session_setup_and_checkpoints`. `HttpCrawler` and
`BasicCrawler` also have `run_with_session_setup_and_handler` for a handler that sends requests, and
`HttpCrawler` has `run_autoscaled_with_session_setup`, with and without checkpoints.

To use all of it in one run, call `run_with_callbacks`, or `run_autoscaled_with_callbacks`. It takes a
function that chooses proxies, as in `run_with_proxy_source`, the session setup, the handler and checkpoints:

```blood
let saves = crawlee.CheckpointOptions { storage_dir: "storage" }
let stats = crawler.run_with_callbacks(
    mut context, 4, .Some(saves), .Some("accounts"),
    { old, number => choose_proxy(old, number) },
    { session => log_in(mut session, options) },
    { request, page => handle(request, mut page) },
)?
```

Each session gets its proxy first, so its login and its pages use the same one, also after a restart with
new credentials. `.None` instead of `"accounts"` takes the proxies of the options. `BasicCrawler` has no proxies, and
`BrowserCrawler` keeps its own handler, so their `run_with_callbacks` leave those out.

`BasicCrawler` has the same pool, for handlers that fetch pages in their own way:

```blood
let crawler = crawlee.BasicCrawler.new(move router)
crawler.session_pool = .Some(crawlee.SessionPoolOptions { max_pool_size: 20 })
```

This crawler sends nothing, so it can't see a cookie or a refusal. Read the session with
`context.current_session()` and send its `cookie_header(url)`. Store the cookies of the
answer with `context.set_session_cookie(url, header)`, and return `RouteError.Session` if
the site blocked you.

`BrowserCrawler` has it too:

```blood
let crawler = crawlee.BrowserCrawler.new(handler)
crawler.session_pool = .Some(crawlee.SessionPoolOptions { max_pool_size: 20 })
```

Each attempt gets a browser context of its own with the session's cookies. The
context ends with the attempt, and the session keeps the cookies, also those set by
redirects, scripts and subresources. Nothing else stays: every page starts with an
empty cache and `localStorage`, even in the same session. With `.None` all pages share
one tab with its cookies, storage and cache. That loads less, and it's closer to Crawlee for
JavaScript, where all pages of a browser share them by default.

- With a pool, status 401 or 403 fails the attempt with `RouteError.Session`
  and retires the session, even if a script navigates away. Without a pool,
  the handler sees those pages. Status 500 and above fails the attempt in both cases.
- `BrowserCrawler` has the [four options that change this](#choose-which-answers-are-errors) as fields. With
  `retry_on_blocked` it waits five seconds if Cloudflare or AWS WAF shows a challenge that a browser can solve.
- A 429 on the main document [pauses the host](#pace-http-requests-by-domain)
  with or without a pool. The handler skips that page. If the attempt used
  a session, the next attempt gets a different one.
- The handler reads its session with `context.current_session()`, which has the cookies that
  the page just set, and changes it with the same methods as in `HttpCrawler`.
  `RouteError.Session` retires it. Any other error except `Skipped` and `Critical` adds 1 to
  the score.
- Cookies that change after the page's load event are lost, and so are partitioned ones.
  A session keeps up to 50 cookies per domain, fewer than Chromium.
- A cookie whose path has a semicolon or more than 1,024 bytes stays in the session,
  but the browser doesn't get it for later pages and can't delete it.
- In the same `Context` it goes on with the sessions of an `HttpCrawler` and their cookies.
  **Give both crawlers the same [proxies](#use-proxies-in-the-browser).** Without them
  `BrowserCrawler` connects directly, and the site sees your own address. After a restart
  a crawler without proxies drops the saved sessions whose last page came through one.

### Use proxies

```blood
let proxies = crawlee.ProxyConfiguration.new(["http://user:password@proxy.example:8000"])?
let options = crawlee.HttpCrawlerOptions { proxies: .Some(proxies) }
```

Each attempt uses one proxy for the page and its redirects. Without a session pool
the proxies take turns. With one, a session keeps its proxy for life. The robots.txt
lookup before a page goes through the proxy that the page gets, and a page that
robots.txt forbids uses up neither a session nor a turn. With `new`, the crawler never
connects directly.
`page.proxy` names the proxy without its login.

`ProxyConfiguration.from_function` takes a function instead of a list. It gets the
id of the session, if there is one, and a number that goes up. It can run more than
once with the same arguments, for example after robots.txt has forbidden a page, so
give the same answer each time.

To allow direct connections, include `.None` in an optional list.

```blood
let proxies = crawlee.ProxyConfiguration.from_entries([
    .Some("http://proxy.example:8000"), .None,
])?
let rotation = crawlee.ProxyRotation.new()
let first = rotation.new_proxy_info(proxies)?
let second = rotation.new_url(proxies)?
```

Here the first session uses the proxy and the second connects directly.
Without a pool, each attempt takes a turn. `from_entries` checks URL syntax.
The crawler checks the protocol and login before sending a request.

For a function, pass a stable source ID and the callback, for example
`ProxyConfiguration.with_url_function("regional", choose)`. Each new context
starts its rotation counter at 0. If you replace the source in the same context,
the new callback gets the next number in that rotation.

Keep the ID when reusing the same source across runs. Change it when replacing
the source so live sessions select again. With an empty ID, sessions select
again on each run. The pool never writes the ID to disk.

- `with_new_url_function` returns a parsed URL or `.None`.
- `with_url_function` returns a fallible URL string. An empty string or
  `.None` selects a direct connection. An error or malformed URL fails the attempt.
- `from_source` receives the previous `ProxyInfo`, if any, and the call number.
  It can refresh credentials, switch endpoints, choose direct access, or fail.
  Return a URL with the refreshed login. The crawler rejects a username or
  password that disagrees with the decoded URL before sending any request.

For I/O, pass a callback to `crawler.run_with_proxy_source`. It can capture
state and await a task using the caller's services. It replaces the configured
source for the run and keeps the proxy address rules. With `HttpCrawler`,
pass the context, concurrency, source ID, and callback. With `BrowserCrawler`, omit
concurrency. For a service that returns URL strings, use
`HttpCrawler.run_with_proxy_url`. See the [loopback examples](crawlee/tests/proxy_source_loopback_tests.blood).

These sources select one route for the session, including its first
`robots.txt` check. A denial costs no page use. Read the selected proxy
with `session.proxy_info()`. Its URL and credentials are sensitive.
Log `page.proxy` for the address alone. `ProxyInfo.parse` keeps the supplied
URL and decodes each credential. `ProxyInfo.from_url` uses the canonical URL.

Use `ProxyConfiguration.from_infos` for a static list of `ProxyInfo` entries
when individual proxies need `ignore_tls_errors: true` (default `false`).
Setting `ignore_tls_errors: true` is unsafe: it disables TLS certificate
verification for requests through that proxy, allowing any network
intermediary to read or modify responses. Certificate verification stays on by
default everywhere. In `HttpCrawler` and `download`, HTTPS requests through a
proxy with `ignore_tls_errors: true` route automatically through `crawlee_impit`
when `HttpCrawlerOptions.native_transport` or `HttpCrawlerOptions.tls_bypass_transport`
is attached (with `tls_bypass_transport`, all other requests keep BLOOD's own
transport). If neither is attached, static configurations fail immediately at
startup with an error naming `crawlee_impit`. `BrowserCrawler` applies
`ignore_tls_errors` per browser context in Chromium (and accepts
`BrowserCrawler.tls_bypass_transport` for HTTPS `robots.txt` lookups).

#### Proxy failures and address rules

- If a proxy refuses a request, can't be reached, or fails its own TLS handshake
  (including certificate verification), Crawlee retires the session and retries
  with another proxy within `max_request_retries`. The same applies if the tunnel
  drops before Crawlee establishes TLS with the destination.
- **For plain HTTP pages through HTTP or HTTPS proxies, status 407, 502 or 504 counts as a proxy refusal**,
  even if the site itself sent the 502 or 504. The crawler can't tell them apart.
  With `crawlee_compat` the handler gets a page with status 407 instead, like in Crawlee for JavaScript.
  It's the error page of the proxy, so check `context.page.status` before you save anything.
  SOCKS5 reply codes 3 through 6 also count as proxy failures, even when the
  proxy can't reach the destination.
- **If the connection breaks later**, the request is retried as without a proxy. The
  session keeps its proxy, and its error score goes up by 1.
- By default, Crawlee skips retries for POST and PATCH. An invalid proxy URL, a bad destination
  certificate, or an `Expect` or `Proxy-Authorization` header fails the request at once.
- If every proxy in a full session pool has failed for this request or belongs
  to another tier, Crawlee replaces the session with the highest error score.
  This can evict a session still in use and discard its cookies.
- Use `http://` (default port 80), `https://` (443), or `socks5://` (1080).
  Percent-encode special characters in the username and password. An HTTPS proxy
  must pass certificate verification before receiving the login or request.
  For HTTPS pages, Crawlee verifies the destination separately inside the tunnel.
- SOCKS5 uses CONNECT for both HTTP and HTTPS. A status inside the tunnel
  belongs to the destination. Supply both username and password (1 to 255 bytes
  each after decoding), or omit both. SOCKS5 sends credentials in cleartext
  even for HTTPS destinations. Use it only over a trusted connection.
- A proxy on a private address needs `proxies.allow_private_ips = true`. The proxy
  looks up host names, so the crawler refuses private pages only if the URL has an
  IP address or localhost.
- `crawlee.download` takes the first turn and keeps it through redirects.
- **Sitemaps don't go through the proxies.** `discover_sitemaps`, `Sitemap.load` and
  `SitemapRequestLoader` always connect directly, so the site sees your own address.
- For the proxy matching rules after a restart, see [Save the sessions too](#save-the-sessions-too).

Use ordered tiers to reserve backup proxies for proxy failures.

```blood
let proxies = crawlee.ProxyConfiguration.from_tiers([
    ["https://first.example", "https://second.example"],
    ["socks5://backup.example"]
])?
```

Each request starts in the first tier, even if the pool holds a session from
a later tier. Each tier rotates independently. Crawlee moves to the next tier
only after all proxies in the current tier fail for this request. The normal
retry limit still applies. Retries stay in the same tier if the site blocks
a page or returns HTTP 500, or if a handler raises `RouteError.Session`.

For Apify Proxy, pass the SDK's sessionless URL to Crawlee.

```blood
let sdk = apify_sdk.ProxyConfiguration.apify([])?
let proxies = crawlee.ProxyConfiguration.from_apify(sdk.new_url()?)?
let options = crawlee.HttpCrawlerOptions {
    proxies: .Some(proxies)
}
```

Crawlee adds the pool session ID to the proxy username and preserves the
SDK's groups and location. Requests without a session use the original URL. Keep that URL out of logs. It contains the
proxy password.

#### Use proxies in the browser

```blood
let crawler = crawlee.BrowserCrawler.new(handler)
crawler.proxies = .Some(proxies)
```

Each attempt gets a browser context with one proxy, and everything that the page loads
goes through it: redirects, scripts and images, also from localhost. The robots.txt
lookups before a page and after its redirects use the page's route too.
Turns, sessions, tiers and retries work as in `HttpCrawler`. Without a session pool
each attempt still gets a context of its own, so pages share no cookies, storage or cache.

- **A SOCKS5 proxy can't have a login.** Chromium doesn't support that. `run` fails
  before it starts Chromium if your list has one.
- Chromium reports less than `HttpCrawler` sees. A proxy counts as failed if Chromium
  names it in the error, answers with status 407, or if the connection closes before
  an answer. On an https page the site itself can have closed it.
- The crawler stops WebRTC from sending UDP past the proxy. Chromium can still look up
  host names itself if a page asks it to prefetch them. We haven't tested that.
- Chromium decides whether to trust the certificate of an `https://` proxy. A working
  one isn't covered by our tests.
- `allow_private_ips` of the proxies counts for the browser too. Private pages aren't
  blocked, because Chromium has no such rule.

### Continue after a crash

```blood
let context = crawlee.Context.load("storage")?
let _ = context.add_requests([crawlee.Request.new("https://example.org/")])
let options = crawlee.CheckpointOptions { storage_dir: "storage" }
let stats = crawler.run_with_checkpoints(mut context, options)?
```

This saves the crawl when it starts, every 60 seconds (`interval_ms`) and when
it ends, also after a critical error. After a crash, run the same program again.
It goes on from the last checkpoint and ignores start URLs that it already knows.

- Requests handled since that checkpoint run again, including POST and PATCH.
- If the program stopped while saving, some rows can appear twice. Saved rows and
  queued requests stay. A power cut or a crash of the operating system isn't covered.
- **Make handlers safe to repeat.** After a stop while saving, a handler can run
  again and already find what its first run put in the key-value store. If it
  keeps a cursor there and skips earlier links, it can skip one that was never
  queued, and that page is lost. Add every link each time. The queue ignores
  the ones it knows.
- Each checkpoint rewrites all files. Choose a longer interval for large crawls.
- `max_requests`, per-run `CrawlStats`, and the pauses of hosts start anew with
  each run, while `context.statistics` persists in the key-value store. A crash
  between saving the key-value store and saving the request queue can cause
  replayed requests to be counted again in persisted statistics.

Register `let id = options.on_persist_state(listener)` before starting a
checkpointed run. The listener takes `(crawlee.PersistState, mut crawlee.KeyValueStore)`
and returns `()`. Listeners run in registration order at startup, at safe
intervals between requests or batches, and at shutdown. They can write records
to the same checkpoint. Remove one with `options.off_persist_state(id)` and
register listeners again after a restart.

Call `context.persist_state(options)?` outside a handler to save immediately.
Inside a handler, call `context.request_persist_state()` to save after the
request or batch finishes. Pass `true` to pause for migration and save the
remaining queue. The caller signals migration. Multiple requests produce one
save, and migration takes priority even if the handler fails. Listeners can
read `is_migrating`, `is_final`, and `requests_handled` on the event.

Use `run_with_checkpoints` on `BasicCrawler`, `HttpCrawler`, or `BrowserCrawler`.
For HTTP, pass a fixed concurrency as the last argument or use
`run_autoscaled_with_checkpoints` to adjust it as requests finish. For browser
crawls, checkpoints work with and without robots.txt checks. Each new run
starts Chromium with a fresh profile and checks robots.txt again if enabled. After a
restart there are no cookies unless you [save the sessions too](#save-the-sessions-too).

#### Save the sessions too

```blood
session_pool: .Some(crawlee.SessionPoolOptions { persist_enabled: true })
```

Checkpoints then hold the [session pool](#keep-cookies-and-change-sessions) of the crawler.
The next program goes on with the same session ids, error scores,
uses, ages, cookies, and fingerprint hints. Saved hints take precedence over
the new pool's defaults. If you cleared the hints with `set_session_fingerprint(.None)`
or load an older checkpoint without them, the pool assigns a new fingerprint.

- **The cookies are in the storage directory as plain text**, in
  `key_value_stores/default/CRAWLEE_BLOOD_SESSION_POOL_STATE`. Whoever can read this
  file can use them, so it's off by default. Handlers don't see the record. A save
  fails if one of them stores a record under this key. On a disk that ignores case, as
  Macs have by default, a key that differs only in case can still replace the record.
- The limits of the new crawler count, not the saved ones, except for sessions from
  `Session.new`. Those keep their own and stay even if the pool is full. The time between the
  programs counts toward the age. Expired sessions and cookies don't come back,
  and neither do blocked and retired sessions.
- With `from_entries` and the optional proxy functions, the checkpoint includes
  the username and URL without the password. Treat the file as sensitive.
  A list restores the password from the first matching URL, including the username.
  If the entry is gone, the session takes the next turn. A direct session also
  takes a new turn. A proxy with an empty password needs no refresh.
  A custom source can refresh the saved proxy. The pool drops a session if its
  password remains unresolved. A provider error leaves the checkpoint available
  for another try.
- Strict lists and tiers save only the scheme, host, and port. A session goes on
  if exactly one proxy in the new list or tiers has its address, and is dropped otherwise,
  because a site can tie its cookies to the proxy. So if all your proxies have the same
  address and only the logins differ, no session goes on. A proxy function gets
  the same id and number again. If its answer has another address, the session is dropped.
- With `ProxyConfiguration.from_apify`, sessions go on with the same Apify Proxy session.
  The groups and the country are saved too, and the sessions are dropped if you change
  them. **A changed Apify account goes unnoticed**, because nothing of the login is saved.
- The turns of proxy tiers and the proxies that failed for a request aren't saved. After a
  restart each tier begins with its first proxy, and each request in the first tier.
- If the record is damaged, `Context.load` fails with a `StorageError`. Delete the
  file to start with new sessions.
- **To keep saved sessions, every crawler that goes on with the checkpoint needs `persist_enabled: true`.**
  The default pool doesn't have it, so its next checkpoint removes them. With `session_pool: .None`
  checkpoints preserve the loaded sessions.
  An interrupted save can leave a temporary file containing cookies on disk.
- To keep the sessions under a key of your own, or in another key-value store, call
  `context.set_session_place(place)` before the crawl, with a
  `crawlee.SessionPlace { key: "SHOP_SESSIONS", store: "logins" }`, and go on with
  `Context.load(dir, place)`. **Without the place, `Context.load` starts with new sessions**,
  and the old record with its cookies stays on disk. A save fails if the key belongs to
  another record, or if another record would take the key of saved sessions.

### Limit a crawl

Set `max_requests` and `max_depth` in `HttpCrawlerOptions` or, for
`BasicCrawler` and `BrowserCrawler`, in `CrawlerOptions`. Both default
to unlimited. For example, `HttpCrawlerOptions { max_requests: 50, max_depth: 1 }`
visits up to 50 distinct request keys across the seeds and their direct links.

- `max_requests` counts a key at dispatch, even if it fails or robots.txt
  blocks it. Retries, redirects and robots lookups cost no extra slots.
  Zero dispatches nothing. Pending requests stay in the context for the
  next run, which gets a fresh budget.
- Seeds start at depth zero. Each request a handler adds, including through
  `enqueue_links`, is one level deeper. At the limit the handler still runs,
  but additions return zero. Set `max_depth: 0` to visit only seeds.

### Resume a request list

Use `RequestList.new` for a fixed set of seeds. For input that arrives in
chunks, call `RequestList.stream()`, `add(request)?` for each seed, then
`close()` after the last chunk. An empty stream stays open until you close it.
For a paged source, call `job.list.add_chunk(requests, next_cursor)?` and
save the job before acknowledging the chunk. After a restart, continue
from `job.list.cursor()`.

```blood
let seeds = crawlee.RequestList.new([crawlee.Request.new(url) for url in urls])?
let job = crawlee.RequestManagerTandem.new(move seeds)
job.save("storage")?
let stats = job.run(.ListFirst) { ctx => crawler.run(mut ctx) }
job.save("storage")?
```

Use `.ListFirst` to take a fresh seed before queued work, or `.QueueFirst`
to visit eligible links and retries before the next seed. In both modes,
fresh seeds and ready queue entries take priority over requests postponed
after HTTP 429 on a previous run.

The crawler draws from the list during the run, including when you call
`crawler.run_concurrent(mut ctx, 4)` in the same closure. Pass the supplied
context directly to the crawler. A link to a pending seed counts as a
duplicate. The seed keeps its label, data, and depth zero.

When a host has a delay, the crawler can scan the entire list for another
host that is ready. This can leave `job.list.pending_count()` at zero even
when `max_requests` is small. The queue keeps the seeds that still need a turn.

The queue owns every dispatched seed and its retries. In queue-first mode,
if a retry hook changes a seed's data, that retry goes to the front.
For repeated URLs, give each request a distinct key with `Request.draw_key` or `Request.with_key`.

For manual batches, call `job.refill(100)` and `crawler.run(mut job.context)`
instead. This tops up to 100 waiting seeds before each run. Links
and requests postponed after HTTP 429 do not use these slots. The queue
tries fresh seeds before postponed work. If a link matches a seed already
in the list, the queue uses the seed's data, label, and depth zero. A later
chunk can still replace a waiting link. Handled keys stay handled, and
retries keep their own data. Supply all seeds up front when labels or
depth limits must apply from the first run.

Repeat until `job.is_finished()`. Stop on critical errors. If a run makes
no progress, check for a depth limit, postponed requests, or an empty open
stream before trying again. `max_requests` limits each run. Set a separate
budget in your loop to limit the entire job.

Save before the first run. Use the same directory for `run_with_checkpoints`
and `job.save`. Restart with `let job = crawlee.RequestManagerTandem.load("storage")?`.
If the first save stopped before creating `request_list.json`, rebuild
the list from the original source. If the crawler already wrote checkpoints,
set `job.context = crawlee.Context.load("storage")?` before refilling or saving.

Save between runs to a directory dedicated to this job. The tandem saves
the crawl through `Context.save`, then atomically replaces `request_list.json`
with the cursor, transferred keys, pending seeds, and stream status.
After a crash following a checkpoint, an older list can offer a seed again.
The queue ignores any key it already knows. Its metadata records which
requests a 429 postponed. That record takes precedence over an older list,
even when the queue has cleared the last postponement. Loading fails if a
transferred key is missing from the queue.

Use a JSON object for `user_data`. Set labels through `Request.label` and
leave `user_data.__crawlee.crawlDepth` to the queue. The names `sessionId`,
`maxRetries`, `skipNavigation` and `enqueueStrategy` in `user_data.__crawlee`
are reserved too: set `session_id`, `max_retries`, `skip_navigation` and
`enqueue_strategy` on the request instead.
Lists and queues that an older version saved with these names still load, and
the values move to the fields. An invalid seed raises
`StorageError` before the list accepts the chunk or advances its cursor.

Each save rewrites all request files and transferred keys. With 100,000
seeds in batches of 100, saving before and after each run means 2,000 saves.
Keep credentials out of requests. The job holds known keys and queued
records in memory. The [checkpoint limits](#continue-after-a-crash) on
repeating requests, dataset writes, and external effects also apply here.

### Adjust HTTP concurrency to load

Use `run_autoscaled` to adjust the number of simultaneous fetches as the
crawl runs. You can still use `run_concurrent` for a fixed limit.

```blood
let pool = crawlee.AutoscaledPool.new(crawlee.AutoscaleOptions {
    min_concurrency: 2, max_concurrency: 16, initial_concurrency: 4
})
let stats = crawler.run_autoscaled(mut context, mut pool)
```

The pool clamps concurrency to 1 through 64. By default it samples once
per second while requests run. On Linux, the monitor reads cgroup v2
or v1 counters. It accounts for CPU quotas and subtracts inactive file cache
from memory usage when the counters agree. Without cgroup readings, it can
use CPU time from `/proc/stat` and available memory from `/proc/meminfo`.
The `/proc` readings describe the host. CPU utilization needs two samples
from the same source. For v1, mount the memory, CPU, and CPU accounting
controllers under `/sys/fs/cgroup`. The two CPU controllers can share a mount.

Check `pool.current_status().cpu_missing` and `memory_missing` for unavailable
readings. By default, the pool can grow based on the other signals when CPU
or memory readings are missing. Set `require_resources: true` to prevent this.
Use `max_tasks_per_minute` to cap request starts, including retries. Zero
means unlimited. While the cap blocks starts, the pool keeps sampling load
and holds its target steady.

To resume autoscaling, call `Context.load` and pass the restored context
and a new pool to `run_autoscaled_with_checkpoints`. The queue metadata
stores the desired concurrency. The pool applies its current minimum and
maximum to that target. Older checkpoints use the pool's starting value.
The new pool starts with empty load history. Plain `run_autoscaled` uses
the pool you pass in and ignores the saved target. If you then call
`Context.save`, it records the latest target for the next checkpointed run.

The pool estimates event-loop lag from timer overshoot and synchronous
dispatch time. It weighs resource readings by elapsed time and HTTP client
errors by attempts. Handler errors and robots exclusions don't count as
client errors.

The last 20 seconds of readings control admission. Every 10 seconds, the
pool checks up to 30 seconds of history and adjusts its target by 5%, rounded
up. Inspect `pool.current_status()` and `pool.historical_status()` to see which
signals crossed their thresholds.

The [scheduler](crawlee/rolling_http.blood) can start another fetch while a
slower request is still in flight. It keeps handlers in queue order and
limits read-ahead to twice the active width. A slow page can fill that buffer.
When a checkpoint is due, the scheduler pauses new starts and finishes the
requests it already admitted, including redirects. This keeps session usage
and cookies consistent with the saved queue. Migration also drains those
requests, then saves the remaining queue and stops.
Handlers and robots policy checks still run on the caller. A task provider
with only one worker fetches sequentially.

### Pace HTTP requests by domain

Set `same_domain_delay_ms` in `HttpCrawlerOptions` to space out page starts.
By default, `HttpCrawler` shares a clock and 429 backoff across the
registrable domain, regardless of port. For example, `a.shop.co.uk` and
`b.shop.co.uk` share a clock, but `other.co.uk` has its own.

The [pinned Public Suffix List](crawlee/pacing_suffixes.blood) includes
private suffixes, so separate tenants on `github.io` have separate clocks.
IP addresses and single-label hosts keep their own clocks. Set
`group_by_registrable_domain: false` in `ThrottlingOptions` for per-host
pacing. In either mode, the most specific matching `group_subdomains_of`
entry takes priority. Use bare ASCII names (Punycode for internationalized
names). The example gives `api.example.co.uk` and its
subdomains a separate clock.

```blood
let options = crawlee.HttpCrawlerOptions {
    respect_robots_txt: true
    same_domain_delay_ms: 250
    throttling: crawlee.ThrottlingOptions {
        group_subdomains_of: ["api.example.co.uk"]
        respect_crawl_delay: true
        max_throttled_domains: 100
    }
}
```

The larger of `min_crawl_delay_ms` and `same_domain_delay_ms` applies even
when robots checks are off. With both robots options on, the crawler admits
one page per domain per batch while it checks for `Crawl-delay`. It reads decimal seconds, rounds
up to milliseconds, and caps each declaration at 24 hours. The longest
of the matching declarations, `min_crawl_delay_ms`, and `same_domain_delay_ms`
wins for the run. A longer declaration on another origin can delay the
current batch, counting from the prior page start.

By default all domains qualify. Set `max_throttled_domains` to leave
further domains queued and check `stats.requests_over_domain_limit`.
Alternatively, set `domains: .Some(["example.org"])` to apply regular
delays only to listed hosts or groups. A list disables the domain count
limit. Even unlisted hosts still get 429 protection.

A positive `Retry-After` sets the pause. Otherwise, waits start at
`base_delay_ms` (2 seconds) and double up to `max_delay_ms` (60 seconds).
When a batch gets several 429s for one domain, the longest wait applies,
including the fallback for any response without a positive `Retry-After`.
Both delay settings have a 1 ms minimum. Only `cap_retry_after: true` shortens
a server's requested wait to that maximum. If the pause would take a run
of 429s past `max_rate_limit_ms` (15 minutes), the crawler leaves that
domain's pending requests queued and counts them in `requests_postponed`.

To limit retries separately for each request, set `max_rate_limit_retries`
in `ThrottlingOptions`. With `.Some(1)`, `HttpCrawler` can replay a request
once after a 429 if the method and the domain's wait budget permit it.
A second 429 fails that request and still pauses the domain. The count resets
each run. By default, only the wait budget applies.

The parity test compares the order of requests after a 429 and their outcomes.
It doesn't measure whether clients wait the same amount of time.

After a 429, the domain can use half its previous batch width, rounded
down to at least one request. Each later success adds `1 / cap` to that
limit. The crawler rounds down when filling a batch. All pacing uses the
queued URL, including when a page redirects. Checkpoints keep queued
requests. Each run starts with fresh delays, domain counts, and caps.

`BrowserCrawler` pauses the host of the queued URL when the main document
or `robots.txt` returns 429, even after a redirect. It honors `Retry-After`,
lets other hosts proceed, and tries again without spending a request retry.
If the wait exceeds `crawler.max_rate_limit_ms` (15 minutes by default),
the requests stay queued and count toward `requests_postponed`. Subresource
responses don't trigger this pause.

### Respect robots.txt

Set `respect_robots_txt: true` in `HttpCrawlerOptions` or set
`crawler.respect_robots_txt = true` on a `BrowserCrawler`. Both default
to off. The crawler checks seeds, queued links, and each redirect target
before fetching the document. With `crawlee_compat: true`, `HttpCrawler`
checks only the queued URL. It can follow a redirect to a disallowed path.
The crawler sends `CrawleeBlood`
as its user agent and uses matching groups or the `*` fallback. The longest
matching path rule wins, with `Allow` breaking ties. The cache lasts for
one run, up to 24 hours per origin (scheme, host and port).

If the robots file returns 404 or another 4xx except 429, the crawl proceeds.
On 5xx, the crawler skips that origin. A 429 on robots.txt pauses the host.
A network failure during the lookup uses the page's normal retries and failure
callback. Skipped requests count toward `requests_skipped` and trigger no handlers or retries.

With checks enabled, `BrowserCrawler` accepts HTTP and HTTPS documents.
`crawler.robots_client` controls access to robots.txt and defaults to public
HTTPS. Chromium handles page requests separately. The check covers document
navigation while DevTools is attached. It doesn't filter images, scripts,
or later background traffic. Use trusted URLs and an isolated browser.

### Track statistics and errors

Every `Context` carries a `Statistics` instance (`context.statistics`), updated
through one request start point and one result point across `BasicCrawler`,
`HttpCrawler` (sequential, concurrent, and autoscaled), and `BrowserCrawler`
(including `robots.txt` checks). Failed handler rollbacks never undo statistics
or error tracking.

- `Statistics` records request counts (`succeeded`, `failed`, `skipped`,
  `postponed`, `retries`), request durations (min and max cover **succeeded**
  requests only; average and total are tracked separately for succeeded and
  failed requests), the `request_retry_histogram`, HTTP status code counts
  (`requests_with_status_code` records HTTP page responses including 401/403/429/5xx
  and 429s from `robots.txt` and Chromium main documents, omitting normal
  `robots.txt` lookups, intermediate redirects, other Chromium statuses, and
  407/502/504 on plain HTTP pages through HTTP or HTTPS proxies, see [Use proxies](#use-proxies)),
  and per-minute rates. Use a live clock for request durations and throughput
  timings, including in `BasicCrawler.run`.
- `error_tracker` (final failures and critical stops) and `error_tracker_retry`
  (retried attempts and 429 postponements) group errors by type, optional code,
  and message, merging differing tokens in similar messages into `_`.
- `log_interval_ms` controls periodic logging to `statistics.log_lines`
  (or via `maybe_log_with`). With statistics persistence enabled, the crawler
  writes statistics, error groups and `errorTrackerOptions` to the in-memory
  key-value store under `CRAWLEE_CRAWLER_STATISTICS_<id>` at crawl end and
  at any configured `checkpoint_interval_ms`.
- Use `Context.save`, `Context.checkpoint` or `run_with_checkpoints` to save
  to disk. `Context.load` restores statistics for the default ID `"0"`. For a
  custom ID, use `Context.load_checkpoint(dir, stats_options)` with the same ID.
  Active runtime excludes downtime. A crash between saving the key-value store and saving the
  request queue can cause replayed requests to be counted again in persisted
  statistics (counts include replayed attempts). Both `Context.save` and
  `Context.checkpoint` refuse to run inside a handler transaction and validate
  every storage (including request depth metadata) before mutating state or
  writing files.

### Load sitemaps

Use `discover_sitemaps`, `discover_sitemaps_detailed`, `Sitemap.load`, or
`SitemapRequestLoader` to discover and stream URLs from XML `urlset` /
`sitemapindex` documents, plain-text lists, and single- or multi-member
gzipped `.gz` sitemaps.

```blood
let loader = crawlee.SitemapRequestLoader.open(options, store)?
while !loader.is_finished() {
    if loader.fetch_next() is .Some(request) {
        // ... handle or enqueue request ...
        loader.mark_handled(request)?
    } else if loader.next_retry_delay_ms() is .Some(wait_ms) {
        // remaining sitemaps are rate-limited until their Retry-After deadline:
        // either save state and exit for a later run, or sleep `wait_ms` before retrying
        loader.save(mut store)
        break
    }
}
for err in loader.errors() {
    // inspect any permanently failed or retry-exhausted sitemaps
}
```

- `sitemaps_from_robots` and `discover_sitemaps` read global `Sitemap:` lines
  from `robots.txt` per origin and fall back to explicit sitemap inputs or
  `HEAD` probes of `/sitemap.xml`, `/sitemap.txt`, and `/sitemap_index.xml`.
  Servers that answer `405` or `501` to `HEAD` are treated as unsupported
  rather than broken, and fallback `HEAD` failures never discard sitemaps
  already declared in `robots.txt`. Network failures and 5xx/429 responses on
  origins without discovered sitemaps fail discovery; `SitemapRequestLoader.open`
  keeps failed discovery origins in `pendingDiscoverUrls` up to
  `max_failed_runs` rounds so a subsequent run retries them without hanging
  `while !loader.is_finished()`.
- Sitemap responses allow up to `max(50 MiB, max_decompressed_bytes)` bytes,
  honor `Retry-After` on 429/503 within a per-call `max_retry_wait_ms` budget
  (default `60_000` ms — never retrying earlier than `Retry-After` and never
  sleeping past the remaining budget; inspect `loader.retry_after_ms()` to see
  when to return), and filter discovered links against the requested sitemap
  URL (including after redirects). When a non-empty sitemap has every item
  dropped by `enqueue_strategy`, a `SitemapErrorKind.Filtered` error is
  recorded. `SameDomain` separates sites under the suffixes of registries
  (such as `.co.uk`, `.com.au`, `.co.jp`), as links do.
- `SitemapRequestLoader` follows nested sitemap indexes up to `max_depth`
  (reopening a previously pruned sitemap if a shallower path discovers it
  later) without repeating visited sitemaps (including cycles), deduplicates
  page URLs across sitemaps, buffers up to `max_buffer_size` pages at a time,
  filters page URLs with `EnqueueStrategy` and the same `include`, `exclude`,
  `include_regex`, and `exclude_regex` options as `enqueue_links_with`,
  and feeds `HttpCrawler` via `fetch_next`/`mark_handled` or `enqueue_into`.
  If a pattern fails to compile, the loader skips all discovered page URLs.
- Permanent failures (HTTP 404/410/non-retryable 4xx, non-retryable transport
  errors, malformed XML, corrupt/over-limit gzip, unsupported content-type,
  all-filtered-out sitemaps) keep any partial `items_read`, record structured
  `SitemapLoadError` entries on `Sitemap.errors` / `SitemapRequestLoader.errors()`
  (deduplicated per URL and cleared on later recovery) and in saved state,
  and count as done for `is_finished()` so `while !loader.is_finished()`
  terminates cleanly. Always inspect `loader.errors()` and
  `loader.failed_sitemaps()` after draining; call `loader.retry_failed()` to
  explicitly re-queue failed sitemaps, or `loader.abort()` to stop early.
- Transient failures (retryable transport errors, HTTP 408/429/5xx) stay open
  across runs (`is_finished() == false` and saved back to `pendingSitemapUrls`
  with partial `inProgressEntriesPerSitemap` preserved) up to `max_failed_runs`
  rounds (default `3`), after which they become terminal so even an always-503
  server terminates cleanly.
- Call `save` / `save_to_dir` and `open` / `load_from_dir` to persist progress
  under `CRAWLEE_SITEMAP_REQUEST_LOADER_STATE` in `KeyValueStore` in Crawlee's
  JSON format. Completed sitemaps are not fetched again after a restart,
  interrupted sitemaps resume without duplicating already-buffered pages, and
  in-progress requests are re-queued first.

### Resume a crawl from sitemaps

Use `SitemapTandem` to checkpoint the loader and the [request list](#resume-a-request-list)
together. Start with a fresh store so discovery runs for the new job.

```blood
let loader = crawlee.SitemapRequestLoader.open(options, crawlee.KeyValueStore.new())?
let job = crawlee.SitemapTandem.new(move loader)
let _ = job.read_chunk(100)?
let _ = job.refill(100)
job.save("storage")?
let stats = crawler.run(mut job.context)
job.save("storage")?
```

Repeat from `read_chunk` between runs until `job.is_finished()`. Each call reads
up to 100 URLs in this example and returns the number of new seed keys.
A chunk of duplicates can return zero. Check `job.pending_seeds()` before
reading more if the queue fills faster than the crawler drains it.

Check `job.loader.errors()` even after completion. If only rate-limited maps
remain, save and wait for `job.loader.next_retry_delay_ms()` before resuming.
Call `job.loader.retry_failed()` to reopen failed maps.

Restart with `crawlee.SitemapTandem.load("storage", options)?` using the same
options. Each save writes the crawl first, then replaces `request_list.json`
with the pending seeds and loader progress in one step. Use `job.save` for
both. Saving the loader separately in `job.context.store` can advance it
before the queue reaches disk.

After an interrupted save, the loader may read a sitemap again. Keep the
source stable for replay. If the first save left no `request_list.json`,
recreate the job and set `job.context = crawlee.Context.load("storage")?`
before reading the first chunk.

## Limits

The HTML parser follows the WHATWG tree construction rules, with scripting off.
A [test](crawlee/tests/markup/README.md) compares its trees with Chromium's on 1,910
sources, four of them real pages and 1,745 from web-platform-tests. 1,895 are the
same, and [the other 15](crawlee/tests/markup/differences.json) are listed with reasons.
The parser drops comments and the doctype.

Selectors cover lists, all four combinators, attribute comparisons, escapes, `:is()`,
`:where()`, `:not()`, `:has()`, `:root`, `:empty`, and the `-child` and `-of-type`
pseudo-classes. A [test](crawlee/tests/selector_tests.blood) compares four pages and a
fixture in two rendering modes. BLOOD and Chromium's `querySelectorAll` find
the same elements for 155 valid selectors and reject 34 malformed selectors. Namespaces,
`:nth-child(… of …)`, and pseudo-classes for state, such as `:checked`, fail as
unsupported.

The [text decoder](crawlee/charset.blood) implements the WHATWG Encoding
Standard across all 40 encodings and the 228-label table first (UTF-8,
UTF-16LE/BE, all 28 single-byte encodings, `x-user-defined`, `replacement`,
and the CJK multi-byte encodings `Shift_JIS`, `EUC-JP`, `ISO-2022-JP`,
`EUC-KR`, `GBK`/`gb18030`, and `Big5` with HKSCS), then falls back to the
`iconv-lite` labels that Crawlee for JavaScript accepts (DOS, Mac and other
single-byte code pages, UTF-32, CESU-8, UTF-7 and UTF-7-IMAP). It checks a
byte order mark first (except for an explicit UTF-32 header, which handles its
own BOM), then the HTTP `Content-Type` charset, and finally HTML `<meta>`
declarations in the first 1,024 bytes (mapping UTF-16 and UTF-32 labels in
`<meta>` to UTF-8 and `x-user-defined` to Windows-1252). A page without a
label, or with an unknown one in `<meta>`, is read as UTF-8 with replacement
characters. An unknown label in the header fails the attempt, as in Crawlee
for JavaScript, unless the page starts with a byte order mark.

`BrowserCrawler` reuses one
Chromium process and opens a tab per attempt. Without a [session pool](#keep-cookies-and-change-sessions)
and [proxies](#use-proxies-in-the-browser) it reuses one tab. It passes rendered body text to the handler. The DevTools
connection accepts incoming frames and messages up to 16 MiB each, including
JSON escaping and protocol fields. Chromium's own URL limits still apply.

With private proxy addresses disabled, `BrowserCrawler` rejects a proxy
name if any address in its DNS answer is private. Chromium resolves the
name again. `HttpCrawler` can use the public addresses in a mixed answer
because it connects to those addresses directly.

For HTTP and HTTPS proxies, `BrowserCrawler` counts a 407 as a refusal.
On plain HTTP pages it also counts 502 and 504 as refusals, even when the
site sent the response. These status rules don't apply to SOCKS5.

BLOOD can [adjust HTTP concurrency to load](#adjust-http-concurrency-to-load).
It can't switch automatically between HTTP and browser rendering. See the
[comparison with Crawlee for Rust](docs/gaps.md) for feature coverage, [how the behavior differs](docs/parity.md) from
Crawlee for Python and JavaScript, and [why we allow each difference](docs/allowed-differences.md) from JavaScript.

## Public website check

On January 2, 2027, Crawlee JS, Crawlee for Python and BLOOD at `7619347` each
crawled the same 12 pages of Books to Scrape, one page at a time and one client
after the other. **All three got every page with all 20 products.**

| Client, in this order | Pages | Wall time (s) | Of that on pages (s) |
|:---|---:|---:|---:|
| CheerioCrawler 4.0.2 | 12 of 12 | 24.45 | 11.31 |
| BeautifulSoupCrawler 1.11.9 | 12 of 12 | 22.88 | 5.40 |
| BLOOD HttpCrawler | 12 of 12 | 22.72 | 10.47 |

**This is one run on a real site, so the times are noisy.** At least 22 seconds
of each wall time come from the two seconds between two starts. BLOOD spent
almost twice as long on pages as Crawlee for Python in this run. That can come
from the client, the network or the site, and one run can't tell which.
See the [report](bench/results/2027-01-02T105947Z-761934700189.public.md) and
[how the crawl works](bench/README.md#small-crawl-of-a-real-site). It includes
Crawlee Rust now, which has no public run yet.

An [earlier check](bench/results/2027-01-02T084912Z-a55250ede002.public.jsonl)
at `a55250e` failed before it got a page.

## Local crawl benchmarks

[`bench/measure.py`](bench/measure.py) times each client against the same local shop.
These figures describe the commits listed below. They don't measure public websites or hosted Actor runs.

### Interim comparison with the default session pool on January 2, 2027

**BLOOD failed the [concurrency check](bench/results/2027-01-02T115636Z-872b7a3c7d44.final.md) at `872b7a3`.**
With four requests in flight, it took 56.8% longer on 1,000 pages and
9.4% longer on 10,000. When the shop waited 2 ms per page, four requests
cut the time by 70.6%.

Each pair shows median wall time in seconds at one request and then four,
with five fresh processes per setting. BLOOD used its default session pool
at both limits. The earlier run at `35e134a` used no pool.

| Pages | Added delay per page | BLOOD | Crawlee Rust 21ee2b5 | Crawlee JS 4.0.2 | Crawlee Python 1.11.9 |
|---:|---:|---:|---:|---:|---:|
| 1,000 | None | 0.166 to 0.260 | 0.353 to 0.254 | 2.524 to 2.951 | 2.373 to 3.467 |
| 10,000 | None | 1.478 to 1.617 | 3.229 to 1.396 | 10.348 to 7.594 | 18.424 to 18.519 |
| 1,000 | 2 ms | 2.513 to 0.739 | 2.813 to 0.729 | 5.641 to 2.471 | 5.511 to 2.325 |

BLOOD had the lowest median wall time at one request. Rust had the lowest
at four on all three workloads. The ranges for Rust and BLOOD overlapped
on both 1,000-page workloads. On 10,000 pages at four, every Rust run
finished before the fastest BLOOD run. BLOOD used less client CPU time
(0.903 vs. 2.648 seconds) and peak memory (15.90 vs. 36.84 MiB) than Rust.

All 120 runs passed the row, GET and request peak checks. Four load
samples showed one or two other containers. See the [samples and machine
load](bench/results/2027-01-02T114646Z-872b7a3c7d44.load.md) and
[workload and parser differences](bench/README.md#workload).

<details>
<summary>Earlier measurements and changes to the benchmark</summary>

### Four clients without a BLOOD session pool on January 2, 2027

**BLOOD failed the [concurrency check](bench/results/2027-01-02T103455Z-35e134a19e34.final.md) at `35e134a`.**
On 1,000 pages without a delay, four requests in flight took 23.5% longer
than one. The other three clients all finished sooner at four. BLOOD's
median client CPU time rose from 0.057 to 0.103 seconds.

Each pair shows median wall time in seconds at one request and then four,
with five fresh processes per setting. The Rust client used
[crawlee-rs at `21ee2b5`](https://github.com/apify/crawlee-rs/tree/21ee2b517e9b00686a91cf2354a425dfad188a91).

| Pages | Added delay per page | BLOOD | Crawlee Rust | Crawlee JS 4.0.2 | Crawlee Python 1.11.9 |
|---:|---:|---:|---:|---:|---:|
| 1,000 | None | 0.289 to 0.357 | 0.734 to 0.398 | 5.794 to 3.408 | 5.886 to 4.201 |
| 10,000 | None | 1.524 to 1.485 | 4.435 to 1.487 | 14.719 to 9.685 | 34.013 to 23.263 |
| 1,000 | 2 ms | 2.438 to 0.691 | 2.710 to 0.720 | 4.821 to 2.939 | 4.640 to 3.013 |

On 10,000 pages, Rust cut its median wall time by 66.5% and BLOOD by
2.6%. At four requests their medians were only 2 ms apart. BLOOD used
less client CPU time than Rust at that limit (0.842 vs. 2.438 seconds),
but 47% more than it used at one request. With the 2 ms delay, BLOOD's
wall time fell 71.6% and Rust's fell 73.5%.

**Other jobs shared the VM during the run.** BLOOD's single-request times
on 10,000 pages ranged from 1.47 to 8.72 seconds. Its ranges at one and
four overlapped on both sizes without a delay. The changing load limits
what we can attribute to concurrency. All 120 runs returned the expected
rows with one GET per page. See the [samples and machine load](bench/results/2027-01-02T102038Z-35e134a19e34.load.md)
and [workload and parser differences](bench/README.md#workload).

### Three clients on January 2, 2027

At [`a55250e`](bench/results/2027-01-02T085854Z-a55250ede002.final.md),
**BLOOD finished sooner with four requests in flight on all three workloads.**
The difference was largest when the shop waited 2 ms before each response.
BLOOD processed 1,274 pages per second at four requests, up from 359 at one.

Each pair gives the median wall time in seconds at one request and then at
four, with five fresh processes per setting.

| Pages | Added delay per page | BLOOD | Crawlee JS 4.0.2 | Crawlee Python 1.11.9 |
|---:|---:|---:|---:|---:|
| 1,000 | None | 0.209 to 0.197 | 2.756 to 2.367 | 2.922 to 2.887 |
| 10,000 | None | 2.043 to 1.931 | 12.957 to 9.509 | 27.679 to 24.838 |
| 1,000 | 2 ms | 2.785 to 0.785 | 5.978 to 2.502 | 6.067 to 2.729 |

**BLOOD gained the least from concurrency on 10,000 pages**, despite having
the lowest median wall time on each workload. At that size, wall time
fell 5.4% for BLOOD, 26.6% for JavaScript and 10.3% for Python. BLOOD used
33% more client CPU time (0.797 to 1.061 seconds) and more peak memory
(13.92 to 15.42 MiB) at four requests. On 1,000 pages without delay, the
wall time ranges for BLOOD overlapped.

All 90 runs returned the expected rows with one GET per page. The clients
and the loopback shop shared four CPUs and 4 GiB. See the [samples and
machine load](bench/results/2027-01-02T084803Z-a55250ede002.load.md)
and [workload and parser differences](bench/README.md#workload).

### Concurrency precheck on January 2, 2027

At `ac498fa`, BLOOD finished sooner with four requests in flight than with one.
**On 10,000 pages without an added delay, median wall time fell from 1.439 to
1.370 seconds, but client CPU time rose from 0.543 to 0.800 seconds.**
On 1,000 pages with a 2 ms delay per response, median throughput rose from
[348.14](bench/results/2027-01-02T011232Z-ac498fadf9f2.md) to
[1,221.02](bench/results/2027-01-02T011403Z-ac498fadf9f2.md) pages per second.

On 10,000 pages without a delay, BLOOD finished fastest at both limits but
had the smallest percentage drop in wall time. Median wall time fell from 9.48 to 7.00
seconds for JavaScript and from 18.03 to 16.47 seconds for Python. BLOOD's
median peak memory rose from 13.16 to 14.91 MiB. The [fixture and measurement
process](bench/results/2027-01-02T010640Z-ac498fadf9f2.load.md) also used more CPU time
with BLOOD, from 0.715 to 1.089 seconds.

Each cell shows the median of five verified runs. Times are in seconds.

| Pages | Delay | Wall at one | Wall at four | CPU at one | CPU at four |
|---:|---:|---:|---:|---:|---:|
| 1,000 | None | 0.150 | 0.141 | 0.056 | 0.082 |
| 10,000 | None | 1.439 | 1.370 | 0.543 | 0.800 |
| 1,000 | 2 ms | 2.872 | 0.819 | 0.253 | 0.207 |

The wall time ranges overlapped on 1,000 pages without a delay. On
10,000 pages, the slowest run at four finished before the fastest at one.
See the [samples, ranges and machine load for all three clients](bench/results/2027-01-02T010640Z-ac498fadf9f2.load.md).

Four requests took longer on both default sizes in the
[first precheck](bench/results/2027-01-01T234934Z-2599343f1288.load.md)
and [after we started reusing workers](bench/results/2027-01-02T002223Z-868a0e247573.load.md).
The crawler now collects early replies while launching a batch and
still runs handlers in queue order after the batch. Other changes landed
between runs, so these measurements cannot isolate the effect of scheduling.

### Earlier comparison at `cea983c`

BLOOD finished the local crawl fastest at both request limits, but
**four requests slowed it down on 10,000 pages**. Its median wall time
rose from 1.40 seconds with one request to 1.54 seconds with four.
Even the fastest run at four took longer than the slowest at one
(1.54 vs. 1.43 seconds).

JavaScript improved from 9.43 to 7.00 seconds and Python from 18.06 to
17.11 seconds. BLOOD's lead over JavaScript shrank. Comparing median
wall times, BLOOD was 6.7 times as fast at one request and 4.5 times
as fast at four. BLOOD also used more client CPU time (0.53 to 0.83
seconds) and more peak memory (13.15 to 15.17 MiB) at four.

On 1,000 pages, BLOOD's wall time ranges overlapped.

All 60 runs at `cea983c` returned the expected URL, name, and price with
one GET per page. Both limits used identical HTML for each size. Each cell
shows the median of five fresh processes, including startup, output, and
shutdown.

| Request limit | Pages | Client | Pages/s | Wall (s) | Client CPU (s) | Peak RSS (MiB) | Install (MiB) |
|---:|---:|:---|---:|---:|---:|---:|---:|
| 1 | 1,000 | BLOOD | 6,865.76 | 0.15 | 0.05 | 4.53 | 2.63 |
| 1 | 1,000 | JavaScript | 443.47 | 2.25 | 1.60 | 256.48 | 48.77 |
| 1 | 1,000 | Python | 507.13 | 1.97 | 1.84 | 68.96 | 36.90 |
| 1 | 10,000 | BLOOD | 7,124.06 | 1.40 | 0.53 | 13.15 | 2.63 |
| 1 | 10,000 | JavaScript | 1,059.94 | 9.43 | 9.73 | 1,269.34 | 48.77 |
| 1 | 10,000 | Python | 553.85 | 18.06 | 16.84 | 102.21 | 36.90 |
| 4 | 1,000 | BLOOD | 6,393.19 | 0.16 | 0.09 | 5.52 | 2.81 |
| 4 | 1,000 | JavaScript | 504.57 | 1.98 | 1.51 | 257.71 | 48.77 |
| 4 | 1,000 | Python | 548.95 | 1.82 | 1.91 | 70.60 | 36.90 |
| 4 | 10,000 | BLOOD | 6,480.64 | 1.54 | 0.83 | 15.17 | 2.81 |
| 4 | 10,000 | JavaScript | 1,428.66 | 7.00 | 9.20 | 1,269.33 | 48.77 |
| 4 | 10,000 | Python | 584.58 | 17.11 | 17.70 | 103.73 | 36.90 |

### What changed since the previous runs

The Python shop now reuses up to 16 threads for all three clients.
The old server created a thread for each GET, adding work to every page.
The [earlier single-request](bench/results/2027-01-01T190355Z-1c46844a341b.md)
and [four-request](bench/results/2027-01-01T190721Z-1c46844a341b.md)
runs used that server.

BLOOD's queue now keeps an extra copy of a request
only when a retry changes it. Changes to the server, queue, and link
handling landed between measurements, so these runs can't isolate the
effect of any one change.

BLOOD fetches and parses a fixed batch of up to four pages before running
handlers in queue order. The benchmark doesn't exercise adaptive scaling.
The server waits for all four requests for the first group of related
products before replying. A peak of four proves overlap only at that point.

Both BLOOD and the [Python server process](bench/README.md#measurement)
used more CPU time at four.
These measurements don't separate the cost of waiting for a batch from
the cost of serving and processing requests.

### How to read the comparison

- Crawlee for JavaScript 4.0.2 ran with its session pool on. BLOOD and
  Crawlee for Python 1.11.9 ran without one. The cost of the pool is unknown.
- JavaScript's peak memory on 10,000 pages ranged from 1,265.30 to
  1,270.55 MiB across both limits. The benchmark doesn't explain why.
- The install size for JavaScript includes `impit`, the default HTTP client of
  Crawlee 4. Install sizes exclude Node.js and Python themselves.
- The runs with four requests came after those with one, so run order and
  host load may have affected the results.

The static shop tests nested text, encoded links, character references,
script and comment decoys, and a few missing or stray end tags. It tests
two extraction selectors, `h1` and `span.price`. JavaScript's CheerioCrawler
uses `htmlparser2` here. Python's BeautifulSoupCrawler uses `html.parser`.
Matching these rows says little about harder cases such as misnested links
or tables. See the [separate Chromium comparisons](crawlee/tests/markup/README.md).

The crawler and threaded Python server shared four CPUs and 4 GiB. Waiting
for the server counts toward wall time. CPU and peak RSS in the table cover
only the client. These runs exclude public network latency, TLS handshakes,
and browser execution.

See the [single-request ranges](bench/results/2027-01-01T203058Z-cea983c87dc6.md),
[four-request ranges](bench/results/2027-01-01T203413Z-cea983c87dc6.md),
[host and VM checks](bench/results/2027-01-01T203058Z-cea983c87dc6.load.md), and
[method, raw samples, and commands](bench/README.md).

</details>

## What it is based on

Crawlee is a web scraping and browser automation library. This repository rewrites its two editions:

- [Crawlee for JavaScript and TypeScript](https://github.com/apify/crawlee)
- [Crawlee for Python](https://github.com/apify/crawlee-python)

## License

[Apify](https://apify.com) and its contributors develop Crawlee. This fork keeps Crawlee's [Apache License 2.0](LICENSE) and copyright notices. See [NOTICE](NOTICE) for credits to both upstream projects.

BLOOD is a separate project with its own [license](https://github.com/anomalyco/blood/blob/v0.0.29/LICENSE).
