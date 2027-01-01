# Where BLOOD differs from Crawlee

The same pages on loopback, crawled by BLOOD's `HttpCrawler`, Crawlee for Python 1.11.9 (`BeautifulSoupCrawler`)
and Crawlee for JavaScript 4.0.2 (`CheerioCrawler`). In 111 of 161 scenarios all three did the same.
The other 50 are below.

Every crawler ran with its defaults, apart from one retry per request, a timeout of 2 seconds and a fixed concurrency:
four for the scenarios that share a crawl, one for those that run alone (limits, order, 429, robots.txt, cookies,
extra requests and proxies). By default both Crawlees use a session pool and BLOOD doesn't. In the scenarios about cookies
and extra requests all three have a pool of one session.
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

## BLOOD should change

Both Crawlees agree here and BLOOD's behavior can hurt a crawl. 1 scenario.

| Scenario | BLOOD | Python | JavaScript | Why |
|---|---|---|---|---|
| gzip body with bytes after it | `a failed`<br>GET `a x2` | `a 200 "T"`<br>GET `a` | `a 200 "T"`<br>GET `a` | The page is complete, and other bytes follow it. Both Crawlees ignore them. BLOOD treats them as damage, tries again and loses the page. |

## Different on purpose

BLOOD differs from at least one Crawlee, and there is a reason for it. 26 scenarios.

| Scenario | BLOOD | Python | JavaScript | Why |
|---|---|---|---|---|
| redirect to itself | `a failed`<br>GET `a x11` | `a failed`<br>GET `a x42` | `a failed`<br>GET `a x22` | All three give up. BLOOD and JavaScript stop after 10 redirects, Python after 20. BLOOD doesn't retry, because the next try would end the same way. |
| 11 redirects | `0 failed`<br>GET `0, 1, 10, 2, 3, 4, 5, 6, 7, 8, 9` | `0 -> 11 200 "Goal"`<br>GET `0, 1, 10, 11, 2, 3, 4, 5, 6, 7, 8, 9` | `0 failed`<br>GET `0 x2, 1 x2, 10 x2, 2 x2, 3 x2, 4 x2, 5 x2, 6 x2, 7 x2, 8 x2, 9 x2` | BLOOD and JavaScript stop after 10 redirects, Python after 20. In BLOOD `max_redirects` changes that. BLOOD doesn't retry it. |
| 20 redirects | `0 failed`<br>GET `0, 1, 10, 2, 3, 4, 5, 6, 7, 8, 9` | `0 -> 20 200 "Goal"`<br>GET `0, 1, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 2, 20, 3, 4, 5, 6, 7, 8, 9` | `0 failed`<br>GET `0 x2, 1 x2, 10 x2, 2 x2, 3 x2, 4 x2, 5 x2, 6 x2, 7 x2, 8 x2, 9 x2` | BLOOD and JavaScript stop after 10 redirects, Python after 20. In BLOOD `max_redirects` changes that. BLOOD doesn't retry it. |
| 21 redirects | `0 failed`<br>GET `0, 1, 10, 2, 3, 4, 5, 6, 7, 8, 9` | `0 failed`<br>GET `0 x2, 1 x2, 10 x2, 11 x2, 12 x2, 13 x2, 14 x2, 15 x2, 16 x2, 17 x2, 18 x2, 19 x2, 2 x2, 20 x2, 3 x2, 4 x2, 5 x2, 6 x2, 7 x2, 8 x2, 9 x2` | `0 failed`<br>GET `0 x2, 1 x2, 10 x2, 2 x2, 3 x2, 4 x2, 5 x2, 6 x2, 7 x2, 8 x2, 9 x2` | All three give up. BLOOD and JavaScript stop after 10 redirects, Python after 20. BLOOD doesn't retry, because the next try would end the same way. |
| close always | `a failed`<br>GET `a x4` | `a failed`<br>GET `a x2` | `a failed`<br>GET `a x2` | The HTTP package repeats a GET once by itself if the connection closes without an answer. So each try can cost two requests. |
| content type application/json | `a 200 null end=None`<br>GET `a` | `a 200 "T"`<br>`b 200 "B"`<br>GET `a, b` | `a 200 "T"`<br>`b 200 "B"`<br>GET `a, b` | Both Crawlees extract the title and the link from HTML served as `application/json`. BLOOD gives the handler the body without a parsed document. |
| content type text/plain | `a 200 null end=None`<br>GET `a` | `a 200 "T"`<br>`b 200 "B"`<br>GET `a, b` | `a failed`<br>GET `a` | JavaScript refuses the type without a retry, Python parses it as HTML. BLOOD gives the handler the body without a parsed document. |
| content type image/png | `a 200 null end=None`<br>GET `a` | `a 200 "T"`<br>`b 200 "B"`<br>GET `a, b` | `a failed`<br>GET `a` | JavaScript refuses the type without a retry, Python parses it as HTML. BLOOD gives the handler the body without a parsed document. |
| content type application/octet-stream | `a 200 null end=None`<br>GET `a` | `a 200 "T"`<br>`b 200 "B"`<br>GET `a, b` | `a failed`<br>GET `a` | JavaScript refuses the type without a retry, Python parses it as HTML. BLOOD gives the handler the body without a parsed document. |
| gzip body in two members | `a 200 "T"`<br>GET `a` | `a 200 "T</" end=None`<br>GET `a` | `a 200 "T</" end=None`<br>GET `a` | A gzip file can have several parts, and RFC 1952 makes them one text. Both Crawlees stop after the first and save half a page. |
| x-gzip body | `a 200 "T"`<br>GET `a` | `a 200 null end=None`<br>GET `a` | `a 200 null end=None`<br>GET `a` | RFC 9110 makes `x-gzip` the same as `gzip`. BLOOD unpacks it. Neither Crawlee finds the title or the end of the page. |
| deflate body without a zlib header | `a 200 "T"`<br>GET `a` | `a failed`<br>GET `a x2` | `a failed`<br>GET `a x2` | Some servers send `deflate` without the zlib header that the standard asks for. BLOOD reads both forms. Both Crawlees fail the page. |
| deflate and gzip body | `a 200 "T"`<br>GET `a` | `a 200 null end=None`<br>GET `a` | `a 200 null end=None`<br>GET `a` | BLOOD undoes several codings in reverse order, as RFC 9110 says. Neither Crawlee finds the title or the end of the page. |
| unknown content coding | `a failed`<br>GET `a` | `a 200 "T"`<br>GET `a` | `a 200 "T"`<br>GET `a` | BLOOD refuses a coding that it can't undo and doesn't retry. Both Crawlees hand over the body as it came. Here it isn't compressed at all, so their text is right. With a body that is, it's unreadable. |
| link: same page, two fragments | `a 200 "A"`<br>`b#1 200 "B"`<br>GET `a, b` | `a 200 "A"`<br>`b#1 -> b 200 "B"`<br>GET `a, b` | `a 200 "A"`<br>`b#1 -> b 200 "B"`<br>GET `a, b` | Both Crawlees remove the fragment from the loaded URL. The pages fetched are the same. |
| seeds with two fragments | `a#1 200 "T"`<br>GET `a` | `a#1 -> a 200 "T"`<br>GET `a` | `a#1 -> a 200 "T"`<br>GET `a` | Both Crawlees remove the fragment from the loaded URL. The pages fetched are the same. |
| POST without a content type | `a 200 "T"`<br>Requests `POST a (Content-Type: text/plain; charset=utf-8, "{\"q\":\"café\"}")` | `a 200 "T"`<br>Requests `POST a ("{\"q\":\"café\"}")` | `a 200 "T"`<br>Requests `POST a ("{\"q\":\"café\"}")` | BLOOD names a text payload `text/plain; charset=utf-8` if the request has no content type. Both Crawlees send the same body without the header. |
| POST answered with 500 once | `a failed`<br>Requests `POST a (Content-Type: application/json, "{\"q\":\"café\"}")` | `a 200 "T"`<br>Requests `POST a (Content-Type: application/json, "{\"q\":\"café\"}") x2` | `a 200 "T"`<br>Requests `POST a (Content-Type: application/json, "{\"q\":\"café\"}") x2` | BLOOD never retries a POST, because the server may have acted on it before it failed. Both Crawlees send it again like a GET. |
| custom header and a redirect to another host | `a -> other:b 200 "B"`<br>GET `a (X-Test: 1), b` | `a -> other:b 200 "B"`<br>GET `a (X-Test: 1), b (X-Test: 1)` | `a -> other:b 200 "B"`<br>GET `a (X-Test: 1), b (X-Test: 1)` | BLOOD drops all headers of the request when a redirect leaves the origin, because one of them can be a key for the first site. Both Crawlees pass `X-Test` on to the other host. |
| handler blocks past its time limit | `b 200 "B"`<br>`busy-first/a 200 "T"`<br>GET `busy-first/a busy-first/a b` | `b 200 "B"`<br>`busy-first/a 200 "T"`<br>GET `busy-first/a b` | `b 200 "B"`<br>`busy-first/a 200 "T"`<br>GET `busy-first/a b` | The handler may take 1 second and blocks for 2.5 without an `await`. Both Crawlees notice the limit only when the handler gives control back, and by then it has succeeded. BLOOD checks the time when the handler returns, so the attempt fails and is retried. |
| 429 with Retry-After: 3600 | no row, no failure<br>GET `a` | `a failed`<br>`b 200 "B"`<br>GET `a b a a a a a a a a a` | `a failed`<br>`b 200 "B"`<br>GET `a a b` | The hour that the site asks for is over BLOOD's limit, so both requests stay in the queue and count as postponed. By default both Crawlees ignore the header and give up on `a`. |
| robots.txt | `a 200 "A"`<br>`no/but-this 200 "C"`<br>GET `/robots.txt a no/but-this hop` | `a 200 "A"`<br>`hop -> no/b 200 "B"`<br>`no/but-this 200 "C"`<br>GET `/robots.txt a no/but-this hop no/b` | `a 200 "A"`<br>`hop -> no/b 200 "B"`<br>`no/but-this 200 "C"`<br>GET `/robots.txt a no/but-this hop no/b` | BLOOD also checks the target of a redirect. Both Crawlees fetch the forbidden page. |
| robots.txt with gzip | `a 200 "A"`<br>`no/but-this 200 "C"`<br>GET `/robots.txt a no/but-this hop` | `a 200 "A"`<br>`hop -> no/b 200 "B"`<br>`no/but-this 200 "C"`<br>GET `/robots.txt a no/but-this hop no/b` | `a 200 "A"`<br>`hop -> no/b 200 "B"`<br>`no/but-this 200 "C"`<br>GET `/robots.txt a no/but-this hop no/b` | BLOOD also checks the target of a redirect. Both Crawlees fetch the forbidden page. |
| extra GET answered with 500 once | `a 200 "A"`<br>`extra a-extra 200`<br>GET `a a-extra a a-extra` | `a 200 "A"`<br>`extra a-extra 500`<br>GET `a a-extra` | `a 200 "A"`<br>`extra a-extra 500`<br>GET `a a-extra` | In both Crawlees the handler gets the answer with its status 500 and has to check it. This handler doesn't, so the page counts as done. In BLOOD `send_request` fails as a page would. The handler passes that on, and the retry asks for both again. |
| extra POST before the handler fails | `fail-last/a failed`<br>Requests `fail-last/a, POST fail-last/a-extra (Content-Type: application/octet-stream, bytes 00 ff 41 80)` | `extra fail-last/a-extra 200`<br>`fail-last/a 200 "A"`<br>Requests `fail-last/a, POST fail-last/a-extra (Content-Type: application/octet-stream, bytes 00 ff 41 80), fail-last/a, POST fail-last/a-extra (Content-Type: application/octet-stream, bytes 00 ff 41 80)` | `extra fail-last/a-extra 200`<br>`fail-last/a 200 "A"`<br>Requests `fail-last/a, POST fail-last/a-extra (Content-Type: application/octet-stream, bytes 00 ff 41 80), fail-last/a, POST fail-last/a-extra (Content-Type: application/octet-stream, bytes 00 ff 41 80)` | The handler sends a POST and then fails once. BLOOD doesn't retry the page after that, because the POST would go out twice. Both Crawlees retry it and send the POST again. |
| proxy refuses with 407 | `a failed`<br>GET `a (refused by the proxy), a (refused by the proxy)` | `a failed`<br>GET `a (refused by the proxy)` | `a 407 "Proxy login needed" end=None`<br>GET `a (refused by the proxy)` | BLOOD takes a 407 as a proxy that refuses, and retries. Python failed after one request to the refusing proxy. This crawl has only one proxy, so it doesn't show whether a retry would use another. JavaScript gives the proxy's error page to the handler, which saves it as if it were the page. |

## The two Crawlees disagree

BLOOD does the same as one of them. 23 scenarios.

| Scenario | BLOOD | Python | JavaScript | Why |
|---|---|---|---|---|
| status 400 | `a 400 "T"`<br>GET `a` | `a failed`<br>GET `a` | `a 400 "T"`<br>GET `a` | Python fails a page with this status at once. BLOOD and JavaScript give the page to the handler. |
| status 401 | `a failed`<br>GET `a x2` | `a failed`<br>GET `a x10` | `a failed`<br>GET `a x2` | Python changes the session up to 10 times and doesn't count that as a retry. BLOOD and JavaScript use the normal retries. |
| status 403 | `a failed`<br>GET `a x2` | `a failed`<br>GET `a x10` | `a failed`<br>GET `a x2` | Python changes the session up to 10 times and doesn't count that as a retry. BLOOD and JavaScript use the normal retries. |
| status 404 | `a 404 "T"`<br>GET `a` | `a failed`<br>GET `a` | `a 404 "T"`<br>GET `a` | Python fails a page with this status at once. BLOOD and JavaScript give the page to the handler. |
| status 410 | `a 410 "T"`<br>GET `a` | `a failed`<br>GET `a` | `a 410 "T"`<br>GET `a` | Python fails a page with this status at once. BLOOD and JavaScript give the page to the handler. |
| status 418 | `a 418 "T"`<br>GET `a` | `a failed`<br>GET `a` | `a 418 "T"`<br>GET `a` | Python fails a page with this status at once. BLOOD and JavaScript give the page to the handler. |
| status 404 with a link | `a 404 "T"`<br>`b 200 "B"`<br>GET `a, b` | `a failed`<br>GET `a` | `a 404 "T"`<br>`b 200 "B"`<br>GET `a, b` | Python fails a page with this status at once. BLOOD and JavaScript give the page to the handler. |
| content type None | `a 200 "T"`<br>`b 200 "B"`<br>GET `a, b` | `a 200 "T"`<br>`b 200 "B"`<br>GET `a, b` | `a failed`<br>GET `a` | JavaScript refuses a page without a content type. BLOOD and Python read it as HTML. |
| charset: iso-2022-jp in the header | `a 200 "日本語"`<br>GET `a` | `a 200 "日本語"`<br>GET `a` | `a failed`<br>GET `a x2` | JavaScript fails the page and tries it again in vain. BLOOD and Python read it. |
| charset: UTF-8 mark and another header | `a 200 "Café"`<br>GET `a` | `a 200 "Café"`<br>GET `a` | `a 200 "CafÃ©"`<br>GET `a` | The page starts with the byte order mark of UTF-8, and the header says `iso-8859-1`. BLOOD and Python follow the mark, as browsers do. JavaScript follows the header. |
| charset: UTF-16 mark without a header | `a 200 "Café"`<br>GET `a` | `a 200 "Café"`<br>GET `a` | `a 200 null end=None`<br>GET `a` | Only the byte order mark says that this is UTF-16. BLOOD and Python follow it. JavaScript finds neither the title nor the end of the page. |
| charset: unknown label | `a 200 "Café"`<br>GET `a` | `a 200 "Café"`<br>GET `a` | `a failed`<br>GET `a x2` | JavaScript fails a page whose header names an encoding that doesn't exist, and tries it again. BLOOD and Python read it as UTF-8, which it is here. |
| charset: euro sign as iso-8859-1 | `a 200 "5 €"`<br>GET `a` | `a 200 "5 €"`<br>GET `a` | `a 200 "5 "`<br>GET `a` | Browsers read `iso-8859-1` as `windows-1252`, which has the euro sign at this byte. So do BLOOD and Python. JavaScript saves a control character. |
| link: upper and lower case | `B 200 "B"`<br>`a 200 "A"`<br>`b 200 "B"`<br>GET `B, a, b` | `a 200 "A"`<br>`b 200 "B"`<br>GET `a, b` | `B 200 "B"`<br>`a 200 "A"`<br>`b 200 "B"`<br>GET `B, a, b` | Python ignores upper and lower case in the whole URL and loses the second page. BLOOD and JavaScript fetch both. |
| link: escaped letter | `%62 200 "B"`<br>`a 200 "A"`<br>`b 200 "B"`<br>GET `%62, a, b` | `a 200 "A"`<br>`b 200 "B"`<br>GET `a, b` | `%62 200 "B"`<br>`a 200 "A"`<br>`b 200 "B"`<br>GET `%62, a, b` | Python treats `%62` and `b` as one URL. BLOOD and JavaScript fetch both. |
| link: backslash | `a 200 "A"`<br>`b 200 "B"`<br>GET `a, b` | `a 200 "A"`<br>`x%5C..%5Cb failed`<br>GET `a, x%5C..%5Cb` | `a 200 "A"`<br>`b 200 "B"`<br>GET `a, b` | Python escapes the backslash. BLOOD and JavaScript read it as a slash, as browsers do. |
| link: in a template | `a 200 "A"`<br>GET `a` | `a 200 "A"`<br>GET `a` | `a 200 "A"`<br>`b 200 "B"`<br>GET `a, b` | JavaScript follows links inside a `template`. BLOOD and Python don't, and a browser doesn't show them. |
| POST with bytes | `a 200 "T"`<br>Requests `POST a (Content-Type: application/octet-stream, bytes 00 ff 41 80)` | `a 200 "T"`<br>Requests `POST a (Content-Type: application/octet-stream, bytes 00 ff 41 80)` | no row, no failure<br>no request recorded | The types of Crawlee for JavaScript allow only text as the payload of a queued request. Given bytes, it sent no POST and called no failure handler. BLOOD and Python send the bytes unchanged. From a handler, all three can send bytes. |
| PUT with bytes | `a 200 "T"`<br>Requests `PUT a (Content-Type: application/octet-stream, bytes 00 ff 41 80)` | `a 200 "T"`<br>Requests `PUT a (Content-Type: application/octet-stream, bytes 00 ff 41 80)` | no row, no failure<br>no request recorded | The types of Crawlee for JavaScript allow only text as the payload of a queued request. Given bytes, it sent no PUT and called no failure handler. BLOOD and Python send the bytes unchanged. From a handler, all three can send bytes. |
| order with one retry | `a 200 "A"`<br>`c0 200 "C0"`<br>`c1 200 "C1"`<br>`c2 200 "C2"`<br>`c3 200 "C3"`<br>`c4 200 "C4"`<br>`c5 200 "C5"`<br>GET `a c0 c1 c2 c3 c4 c5 c1` | `a 200 "A"`<br>`c0 200 "C0"`<br>`c1 200 "C1"`<br>`c2 200 "C2"`<br>`c3 200 "C3"`<br>`c4 200 "C4"`<br>`c5 200 "C5"`<br>GET `a c0 c1 c2 c3 c4 c5 c1` | `a 200 "A"`<br>`c0 200 "C0"`<br>`c1 200 "C1"`<br>`c2 200 "C2"`<br>`c3 200 "C3"`<br>`c4 200 "C4"`<br>`c5 200 "C5"`<br>GET `a c0 c1 c1 c2 c3 c4 c5` | JavaScript tries `c1` again at once. BLOOD and Python fetch the other pages first. |
| handler waits past its time limit | `b 200 "B"`<br>`slow-always/c failed`<br>`slow-first/a 200 "T"`<br>GET `slow-first/a slow-always/c slow-first/a slow-always/c b` | `b 200 "B"`<br>`slow-always/c failed`<br>`slow-first/a 200 "T"`<br>GET `slow-first/a slow-always/c slow-first/a slow-always/c b` | `b 200 "B"`<br>`slow-always/c failed`<br>`slow-first/a 200 "T"`<br>GET `slow-first/a slow-first/a slow-always/c slow-always/c b` | JavaScript tries a request again at once. BLOOD and Python go on with the next one first. The rows are the same. |
| 429 once | `a 200 "T"`<br>`b 200 "B"`<br>GET `a a b` | `a 200 "T"`<br>`b 200 "B"`<br>GET `a b a` | `a 200 "T"`<br>`b 200 "B"`<br>GET `a a b` | BLOOD pauses the host, so `a` is asked again before `b` goes out. JavaScript also retries `a` before `b`. Python fetches `b` first. |
| 429 with Retry-After: 1 | `a 200 "T"`<br>`b 200 "B"`<br>GET `a a b` | `a 200 "T"`<br>`b 200 "B"`<br>GET `a b a` | `a 200 "T"`<br>`b 200 "B"`<br>GET `a a b` | BLOOD pauses the host for the second that the site asks for. JavaScript also retries `a` before `b`. Python fetches `b` first. |
