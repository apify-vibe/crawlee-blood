# Where BLOOD differs from Crawlee

The same pages on loopback, crawled by BLOOD's `HttpCrawler`, Crawlee for Python 1.11.9 (`BeautifulSoupCrawler`)
and Crawlee for JavaScript 4.0.2 (`CheerioCrawler`). In 120 of 162 scenarios all three did the same.
The other 42 are below.

Every crawler ran with its defaults, apart from one retry per request, a timeout of 2 seconds and a fixed concurrency:
four for the scenarios that share a crawl, one for those that run alone (limits, order, 429, robots.txt, cookies,
extra requests and proxies). By default both Crawlees use a session pool and BLOOD doesn't. In the scenarios about cookies
and extra requests all three have a pool of one session.
For 429 scenarios, BLOOD's loopback probe sets `max_rate_limit_retries` to the job retry count, `cap_retry_after` to
`true` and `max_delay_ms` to 1000 so the comparison checks outcomes and request order rather than elapsed waits.
Public defaults stay unchanged.
The request handler saves the title and calls `enqueue_links` for the same hostname.

All three crawlers drop one trailing slash from the default request key. For example,
`https://crawlee.dev/` and `https://crawlee.dev` share the key `https://crawlee.dev`.
In the trailing slash scenario, each crawler fetched `b` once for the links `b` and `b/`.

Read `a -> b 200 "T"` as: the request for `a` ended at `b` with status 200, and a row with the title T was saved.
`GET` lists what the server was asked for. `x2` means twice. Without `x`, in the crawls that run alone, it is in order.
It says `Requests` if there are other methods, and those are named. The parentheses hold the body and the headers
`Content-Type`, `Cookie` and `X-Test`. `extra b 200` is a request that the handler for another page sent itself, with
`send_request` or `sendRequest`.

This file is generated from [parity.json](../reliability/parity.json). `scripts/test.sh reliability parity` runs the
[scenarios](../reliability/scenarios.py) again and fails if any of the three behaves differently from what is written here.
It covers HTTP crawls only, not `BrowserCrawler`. Features that BLOOD lacks altogether are in [gaps.md](gaps.md).

## Different on purpose

BLOOD differs from at least one Crawlee, and there is a reason for it. 1 scenario.

| Scenario | BLOOD | Python | JavaScript | Why |
|---|---|---|---|---|
| proxy refuses with 407 | `a failed`<br>GET `a (refused by the proxy), a (refused by the proxy)` | `a failed`<br>GET `a (refused by the proxy)` | `a 407 "Proxy login needed" end=None`<br>GET `a (refused by the proxy)` | BLOOD takes a 407 as a proxy that refuses, and retries. Python failed after one request to the refusing proxy. This crawl has only one proxy, so it doesn't show whether a retry would use another. JavaScript gives the proxy's error page to the handler, which saves it as if it were the page. |

## Safe by default, Crawlee compat mode matches

BLOOD keeps safer default behavior; enabling `crawlee_compat` matches upstream. 10 scenarios.

| Scenario | Compat matches | BLOOD (default) | BLOOD (compat) | Python | JavaScript | Why |
|---|---|---|---|---|---|---|
| gzip body in two members | Both | `a 200 "T"`<br>GET `a` | `a 200 "T</" end=None`<br>GET `a` | `a 200 "T</" end=None`<br>GET `a` | `a 200 "T</" end=None`<br>GET `a` | A gzip file can have several parts, and RFC 1952 makes them one text. Both Crawlees stop after the first and save half a page. With crawlee_compat BLOOD makes the same mistake. |
| x-gzip body | Both | `a 200 "T"`<br>GET `a` | `a 200 null end=None`<br>GET `a` | `a 200 null end=None`<br>GET `a` | `a 200 null end=None`<br>GET `a` | RFC 9110 makes `x-gzip` the same as `gzip`. BLOOD unpacks it. Neither Crawlee finds the title or the end of the page. With crawlee_compat BLOOD makes the same mistake. |
| deflate body without a zlib header | Both | `a 200 "T"`<br>GET `a` | `a failed`<br>GET `a x2` | `a failed`<br>GET `a x2` | `a failed`<br>GET `a x2` | Some servers send `deflate` without the zlib header that the standard asks for. BLOOD reads both forms. Both Crawlees fail the page. With crawlee_compat BLOOD makes the same mistake. |
| deflate and gzip body | Both | `a 200 "T"`<br>GET `a` | `a 200 null end=None`<br>GET `a` | `a 200 null end=None`<br>GET `a` | `a 200 null end=None`<br>GET `a` | BLOOD undoes several codings in reverse order, as RFC 9110 says. Neither Crawlee finds the title or the end of the page. With crawlee_compat BLOOD makes the same mistake. |
| POST answered with 500 once | Both | `a failed`<br>Requests `POST a (Content-Type: application/json, "{\"q\":\"café\"}")` | `a 200 "T"`<br>Requests `POST a (Content-Type: application/json, "{\"q\":\"café\"}") x2` | `a 200 "T"`<br>Requests `POST a (Content-Type: application/json, "{\"q\":\"café\"}") x2` | `a 200 "T"`<br>Requests `POST a (Content-Type: application/json, "{\"q\":\"café\"}") x2` | By default BLOOD never retries a POST, because the server may have acted on it before it failed. In compatibility mode it retries a 500 on POST like both Crawlees. |
| custom header and a redirect to another host | Both | `a -> other:b 200 "B"`<br>GET `a (X-Test: 1), b` | `a -> other:b 200 "B"`<br>GET `a (X-Test: 1), b (X-Test: 1)` | `a -> other:b 200 "B"`<br>GET `a (X-Test: 1), b (X-Test: 1)` | `a -> other:b 200 "B"`<br>GET `a (X-Test: 1), b (X-Test: 1)` | By default BLOOD drops custom headers on a change of origin. In compatibility mode it sends X-Test to b, as both Crawlees do. Custom headers can contain private data. |
| handler blocks past its time limit | Both | `b 200 "B"`<br>`busy-first/a 200 "T"`<br>GET `busy-first/a busy-first/a b` | `b 200 "B"`<br>`busy-first/a 200 "T"`<br>GET `busy-first/a b` | `b 200 "B"`<br>`busy-first/a 200 "T"`<br>GET `busy-first/a b` | `b 200 "B"`<br>`busy-first/a 200 "T"`<br>GET `busy-first/a b` | The handler may take 1 second and blocks for 2.5 without an `await`. By default BLOOD rejects the overdue attempt and retries. In compatibility mode it commits the finished result as both Crawlees do. |
| robots.txt | Both | `a 200 "A"`<br>`no/but-this 200 "C"`<br>GET `/robots.txt a no/but-this hop` | `a 200 "A"`<br>`hop -> no/b 200 "B"`<br>`no/but-this 200 "C"`<br>GET `/robots.txt a no/but-this hop no/b` | `a 200 "A"`<br>`hop -> no/b 200 "B"`<br>`no/but-this 200 "C"`<br>GET `/robots.txt a no/but-this hop no/b` | `a 200 "A"`<br>`hop -> no/b 200 "B"`<br>`no/but-this 200 "C"`<br>GET `/robots.txt a no/but-this hop no/b` | BLOOD checks the redirect target by default. In compatibility mode it checks the queued URL only, so both Crawlees and BLOOD follow hop to no/b. |
| robots.txt with gzip | Both | `a 200 "A"`<br>`no/but-this 200 "C"`<br>GET `/robots.txt a no/but-this hop` | `a 200 "A"`<br>`hop -> no/b 200 "B"`<br>`no/but-this 200 "C"`<br>GET `/robots.txt a no/but-this hop no/b` | `a 200 "A"`<br>`hop -> no/b 200 "B"`<br>`no/but-this 200 "C"`<br>GET `/robots.txt a no/but-this hop no/b` | `a 200 "A"`<br>`hop -> no/b 200 "B"`<br>`no/but-this 200 "C"`<br>GET `/robots.txt a no/but-this hop no/b` | BLOOD checks the redirect target by default. In compatibility mode it checks the queued URL only, so both Crawlees and BLOOD follow hop to no/b. |
| extra POST before the handler fails | Both | `fail-last/a failed`<br>Requests `fail-last/a, POST fail-last/a-extra (Content-Type: application/octet-stream, bytes 00 ff 41 80)` | `extra fail-last/a-extra 200`<br>`fail-last/a 200 "A"`<br>Requests `fail-last/a, POST fail-last/a-extra (Content-Type: application/octet-stream, bytes 00 ff 41 80), fail-last/a, POST fail-last/a-extra (Content-Type: application/octet-stream, bytes 00 ff 41 80)` | `extra fail-last/a-extra 200`<br>`fail-last/a 200 "A"`<br>Requests `fail-last/a, POST fail-last/a-extra (Content-Type: application/octet-stream, bytes 00 ff 41 80), fail-last/a, POST fail-last/a-extra (Content-Type: application/octet-stream, bytes 00 ff 41 80)` | `extra fail-last/a-extra 200`<br>`fail-last/a 200 "A"`<br>Requests `fail-last/a, POST fail-last/a-extra (Content-Type: application/octet-stream, bytes 00 ff 41 80), fail-last/a, POST fail-last/a-extra (Content-Type: application/octet-stream, bytes 00 ff 41 80)` | The handler sends a POST and then fails once. By default BLOOD doesn't retry the page after that, because the POST would go out twice. In compatibility mode it retries the page and sends the POST again, as both Crawlees do. |

## The two Crawlees disagree

BLOOD does the same as one of them. 31 scenarios (17 JavaScript, 14 Python).

| Scenario | Matches | BLOOD | Python | JavaScript | Why |
|---|---|---|---|---|---|
| status 400 | JavaScript | `a 400 "T"`<br>GET `a` | `a failed`<br>GET `a` | `a 400 "T"`<br>GET `a` | BLOOD and JavaScript pass the response to the handler on the first attempt. Python fails the request. |
| status 401 | JavaScript | `a failed`<br>GET `a x2` | `a failed`<br>GET `a x10` | `a failed`<br>GET `a x2` | BLOOD and JavaScript retry once, then fail the request. Python rotates sessions before using its retry budget. |
| status 403 | JavaScript | `a failed`<br>GET `a x2` | `a failed`<br>GET `a x10` | `a failed`<br>GET `a x2` | BLOOD and JavaScript retry once, then fail the request. Python rotates sessions before using its retry budget. |
| status 404 | JavaScript | `a 404 "T"`<br>GET `a` | `a failed`<br>GET `a` | `a 404 "T"`<br>GET `a` | BLOOD and JavaScript pass the response to the handler on the first attempt. Python fails the request. |
| status 410 | JavaScript | `a 410 "T"`<br>GET `a` | `a failed`<br>GET `a` | `a 410 "T"`<br>GET `a` | BLOOD and JavaScript pass the response to the handler on the first attempt. Python fails the request. |
| status 418 | JavaScript | `a 418 "T"`<br>GET `a` | `a failed`<br>GET `a` | `a 418 "T"`<br>GET `a` | BLOOD and JavaScript pass the response to the handler on the first attempt. Python fails the request. |
| status 404 with a link | JavaScript | `a 404 "T"`<br>`b 200 "B"`<br>GET `a, b` | `a failed`<br>GET `a` | `a 404 "T"`<br>`b 200 "B"`<br>GET `a, b` | BLOOD and JavaScript save the title of the 404 page and follow its link to b. Python stops at the 404. |
| redirect to itself | JavaScript | `a failed`<br>GET `a x22` | `a failed`<br>GET `a x42` | `a failed`<br>GET `a x22` | All three give up. BLOOD and JavaScript stop after 10 redirects and retry once; Python stops after 20. |
| 11 redirects | JavaScript | `0 failed`<br>GET `0 x2, 1 x2, 10 x2, 2 x2, 3 x2, 4 x2, 5 x2, 6 x2, 7 x2, 8 x2, 9 x2` | `0 -> 11 200 "Goal"`<br>GET `0, 1, 10, 11, 2, 3, 4, 5, 6, 7, 8, 9` | `0 failed`<br>GET `0 x2, 1 x2, 10 x2, 2 x2, 3 x2, 4 x2, 5 x2, 6 x2, 7 x2, 8 x2, 9 x2` | BLOOD and JavaScript stop after 10 redirects and retry once; Python stops after 20. In BLOOD `max_redirects` changes that. |
| 20 redirects | JavaScript | `0 failed`<br>GET `0 x2, 1 x2, 10 x2, 2 x2, 3 x2, 4 x2, 5 x2, 6 x2, 7 x2, 8 x2, 9 x2` | `0 -> 20 200 "Goal"`<br>GET `0, 1, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 2, 20, 3, 4, 5, 6, 7, 8, 9` | `0 failed`<br>GET `0 x2, 1 x2, 10 x2, 2 x2, 3 x2, 4 x2, 5 x2, 6 x2, 7 x2, 8 x2, 9 x2` | BLOOD and JavaScript stop after 10 redirects and retry once; Python stops after 20. In BLOOD `max_redirects` changes that. |
| 21 redirects | JavaScript | `0 failed`<br>GET `0 x2, 1 x2, 10 x2, 2 x2, 3 x2, 4 x2, 5 x2, 6 x2, 7 x2, 8 x2, 9 x2` | `0 failed`<br>GET `0 x2, 1 x2, 10 x2, 11 x2, 12 x2, 13 x2, 14 x2, 15 x2, 16 x2, 17 x2, 18 x2, 19 x2, 2 x2, 20 x2, 3 x2, 4 x2, 5 x2, 6 x2, 7 x2, 8 x2, 9 x2` | `0 failed`<br>GET `0 x2, 1 x2, 10 x2, 2 x2, 3 x2, 4 x2, 5 x2, 6 x2, 7 x2, 8 x2, 9 x2` | All three give up. BLOOD and JavaScript stop after 10 redirects and retry once; Python stops after 20. |
| content type text/plain | Python | `a 200 "T"`<br>`b 200 "B"`<br>GET `a, b` | `a 200 "T"`<br>`b 200 "B"`<br>GET `a, b` | `a failed`<br>GET `a` | JavaScript refuses the type without a retry. BLOOD and Python read the page as HTML. |
| content type image/png | Python | `a 200 "T"`<br>`b 200 "B"`<br>GET `a, b` | `a 200 "T"`<br>`b 200 "B"`<br>GET `a, b` | `a failed`<br>GET `a` | JavaScript refuses the type without a retry. BLOOD and Python read the page as HTML. |
| content type application/octet-stream | Python | `a 200 "T"`<br>`b 200 "B"`<br>GET `a, b` | `a 200 "T"`<br>`b 200 "B"`<br>GET `a, b` | `a failed`<br>GET `a` | JavaScript refuses the type without a retry. BLOOD and Python read the page as HTML. |
| content type None | Python | `a 200 "T"`<br>`b 200 "B"`<br>GET `a, b` | `a 200 "T"`<br>`b 200 "B"`<br>GET `a, b` | `a failed`<br>GET `a` | JavaScript refuses a page without a content type. BLOOD and Python read it as HTML. |
| charset: iso-2022-jp in the header | Python | `a 200 "日本語"`<br>GET `a` | `a 200 "日本語"`<br>GET `a` | `a failed`<br>GET `a x2` | JavaScript fails the page and tries it again in vain. BLOOD and Python read it. |
| charset: UTF-8 mark and another header | Python | `a 200 "Café"`<br>GET `a` | `a 200 "Café"`<br>GET `a` | `a 200 "CafÃ©"`<br>GET `a` | The page starts with the byte order mark of UTF-8, and the header says `iso-8859-1`. BLOOD and Python follow the mark, as browsers do. JavaScript follows the header. |
| charset: UTF-16 mark without a header | Python | `a 200 "Café"`<br>GET `a` | `a 200 "Café"`<br>GET `a` | `a 200 null end=None`<br>GET `a` | Only the byte order mark says that this is UTF-16. BLOOD and Python follow it. JavaScript finds neither the title nor the end of the page. |
| charset: unknown label | Python | `a 200 "Café"`<br>GET `a` | `a 200 "Café"`<br>GET `a` | `a failed`<br>GET `a x2` | JavaScript fails a page whose header names an encoding that doesn't exist, and tries it again. BLOOD and Python read it as UTF-8, which it is here. |
| charset: euro sign as iso-8859-1 | Python | `a 200 "5 €"`<br>GET `a` | `a 200 "5 €"`<br>GET `a` | `a 200 "5 "`<br>GET `a` | Browsers read `iso-8859-1` as `windows-1252`, which has the euro sign at this byte. So do BLOOD and Python. JavaScript saves a control character. |
| link: upper and lower case | JavaScript | `B 200 "B"`<br>`a 200 "A"`<br>`b 200 "B"`<br>GET `B, a, b` | `a 200 "A"`<br>`b 200 "B"`<br>GET `a, b` | `B 200 "B"`<br>`a 200 "A"`<br>`b 200 "B"`<br>GET `B, a, b` | BLOOD and JavaScript fetch both B and b. Python treats them as one URL. |
| link: escaped letter | JavaScript | `%62 200 "B"`<br>`a 200 "A"`<br>`b 200 "B"`<br>GET `%62, a, b` | `a 200 "A"`<br>`b 200 "B"`<br>GET `a, b` | `%62 200 "B"`<br>`a 200 "A"`<br>`b 200 "B"`<br>GET `%62, a, b` | BLOOD and JavaScript fetch both %62 and b. Python treats them as one URL. |
| link: backslash | JavaScript | `a 200 "A"`<br>`b 200 "B"`<br>GET `a, b` | `a 200 "A"`<br>`x%5C..%5Cb failed`<br>GET `a, x%5C..%5Cb` | `a 200 "A"`<br>`b 200 "B"`<br>GET `a, b` | BLOOD and JavaScript treat backslashes as path separators and reach b. Python escapes the backslashes. |
| link: in a template | Python | `a 200 "A"`<br>GET `a` | `a 200 "A"`<br>GET `a` | `a 200 "A"`<br>`b 200 "B"`<br>GET `a, b` | BLOOD and Python skip the link inside the template. JavaScript follows it. |
| POST with bytes | Python | `a 200 "T"`<br>Requests `POST a (Content-Type: application/octet-stream, bytes 00 ff 41 80)` | `a 200 "T"`<br>Requests `POST a (Content-Type: application/octet-stream, bytes 00 ff 41 80)` | no row, no failure<br>no request recorded | BLOOD and Python send all four bytes unchanged as application/octet-stream. JavaScript sends no POST for this queued request. |
| PUT with bytes | Python | `a 200 "T"`<br>Requests `PUT a (Content-Type: application/octet-stream, bytes 00 ff 41 80)` | `a 200 "T"`<br>Requests `PUT a (Content-Type: application/octet-stream, bytes 00 ff 41 80)` | no row, no failure<br>no request recorded | BLOOD and Python send all four bytes unchanged as application/octet-stream. JavaScript sends no PUT for this queued request. |
| order with one retry | Python | `a 200 "A"`<br>`c0 200 "C0"`<br>`c1 200 "C1"`<br>`c2 200 "C2"`<br>`c3 200 "C3"`<br>`c4 200 "C4"`<br>`c5 200 "C5"`<br>GET `a c0 c1 c2 c3 c4 c5 c1` | `a 200 "A"`<br>`c0 200 "C0"`<br>`c1 200 "C1"`<br>`c2 200 "C2"`<br>`c3 200 "C3"`<br>`c4 200 "C4"`<br>`c5 200 "C5"`<br>GET `a c0 c1 c2 c3 c4 c5 c1` | `a 200 "A"`<br>`c0 200 "C0"`<br>`c1 200 "C1"`<br>`c2 200 "C2"`<br>`c3 200 "C3"`<br>`c4 200 "C4"`<br>`c5 200 "C5"`<br>GET `a c0 c1 c1 c2 c3 c4 c5` | JavaScript tries `c1` again at once. BLOOD and Python fetch the other pages first. |
| handler waits past its time limit | Python | `b 200 "B"`<br>`slow-always/c failed`<br>`slow-first/a 200 "T"`<br>GET `slow-first/a slow-always/c slow-first/a slow-always/c b` | `b 200 "B"`<br>`slow-always/c failed`<br>`slow-first/a 200 "T"`<br>GET `slow-first/a slow-always/c slow-first/a slow-always/c b` | `b 200 "B"`<br>`slow-always/c failed`<br>`slow-first/a 200 "T"`<br>GET `slow-first/a slow-first/a slow-always/c slow-always/c b` | JavaScript tries a request again at once. BLOOD and Python go on with the next one first. The rows are the same. |
| 429 once | JavaScript | `a 200 "T"`<br>`b 200 "B"`<br>GET `a a b` | `a 200 "T"`<br>`b 200 "B"`<br>GET `a b a` | `a 200 "T"`<br>`b 200 "B"`<br>GET `a a b` | BLOOD and JavaScript retry a before fetching b. Python fetches b before retrying a. |
| 429 with Retry-After: 1 | JavaScript | `a 200 "T"`<br>`b 200 "B"`<br>GET `a a b` | `a 200 "T"`<br>`b 200 "B"`<br>GET `a b a` | `a 200 "T"`<br>`b 200 "B"`<br>GET `a a b` | With a one-second Retry-After, BLOOD and JavaScript retry a before fetching b. Python fetches b first. The comparison checks request order only. |
| 429 with Retry-After: 3600 | JavaScript | `a failed`<br>`b 200 "B"`<br>GET `a a b` | `a failed`<br>`b 200 "B"`<br>GET `a b a a a a a a a a a` | `a failed`<br>`b 200 "B"`<br>GET `a a b` | With the bounded loopback probe settings, BLOOD and JavaScript request `a` twice before fetching `b`. Python fetches `b` between the first and second requests for `a`, with ten requests for `a` in total. The comparison checks outcomes and request order only. |
