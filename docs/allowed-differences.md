# Allowed differences from Crawlee for JavaScript

Crawlee in BLOOD does what [Crawlee for JavaScript](https://github.com/apify/crawlee) 4.0.2 does, unless one of these
four reasons holds. They are the rules of [Crawlee for Rust][rs], whose list links from here where it has the same entry.

1. **Optimization.** We decided on it because it makes crawls cheaper or faster.
2. **Probable JS bug.** JavaScript very likely doesn't do this on purpose.
3. **Much better idiomatic way.** The JavaScript way would be convoluted in BLOOD. These are rare.
4. **Extra.** An explicit feature that JavaScript doesn't have.

Every other difference is a parity bug. It stands under [Differences to fix](#differences-to-fix) until it's fixed.

[rs]: https://github.com/apify/crawlee-rs/blob/21ee2b517e9b00686a91cf2354a425dfad188a91/conformance/allowed-differences.md

## Scenarios

The [parity test](../reliability/README.md#parity) crawls the same pages with both. Of the 188 scenarios, 168 do the
same as Crawlee for JavaScript, and 20 don't. [parity.md](parity.md) has what each crawler did, also where only
Crawlee for Python differs.

The test reads this table. It fails for a difference that isn't here, and for one that is here but is gone.

| Scenario | Kind | Entry |
|---|---|---|
| gzip body in two members | Probable JS bug | Compressed pages that are saved damaged |
| x-gzip body | Probable JS bug | Compressed pages that are saved damaged |
| deflate body without a zlib header | Probable JS bug | Compressed pages that are saved damaged |
| deflate and gzip body | Probable JS bug | Compressed pages that are saved damaged |
| charset: iso-2022-jp in the header | Probable JS bug | Charset labels and byte order marks |
| charset: UTF-8 mark and another header | Probable JS bug | Charset labels and byte order marks |
| charset: UTF-16 mark without a header | Probable JS bug | Charset labels and byte order marks |
| charset: euro sign as iso-8859-1 | Probable JS bug | Charset labels and byte order marks |
| robots.txt | Probable JS bug | Redirects to pages that robots.txt forbids |
| robots.txt with gzip | Probable JS bug | Redirects to pages that robots.txt forbids |
| proxy refuses with 407 | Probable JS bug | The error page of a proxy |
| 429 with Retry-After: 3600 | Probable JS bug | No pause after a 429 |
| POST with bytes | Probable JS bug | Queued requests with bytes |
| PUT with bytes | Probable JS bug | Queued requests with bytes |
| order with one retry | Probable JS bug | Where a retry goes in the queue |
| handler waits past its time limit | Probable JS bug | Where a retry goes in the queue |
| handler blocks past its time limit | Better idiomatic way | Handlers that block |
| POST answered with 500 once | Extra | No repeated POST |
| extra POST before the handler fails | Extra | No repeated POST |
| custom header and a redirect to another host | Extra | Headers and payloads stay on their origin |

`crawlee_compat: true` turns twelve of them off: the compressed pages, both for robots.txt, the error page of a proxy,
the 429, handlers that block, and the three extras. BLOOD then does what JavaScript does, and the test checks that too.

## Optimizations

| Area | Crawlee for JavaScript | BLOOD | Why |
|---|---|---|---|
| robots.txt lookups | Requests that need the file before it's cached each fetch it | One lookup per origin. A failed one counts for the requests that start together and is then tried again | The site gets one request instead of one for each page that starts at the same time. [Crawlee for Rust][rs] has the same under "robots.txt files" |
| HTTP/3 | Every impit client opens a UDP socket with a buffer of at least 2 MB, whether HTTP/3 is on or not | HTTP/3 needs a separate build of `crawlee_impit` and is off by default | Each session with a proxy has a client of its own, and a proxied request never uses HTTP/3. [Crawlee for Rust][rs] has the same under "HTTP/3 support" |
| CPU signal of the autoscaled pool | Overloaded above 40% of the window, over the last 5 s | Overloaded above 90% CPU, and the start window is 20 s | With the JavaScript values a crawl near its best throughput keeps stopping and starting. [Crawlee for Rust][rs] measured this, see "CPU load signal and start window". Set `max_cpu_percent` and `current_history_ms` to change it |
| When `HttpCrawler` reads the body of a page | After the `postNavigationHooks`, so one that throws stops the download | Before them, so they also get `page.body` and `page.document` | A worker loads the whole page while the caller runs hooks and handlers. If it stopped for a hook after the headers, it would hold an open connection until the caller gets to that page. `timeout_ms` and `max_decoded_bytes` still end a download that is slow or large |

## Probable JS bugs

| Area | Crawlee for JavaScript | BLOOD | Why it's probably a bug |
|---|---|---|---|
| Compressed pages that are saved damaged | Of a gzip body with two members the handler gets the first. `x-gzip` and `deflate, gzip` reach it as compressed bytes. `deflate` without a zlib header fails | Unpacks all of them | The page counts as a success, but half of it or all of it is missing, and nothing says so. RFC 1952 makes several members one file, and RFC 9110 makes `x-gzip` the same as `gzip` and lets a server stack codings. Browsers read `deflate` in both forms |
| Charset labels and byte order marks | `iconv-lite` resolves the label. It doesn't know `iso-2022-jp`, so the page fails. A byte order mark is ignored: a UTF-8 page sent as `iso-8859-1` gives `CafÃ©`, and a UTF-16 page without a label has no title. `€` in a page sent as `iso-8859-1` becomes a control character. `hex` and `base64` encode raw bytes into ASCII text, and bare `utf16` without a BOM guesses byte order | Follows the [WHATWG Encoding Standard](https://encoding.spec.whatwg.org/) first, as browsers do, then falls back to `iconv-lite` labels (DOS/Mac code pages, UTF-32, CESU-8, UTF-7, UTF-7-IMAP). A mark decides before the label, and `iso-8859-1` means `windows-1252`. `hex`, `base64` and `base64url` decode as UTF-8, and bare `utf16` without a BOM maps to UTF-16LE | The crawler saves text that nobody sees in a browser. [Crawlee for Rust][rs] does the same as BLOOD under "Charset labels" (including UTF-8 for `hex`/`base64`/`base64url` and UTF-16LE for bare `utf16`), but counts it as a design difference, because JavaScript chose `iconv-lite` |
| Redirects to pages that robots.txt forbids | With `respectRobotsTxtFile` only the queued URL is checked. A redirect to a forbidden path is followed, and its page reaches the handler | Checks every hop and skips the page | The option says that it skips URLs that aren't allowed. The site gets a request that its robots.txt forbids |
| A hook that changes the URL | The crawler loads the new URL. It asks robots.txt and waits for the domain only for the queued one | The attempt fails, and the error says why. Queue another request instead | With `respectRobotsTxtFile` the page of a forbidden URL reaches the handler |
| The error page of a proxy | When a proxy refuses a plain HTTP request with 407, its error page goes to the handler as the page | Counts as a proxy that refuses, and the retry takes another one | The dataset gets the text of the proxy under the URL of the site |
| No pause after a 429 | The request is tried again at once, as an ordinary retry, whatever `Retry-After` says. Only with `sameDomainDelaySecs` or a `ThrottlingRequestManager` the crawler waits. A 429 for robots.txt allows every page | The host gets a pause as long as `Retry-After` asks for, or one that grows, and the request keeps its retries. If the pause is longer than `max_rate_limit_ms`, the requests stay in the queue. With `crawlee_compat` and without `same_domain_delay_ms` or `throttling` it does what JavaScript does | JavaScript [logs a warning](https://github.com/apify/crawlee/blob/v4.0.2/packages/basic-crawler/src/internals/basic-crawler.ts#L2633) that it doesn't honour `Retry-After` and names the option that would. A server that has too many requests gets the next one at once, and the retries are used up before the pause is over |
| Uses of a session | A use counts when the attempt ends, so attempts that run together can take a session past `maxUsageCount` | A use counts when the attempt starts | The option says how often a session may be used |
| Queued requests with bytes | `Request` accepts a `Uint8Array` as its payload. A queued request with one is never sent, and no handler hears of it | Sends the bytes as they are | The request is lost, and the crawl counts neither a success nor a failure. The [schema](https://github.com/apify/crawlee/blob/v4.0.2/packages/core/src/request.ts#L37) names `Uint8Array` |
| Where a retry goes in the queue | The queue in memory hands out a request that failed again at once, before those that were added after it | It goes to the end of the queue | The crawler puts it back [without `forefront`](https://github.com/apify/crawlee/blob/v4.0.2/packages/basic-crawler/src/internals/basic-crawler.ts#L3022) and asks for the front only after a rate limit. The queue gives it a new `orderNo`, but fetches by insertion order. [Crawlee for Rust][rs] lists the same bug under "Where a reclaimed request goes in the in-memory queue" |

## Much better idiomatic ways

| Area | Crawlee for JavaScript | BLOOD | Why |
|---|---|---|---|
| Handlers that block | The time limit ends a handler that waits. One that blocks the event loop past its limit and then returns counts as a success, because the timer never ran | The limit counts for both, and the attempt is rolled back | A BLOOD handler is a plain function without `await`, so the crawler can't tell waiting from blocking. It needs one rule, and this one keeps the limit. [Crawlee for Rust][rs] differs in the same place under "Request handler timeouts" |
| How a run scales | `run()` always scales by itself, up to 200 requests | `run` sends one request at a time, `run_concurrent` a fixed number, and `run_autoscaled` scales | A BLOOD function names what it uses. `run` works in a program without threads, and only the other two need `std.tasks.Tasks` |
| Where data goes | Storages are written to `./storage` unless `persistStorage` is off | Storages stay in memory. `run_with_checkpoints` and `Context.save` write them | Only functions that write files need `std.sys.Fs`, so a crawler without checkpoints can't touch the disk |
| Parsing HTML | `htmlparser2`, which doesn't follow the HTML standard | Our own parser follows the standard, as browsers do. A `<tr>` in a `<table>` gets a `<tbody>`, and `select` leaves out the content of a `template`. `enqueue_links` follows links in templates, like JavaScript | A selector that works in a browser works here. [Crawlee for Rust][rs] differs in the same way under "Parsing HTML" |
| The page of a request with `skipNavigation` | Reading `response`, `body` or `$` throws, and the request fails without a retry | `page` has status 0 and is empty | BLOOD has no getters that fail. [Crawlee for Rust][rs] differs in the same place under "`skipNavigation`" |
| `alwaysEnqueue` in a `RequestList` | The list takes the request and has made its key already | `RequestList` refuses `always_enqueue` and names `request.draw_key()?`, which makes such a key | A `Request` in BLOOD is plain data, and making a random key needs `std.sys.Random`. The queue makes its keys without it, because it sees all others. A list doesn't |
| The HTTP client | `impit`, which looks like a browser in TLS and HTTP/2 | BLOOD's own client. `crawlee_impit` adds impit | impit is Rust code outside BLOOD, and nobody should need it to build a crawler. [Crawlee for Rust][rs] has the same under "Default HTTP client" |
| Handlers with I/O | Any stored router function can call `sendRequest` | Stored `Router` functions are pure; handlers that call `send_request` use `run_*_with_handler` or an `HttpHandler` / `BasicHandler` / `BrowserHandler` service layer | BLOOD functions name their services in `needs`, and stored `fn` values carry none. Inline handlers and service layers work across `HttpCrawler`, `BasicCrawler`, and `BrowserCrawler` in every run mode (sequential without `Tasks`, concurrent, autoscaled, and checkpoints) without loosening BLOOD's effect system |
| Hooks of `BrowserCrawler` | `preNavigationHooks` and `postNavigationHooks` are functions in the options, and use `page` of Playwright or Puppeteer and `gotoOptions` | A `BrowserHooks` layer or two inline functions, run with `run_with_hooks` or `run_with_inline_hooks`. They get the open tab as `BrowserPage`, whose `send` takes every command of the DevTools Protocol. `wait_until`, `referrer` and `extend_timeout` stand for `gotoOptions` | The same reason as for handlers with I/O: a hook that talks to the browser needs the network, and a stored function has no services |

## Extras

The first five are safe defaults, which JavaScript doesn't have. `crawlee_compat` turns the first two off.

| Extra | What it does | Why keep it |
|---|---|---|
| No repeated POST | A POST isn't sent again after a 500, or after its handler failed. JavaScript retries it | The server may have acted on the first one, so a retry can order twice |
| Headers and payloads stay on their origin | A redirect to another origin drops custom headers, and one that would take a payload there fails. JavaScript sends both. An explicit `send_request_with` call that overrides `url` to another origin still inherits the page request's headers and payload unless overridden, matching JavaScript | Custom headers and payloads can hold private data, and the redirect decides who gets them |
| Private addresses and plain HTTP need permission | `client.allow_private_ips` and `client.allow_http` are off by default. JavaScript asks any address | A link or a redirect can't make the crawler read a service on your own network |
| A browser context for each session | `BrowserCrawler` opens each attempt in a context of its own, with the cookies of its session. So a page finds no cookie, `localStorage` or cached file of a page with another session. In JavaScript all pages of a browser share one context, unless `useIncognitoPages` is set. `session_pool: .None` gives BLOOD's pages one tab, which shares everything | A session stands for one visitor. In a shared context the login of one session goes along with the pages of another. The price is that each page loads its files anew |
| Saved sessions need permission | Checkpoints hold the sessions only with `persist_enabled`. JavaScript writes them to the key-value store | The record has the cookies as plain text, logins too |
| A name for robots.txt | With `respect_robots_txt` the crawler says `User-Agent: CrawleeBlood` and looks for rules for that name, then for `*`. JavaScript checks the rules for `*` and sends the headers of a browser | A site can allow or block this crawler by name, which RFC 9309 expects |
| `always_enqueue` with a key of your own | The queue takes the request and puts its characters in front of your key. JavaScript throws if a request has both `uniqueKey` and `alwaysEnqueue` | Every `Request` in BLOOD has its key as a plain field, and nothing says who set it. The result is what both settings ask for: a new request whose key still names yours |
| `crawlee_compat` | Turns off the defaults that protect a crawl, so that it does what JavaScript does | For a crawler that is ported and has to give the same rows |

## Differences to fix

None of the four reasons holds for these, so they are parity bugs. No scenario covers them yet.

| Area | Crawlee for JavaScript | BLOOD today |
|---|---|---|
| Options of a crawler | `keepAlive`, `statusMessageCallback` | None of them |
