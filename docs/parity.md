# Where BLOOD differs from Crawlee

The same pages on loopback, crawled by BLOOD's `HttpCrawler`, Crawlee for Python 1.11.9 (`BeautifulSoupCrawler`)
and Crawlee for JavaScript 3.18.4 (`CheerioCrawler`). In 94 of 143 scenarios all three did the same.
The other 49 are below.

Every crawler ran with its defaults, apart from one retry per request, a timeout of 2 seconds and a fixed concurrency:
four for the scenarios that share a crawl, one for those that run alone (limits, order, 429 and robots.txt).
By default both Crawlees use a session pool and BLOOD doesn't. BLOOD's sessions have tests of their own.
The request handler saves the title and calls `enqueue_links` for the same hostname.

Read `a -> b 200 "T"` as: the request for `a` ended at `b` with status 200, and a row with the title T was saved.
`GET` lists what the server was asked for. `x2` means twice. Without `x`, in the crawls that run alone, it is in order.

This file is generated from [parity.json](../reliability/parity.json). `scripts/test.sh reliability parity` runs the
[scenarios](../reliability/scenarios.py) again and fails if any of the three behaves differently from what is written here.
It covers HTTP crawls only, not `BrowserCrawler`. Features that BLOOD lacks altogether are in [gaps.md](gaps.md).

## Different on purpose

BLOOD differs from at least one Crawlee, and there is a reason for it. 17 scenarios.

| Scenario | BLOOD | Python | JavaScript | Why |
|---|---|---|---|---|
| redirect to itself | `a failed`<br>GET `a x11` | `a failed`<br>GET `a x42` | `a failed`<br>GET `a x22` | All three give up. BLOOD and JavaScript stop after 10 redirects, Python after 20. BLOOD doesn't retry, because the next try would end the same way. |
| 11 redirects | `0 failed`<br>GET `0, 1, 10, 2, 3, 4, 5, 6, 7, 8, 9` | `0 -> 11 200 "Goal"`<br>GET `0, 1, 10, 11, 2, 3, 4, 5, 6, 7, 8, 9` | `0 failed`<br>GET `0 x2, 1 x2, 10 x2, 2 x2, 3 x2, 4 x2, 5 x2, 6 x2, 7 x2, 8 x2, 9 x2` | BLOOD and JavaScript stop after 10 redirects, Python after 20. In BLOOD `max_redirects` changes that. BLOOD doesn't retry it. |
| 20 redirects | `0 failed`<br>GET `0, 1, 10, 2, 3, 4, 5, 6, 7, 8, 9` | `0 -> 20 200 "Goal"`<br>GET `0, 1, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 2, 20, 3, 4, 5, 6, 7, 8, 9` | `0 failed`<br>GET `0 x2, 1 x2, 10 x2, 2 x2, 3 x2, 4 x2, 5 x2, 6 x2, 7 x2, 8 x2, 9 x2` | BLOOD and JavaScript stop after 10 redirects, Python after 20. In BLOOD `max_redirects` changes that. BLOOD doesn't retry it. |
| 21 redirects | `0 failed`<br>GET `0, 1, 10, 2, 3, 4, 5, 6, 7, 8, 9` | `0 failed`<br>GET `0 x2, 1 x2, 10 x2, 11 x2, 12 x2, 13 x2, 14 x2, 15 x2, 16 x2, 17 x2, 18 x2, 19 x2, 2 x2, 20 x2, 3 x2, 4 x2, 5 x2, 6 x2, 7 x2, 8 x2, 9 x2` | `0 failed`<br>GET `0 x2, 1 x2, 10 x2, 2 x2, 3 x2, 4 x2, 5 x2, 6 x2, 7 x2, 8 x2, 9 x2` | All three give up. BLOOD and JavaScript stop after 10 redirects, Python after 20. BLOOD doesn't retry, because the next try would end the same way. |
| close always | `a failed`<br>GET `a x4` | `a failed`<br>GET `a x2` | `a failed`<br>GET `a x2` | The HTTP package repeats a GET once by itself if the connection closes without an answer. So each try can cost two requests. |
| content type text/plain | `a 200 null end=None`<br>GET `a` | `a 200 "T"`<br>`b 200 "B"`<br>GET `a, b` | `a failed`<br>GET `a` | JavaScript refuses the type without a retry, Python parses it as HTML. BLOOD gives the handler the body without a parsed document. |
| content type image/png | `a 200 null end=None`<br>GET `a` | `a 200 "T"`<br>`b 200 "B"`<br>GET `a, b` | `a failed`<br>GET `a` | JavaScript refuses the type without a retry, Python parses it as HTML. BLOOD gives the handler the body without a parsed document. |
| content type application/octet-stream | `a 200 null end=None`<br>GET `a` | `a 200 "T"`<br>`b 200 "B"`<br>GET `a, b` | `a failed`<br>GET `a` | JavaScript refuses the type without a retry, Python parses it as HTML. BLOOD gives the handler the body without a parsed document. |
| gzip body in two members | `a 200 "T"`<br>GET `a` | `a 200 "T</" end=None`<br>GET `a` | `a 200 "T"`<br>GET `a` | A gzip file can have several parts, and RFC 1952 makes them one text. Python stops after the first and saves half a page. |
| deflate and gzip body | `a 200 "T"`<br>GET `a` | `a 200 null end=None`<br>GET `a` | `a 200 null end=None`<br>GET `a` | BLOOD undoes several codings in reverse order, as RFC 9110 says. Both Crawlees save unreadable text. |
| unknown content coding | `a failed`<br>GET `a` | `a 200 "T"`<br>GET `a` | `a 200 "T"`<br>GET `a` | BLOOD refuses a coding that it can't undo and doesn't retry. Both Crawlees hand over the body as it came. Here it isn't compressed at all, so their text is right. With a body that is, it's unreadable. |
| handler blocks past its time limit | `b 200 "B"`<br>`busy-first/a 200 "T"`<br>GET `busy-first/a busy-first/a b` | `b 200 "B"`<br>`busy-first/a 200 "T"`<br>GET `busy-first/a b` | `b 200 "B"`<br>`busy-first/a 200 "T"`<br>GET `busy-first/a b` | The handler may take 1 second and blocks for 2.5 without an `await`. Both Crawlees notice the limit only when the handler gives control back, and by then it has succeeded. BLOOD checks the time when the handler returns, so the attempt fails and is retried. |
| 429 once | `a 200 "T"`<br>`b 200 "B"`<br>GET `a a b` | `a 200 "T"`<br>`b 200 "B"`<br>GET `a b a` | `a 200 "T"`<br>`b 200 "B"`<br>GET `a b a` | A 429 pauses the host in BLOOD, so `a` is asked again before `b` goes out. Both Crawlees go on with `b` and try `a` again with another session. |
| 429 with Retry-After: 1 | `a 200 "T"`<br>`b 200 "B"`<br>GET `a a b` | `a 200 "T"`<br>`b 200 "B"`<br>GET `a b a` | `a 200 "T"`<br>`b 200 "B"`<br>GET `a b a` | A 429 pauses the host in BLOOD, so `a` is asked again before `b` goes out. Both Crawlees go on with `b` and try `a` again with another session. |
| 429 with Retry-After: 3600 | no row, no failure<br>GET `a` | `a failed`<br>`b 200 "B"`<br>GET `a b a a a a a a a a a` | `a failed`<br>`b 200 "B"`<br>GET `a b a` | BLOOD waits for as long as the site asks. An hour is over its limit, so both requests stay in the queue and count as postponed. Both Crawlees ignore the header and give up on `a`. |
| robots.txt | `a 200 "A"`<br>`no/but-this 200 "C"`<br>GET `/robots.txt a no/but-this hop` | `a 200 "A"`<br>`hop -> no/b 200 "B"`<br>`no/but-this 200 "C"`<br>GET `/robots.txt a no/but-this hop no/b` | `a 200 "A"`<br>`hop -> no/b 200 "B"`<br>`no/but-this 200 "C"`<br>GET `/robots.txt a no/but-this hop no/b` | BLOOD also checks the target of a redirect. Both Crawlees fetch the forbidden page. |
| robots.txt with gzip | `a 200 "A"`<br>`no/but-this 200 "C"`<br>GET `/robots.txt a no/but-this hop` | `a 200 "A"`<br>`hop -> no/b 200 "B"`<br>`no/but-this 200 "C"`<br>GET `/robots.txt a no/but-this hop no/b` | `a 200 "A"`<br>`hop -> no/b 200 "B"`<br>`no/but-this 200 "C"`<br>GET `/robots.txt a no/but-this hop no/b` | BLOOD also checks the target of a redirect. Both Crawlees fetch the forbidden page. |

## The two Crawlees disagree

BLOOD does the same as one of them. 32 scenarios.

| Scenario | BLOOD | Python | JavaScript | Why |
|---|---|---|---|---|
| status 400 | `a 400 "T"`<br>GET `a` | `a failed`<br>GET `a` | `a 400 "T"`<br>GET `a` | Python fails every 4xx at once. BLOOD and JavaScript give the page to the handler. |
| status 401 | `a failed`<br>GET `a x2` | `a failed`<br>GET `a x10` | `a failed`<br>GET `a x2` | Python changes the session up to 10 times and doesn't count that as a retry. BLOOD and JavaScript use the normal retries. |
| status 403 | `a failed`<br>GET `a x2` | `a failed`<br>GET `a x10` | `a failed`<br>GET `a x2` | Python changes the session up to 10 times and doesn't count that as a retry. BLOOD and JavaScript use the normal retries. |
| status 404 | `a 404 "T"`<br>GET `a` | `a failed`<br>GET `a` | `a 404 "T"`<br>GET `a` | Python fails every 4xx at once. BLOOD and JavaScript give the page to the handler. |
| status 410 | `a 410 "T"`<br>GET `a` | `a failed`<br>GET `a` | `a 410 "T"`<br>GET `a` | Python fails every 4xx at once. BLOOD and JavaScript give the page to the handler. |
| status 418 | `a 418 "T"`<br>GET `a` | `a failed`<br>GET `a` | `a 418 "T"`<br>GET `a` | Python fails every 4xx at once. BLOOD and JavaScript give the page to the handler. |
| status 404 with a link | `a 404 "T"`<br>`b 200 "B"`<br>GET `a, b` | `a failed`<br>GET `a` | `a 404 "T"`<br>`b 200 "B"`<br>GET `a, b` | Python fails every 4xx at once. BLOOD and JavaScript give the page to the handler. |
| content type application/json | `a 200 null end=None`<br>GET `a` | `a 200 "T"`<br>`b 200 "B"`<br>GET `a, b` | `a 200 null end=None`<br>GET `a` | Python parses every body as HTML. BLOOD and JavaScript don't parse JSON. |
| content type None | `a 200 "T"`<br>`b 200 "B"`<br>GET `a, b` | `a 200 "T"`<br>`b 200 "B"`<br>GET `a, b` | `a failed`<br>GET `a` | JavaScript refuses a page without a content type. BLOOD and Python read it as HTML. |
| charset in a meta tag | `a 200 "Café"`<br>GET `a` | `a 200 "Café"`<br>GET `a` | `a 200 "Caf�"`<br>GET `a` | JavaScript doesn't read the encoding from the meta tag. BLOOD and Python do. |
| charset: iso-2022-jp in the header | `a 200 "日本語"`<br>GET `a` | `a 200 "日本語"`<br>GET `a` | `a failed`<br>GET `a x2` | JavaScript fails the page and tries it again in vain. BLOOD and Python read it. |
| charset: utf-16le in the header | `a 200 "Café"`<br>GET `a` | `a 200 "Café"`<br>GET `a` | `a 200 null end=None`<br>GET `a` | JavaScript finds neither the title nor the end of the page. BLOOD and Python read it. |
| charset: shift_jis in a meta tag | `a 200 "日本語"`<br>GET `a` | `a 200 "日本語"`<br>GET `a` | `a 200 "���{��"`<br>GET `a` | JavaScript doesn't read the encoding from the meta tag and saves unreadable text. BLOOD and Python do. |
| charset: gbk in an http-equiv tag | `a 200 "中文"`<br>GET `a` | `a 200 "中文"`<br>GET `a` | `a 200 "����"`<br>GET `a` | JavaScript doesn't read the encoding from the meta tag and saves unreadable text. BLOOD and Python do. |
| charset: UTF-8 mark and another header | `a 200 "Café"`<br>GET `a` | `a 200 "Café"`<br>GET `a` | `a 200 "CafÃ©"`<br>GET `a` | The page starts with the byte order mark of UTF-8, and the header says `iso-8859-1`. BLOOD and Python follow the mark, as browsers do. JavaScript follows the header. |
| charset: UTF-16 mark without a header | `a 200 "Café"`<br>GET `a` | `a 200 "Café"`<br>GET `a` | `a 200 null end=None`<br>GET `a` | Only the byte order mark says that this is UTF-16. BLOOD and Python follow it. JavaScript finds neither the title nor the end of the page. |
| charset: unknown label | `a 200 "Café"`<br>GET `a` | `a 200 "Café"`<br>GET `a` | `a failed`<br>GET `a x2` | JavaScript fails a page whose header names an encoding that doesn't exist, and tries it again. BLOOD and Python read it as UTF-8, which it is here. |
| charset: euro sign as iso-8859-1 | `a 200 "5 €"`<br>GET `a` | `a 200 "5 €"`<br>GET `a` | `a 200 "5 "`<br>GET `a` | Browsers read `iso-8859-1` as `windows-1252`, which has the euro sign at this byte. So do BLOOD and Python. JavaScript saves a control character. |
| x-gzip body | `a 200 "T"`<br>GET `a` | `a 200 null end=None`<br>GET `a` | `a 200 "T"`<br>GET `a` | RFC 9110 makes `x-gzip` the same as `gzip`. Python doesn't know it and saves unreadable text. |
| deflate body without a zlib header | `a 200 "T"`<br>GET `a` | `a failed`<br>GET `a x2` | `a 200 "T"`<br>GET `a` | Some servers send `deflate` without the zlib header that the standard asks for. BLOOD and JavaScript read both forms. |
| gzip body cut off | `a failed`<br>GET `a x2` | `a failed`<br>GET `a x2` | `a 200 "T" end=None`<br>GET `a` | BLOOD and Python fail and retry a page whose end is missing. JavaScript saves the part that arrived. |
| gzip body without its checksum | `a failed`<br>GET `a x2` | `a failed`<br>GET `a x2` | `a 200 "T"`<br>GET `a` | Only the last 8 bytes are missing here, so the text is whole. BLOOD and Python can't know that and retry. |
| gzip body with bytes after it | `a failed`<br>GET `a x2` | `a 200 "T"`<br>GET `a` | `a failed`<br>GET `a x2` | BLOOD and JavaScript treat bytes after the compressed page as damage. Python ignores them. |
| link: same page, two fragments | `a 200 "A"`<br>`b#1 200 "B"`<br>GET `a, b` | `a 200 "A"`<br>`b#1 -> b 200 "B"`<br>GET `a, b` | `a 200 "A"`<br>`b#1 200 "B"`<br>GET `a, b` | Python removes the fragment from the loaded URL. The pages fetched are the same. |
| link: upper and lower case | `B 200 "B"`<br>`a 200 "A"`<br>`b 200 "B"`<br>GET `B, a, b` | `a 200 "A"`<br>`b 200 "B"`<br>GET `a, b` | `B 200 "B"`<br>`a 200 "A"`<br>`b 200 "B"`<br>GET `B, a, b` | Python ignores upper and lower case in the whole URL and loses the second page. BLOOD and JavaScript fetch both. |
| link: escaped letter | `%62 200 "B"`<br>`a 200 "A"`<br>`b 200 "B"`<br>GET `%62, a, b` | `a 200 "A"`<br>`b 200 "B"`<br>GET `a, b` | `%62 200 "B"`<br>`a 200 "A"`<br>`b 200 "B"`<br>GET `%62, a, b` | Python treats `%62` and `b` as one URL. BLOOD and JavaScript fetch both. |
| link: backslash | `a 200 "A"`<br>`b 200 "B"`<br>GET `a, b` | `a 200 "A"`<br>`x%5C..%5Cb failed`<br>GET `a, x%5C..%5Cb` | `a 200 "A"`<br>`b 200 "B"`<br>GET `a, b` | Python escapes the backslash. BLOOD and JavaScript read it as a slash, as browsers do. |
| link: in a template | `a 200 "A"`<br>GET `a` | `a 200 "A"`<br>GET `a` | `a 200 "A"`<br>`b 200 "B"`<br>GET `a, b` | JavaScript follows links inside a `template`. BLOOD and Python don't, and a browser doesn't show them. |
| seeds with two fragments | `a#1 200 "T"`<br>GET `a` | `a#1 -> a 200 "T"`<br>GET `a` | `a#1 200 "T"`<br>GET `a` | Python removes the fragment from the loaded URL. The pages fetched are the same. |
| handler fails after saving | `b 200 "B"`<br>`fail-last/a 200 "T"`<br>GET `b, fail-last/a x2` | `b 200 "B"`<br>`fail-last/a 200 "T"`<br>GET `b, fail-last/a x2` | `b 200 "B"`<br>`fail-last/a 200 "T"`<br>`fail-last/a 200 "T"`<br>GET `b, fail-last/a x2` | JavaScript keeps the rows that a handler saved before it failed, so the retry saves them again. BLOOD and Python drop them. |
| handler waits past its time limit | `b 200 "B"`<br>`slow-always/c failed`<br>`slow-first/a 200 "T"`<br>GET `slow-first/a slow-always/c slow-first/a slow-always/c b` | `b 200 "B"`<br>`slow-always/c failed`<br>`slow-first/a 200 "T"`<br>GET `slow-first/a slow-always/c slow-first/a slow-always/c b` | `b 200 "B"`<br>`slow-always/c 200 "C"`<br>`slow-always/c 200 "C"`<br>`slow-always/c failed`<br>`slow-first/a 200 "T"`<br>`slow-first/a 200 "T"`<br>GET `slow-first/a slow-always/c slow-first/a b slow-always/c` | The handler may take 1 second and takes 2.5. All three fail the attempt and retry it. JavaScript keeps the rows that a handler saved before its time was up, so each attempt saves them again. BLOOD and Python drop them. |
| robots.txt fails with 500 | no row, no failure<br>GET `/robots.txt` | no row, no failure<br>GET `/robots.txt` | `a 200 "A"`<br>`hop -> no/b 200 "B"`<br>`no/b 200 "B"`<br>`no/but-this 200 "C"`<br>GET `/robots.txt a no/b no/but-this hop no/b` | BLOOD and Python skip a site whose robots.txt fails with a server error, as RFC 9309 asks. JavaScript crawls it. |
