"""What the three crawlers are compared on. Each scenario has its own folder on one site."""
import base64
import gzip
import json
import zlib
from dataclasses import dataclass, field, replace

from faults import BROKEN_MARKUP, CUTS, PROXY, REFUSING_PROXY, Page, page_body

OTHER_HOST = "127.0.0.2"
# `html()` as Node 22.24 compresses it. Python's standard library has no brotli or zstd on 3.13.
BROTLI = base64.b64decode("CxCAPHRpdGxlPlQ8L3RpdGxlPjxwIGlkPWVuZD5FTkQ8L3A+Aw==")
ZSTD = base64.b64decode("KLUv/SAhCQEAPHRpdGxlPlQ8L3RpdGxlPjxwIGlkPWVuZD5FTkQ8L3A+")


@dataclass
class Ask:
    """A start that is more than a GET of a path."""
    path: str
    method: str = "GET"
    headers: dict = field(default_factory=dict)
    payload: str | bytes | None = None
    # What else `Request` takes in Crawlee for JavaScript.
    options: dict = field(default_factory=dict)

    def below(self, folder):
        return replace(self, path=folder + self.path)

    def encode(self, origin):
        body = {}
        if isinstance(self.payload, bytes):
            body = {"payloadBase64": base64.b64encode(self.payload).decode()}
        elif self.payload is not None:
            body = {"payload": self.payload}
        return {"url": origin + self.path, "method": self.method, "headers": self.headers, **body, **self.options}


def html(title="T", links=(), rest=""):
    anchors = "".join(f'<a href="{link}">x</a>' for link in links)
    return f"<title>{title}</title>{anchors}{rest}<p id=end>END</p>".encode()


def moved(to, status=302):
    return Page(b"", status, {"Location": to})


def main_site(port):
    """Scenario name -> (pages by relative path, start paths). Crawled together, one retry."""
    found = {}

    def add(name, pages, starts=("a",)):
        found[name] = ({path: page if isinstance(page, Page) else Page(page) for path, page in pages.items()}, starts)

    for status in (200, 400, 401, 403, 404, 410, 418, 500, 503):
        add(f"status {status}", {"a": Page(html(), status)})
    add("status 204", {"a": Page(b"", 204)})
    add("status 404 with a link", {"a": Page(html(links=["b"]), 404), "b": html("B")})
    add("empty 200", {"a": b""})

    for status in (301, 302, 303, 307, 308):
        add(f"redirect {status}", {"a": moved("b", status), "b": html("B")})
    add("redirect to a known page", {"a": moved("b"), "b": html("B")}, ("a", "b"))
    add("redirect to itself", {"a": moved("a")})
    for hops in (10, 11, 20, 21):
        chain = {f"{i}": moved(f"{i + 1}") for i in range(hops)}
        add(f"{hops} redirects", {**chain, f"{hops}": html("Goal")}, ("0",))
    # Each answer takes 0.8 of the 2 seconds that a page may take.
    add("redirects slower than the timeout together", {
        "a": replace(moved("b"), delivery="late"), "b": replace(moved("c"), delivery="late"), "c": Page(html("C"), delivery="late")})
    add("redirect without a location", {"a": Page(html(), 302)})
    add("redirect to another host", {"a": moved(f"http://{OTHER_HOST}:{port}/s/redirect-to-another-host/b"),
                                     "b": html("B", ["c"]), "c": html("C")})
    # The start page isn't bound to its host, but the link that it follows is.
    add("a link that redirects to another host", {
        "a": html("A", ["hop", "near"]), "hop": moved(f"http://{OTHER_HOST}:{port}/s/a-link-that-redirects-to-another-host/b"),
        "near": moved("c"), "b": html("B"), "c": html("C")})
    add("relative links after a redirect", {"a": moved("deep/b"), "deep/b": html("B", ["c"]), "deep/c": html("C")})

    for fault in ("stall", "stall_body", *CUTS, "garbage", "500", "403"):
        add(f"{fault} once", {"a": Page(html(rest="x" * 900), faults=(fault,))})
    for fault in ("stall", "close", "short_body", "garbage"):
        add(f"{fault} always", {"a": Page(html(rest="x" * 900), always=fault)})
    add("body slower than the timeout", {"a": Page(html(rest="x" * 900), delivery="drip")})
    add("page of 9 MB", {"a": Page(html(rest=f"<p>{'x' * 9_000_000}</p>"))})
    add("chunked body", {"a": Page(html(rest="x" * 900), delivery="chunked")})
    add("body until close", {"a": Page(html(rest="x" * 900), delivery="until_close")})

    for kind in ("application/json", "text/plain", "application/xml", "application/xhtml+xml", "image/png",
                 "application/octet-stream", None):
        add(f"content type {kind}", {"a": Page(html(links=["b"]), headers={"Content-Type": kind}), "b": html("B")})
    add("content type None with an extension", {"a.html": Page(html(), headers={"Content-Type": None})}, ("a.html",))
    add("content type None and status 204", {"a": Page(b"", 204, {"Content-Type": None})})
    latin = "<title>Café</title><p id=end>END</p>".encode("latin-1")
    add("charset in the header", {"a": Page(latin, headers={"Content-Type": "text/html; charset=iso-8859-1"})})
    add("charset in a meta tag", {"a": Page(b"<meta charset=iso-8859-1>" + latin, headers={"Content-Type": "text/html"})})
    add("invalid UTF-8", {"a": Page(latin)})

    def text(title, codec, before=""):
        return f"{before}<title>{title}</title><p id=end>END</p>".encode(codec)

    def charset(name, body, label=None):
        kind = "text/html" if label is None else f"text/html; charset={label}"
        add(f"charset: {name}", {"a": Page(body, headers={"Content-Type": kind})})

    for label, title in (("shift_jis", "日本語"), ("euc-jp", "日本語"), ("iso-2022-jp", "日本語"), ("euc-kr", "한국어"),
                         ("gbk", "中文"), ("gb18030", "中文 😀"), ("big5", "中文"), ("windows-1251", "Привет"),
                         ("koi8-r", "Привет"), ("iso-8859-2", "Žluť"), ("utf-16le", "Café")):
        charset(f"{label} in the header", text(title, label), label)
    charset("shift_jis in a meta tag", text("日本語", "shift_jis", "<meta charset=shift_jis>"))
    charset("gbk in an http-equiv tag",
            text("中文", "gbk", '<meta http-equiv="Content-Type" content="text/html; charset=gbk">'))
    charset("header and meta tag disagree", text("Привет", "windows-1251", "<meta charset=koi8-r>"), "windows-1251")
    charset("UTF-8 mark and another header", b"\xef\xbb\xbf" + text("Café", "utf-8"), "iso-8859-1")
    charset("UTF-16 mark without a header", b"\xff\xfe" + text("Café", "utf-16le"))
    charset("quotes around the label", text("Привет", "windows-1251"), '"windows-1251"')
    charset("old name for shift_jis", text("日本語", "shift_jis"), "x-sjis")
    charset("unknown label", text("Café", "utf-8"), "no-such-charset")
    # Browsers read this label as windows-1252, which has a euro sign where ISO 8859-1 has a control character.
    charset("euro sign as iso-8859-1", text("5 €", "cp1252"), "iso-8859-1")

    def coded(name, coding, body):
        add(name, {"a": Page(body, headers={"Content-Encoding": coding})})

    packed = gzip.compress(html(rest="".join(f"<p>{i * i}</p>" for i in range(300))))
    raw = zlib.compressobj(wbits=-15)
    coded("gzip body", "gzip", gzip.compress(html()))
    coded("gzip body in two members", "gzip", gzip.compress(html()[:10]) + gzip.compress(html()[10:]))
    coded("x-gzip body", "X-GZIP", gzip.compress(html()))
    coded("deflate body", "deflate", zlib.compress(html()))
    coded("deflate body without a zlib header", "deflate", raw.compress(html()) + raw.flush())
    coded("deflate and gzip body", "deflate, gzip", gzip.compress(zlib.compress(html())))
    coded("br body", "br", BROTLI)
    coded("br body cut off", "br", BROTLI[:25])
    coded("zstd body", "zstd", ZSTD)
    # The connection ends properly, so only the compressed bytes show that something is missing.
    coded("gzip body cut off", "gzip", packed[:len(packed) * 3 // 4])
    coded("gzip body without its checksum", "gzip", packed[:-8])
    coded("gzip body with a wrong checksum", "gzip", packed[:-8] + bytes(4) + packed[-4:])
    coded("gzip body with bytes after it", "gzip", packed + b"<!-- served by x -->")
    coded("gzip header on a plain body", "gzip", html())
    coded("unknown content coding", "compress", html())
    add("gzip header without a body", {"a": Page(b"", headers={"Content-Encoding": "gzip"})})

    def links(name, *hrefs, targets=("b",), before="", rest=""):
        pages = {"a": Page(before.encode() + html("A", hrefs, rest))}
        add(f"link: {name}", {**pages, **{target: html("B") for target in targets}})

    links("same page, two fragments", "b#1", "b#2")
    links("only a fragment", "#part")
    links("empty", "")
    links("query in another order", "b?x=1&amp;y=2", "b?y=2&amp;x=1", targets=("b?x=1&y=2", "b?y=2&x=1"))
    links("utm parameters", "b", "b?utm_source=x", targets=("b", "b?utm_source=x"))
    links("empty query", "b", "b?", targets=("b", "b?"))
    links("trailing slash", "b", "b/", targets=("b", "b/"))
    links("upper and lower case", "b", "B", targets=("b", "B"))
    links("dot segments", "x/../b", "./b")
    links("spaces around", "  b  ", "\n b")
    links("space inside", "b c", targets=("b%20c",))
    links("not ASCII", "é", targets=("%C3%A9",))
    links("escaped letter", "%62", "b", targets=("b", "%62"))
    links("backslash", "x\\..\\b")
    links("other schemes", "mailto:a@b.c", "javascript:void(0)", "tel:1", "data:,x", "ftp://127.0.0.1/b")
    links("upper-case scheme", f"HTTP://127.0.0.1:{port}/s/link--upper-case-scheme/b")
    links("without a scheme", f"//127.0.0.1:{port}/s/link--without-a-scheme/b")
    links("another host", f"http://{OTHER_HOST}:{port}/s/link--another-host/b")
    links("invalid URL", "http://[bad", "b")
    links("base element", "b", before='<base href="deep/">', targets=("deep/b", "b"))
    links("nofollow", rest='<a rel=nofollow href="b">x</a>')
    links("area", rest='<map><area href="b"></map>')
    links("link element", rest='<link rel=next href="b">')
    links("frame", rest='<iframe src="b"></iframe>')
    links("SVG", rest='<svg><a href="b"><text>x</text></a></svg>')
    links("in a comment", rest='<!-- <a href="b">x</a> -->')
    links("in a script", rest="<script>'<a href=\"b\">x</a>'</script>")
    links("in noscript", rest='<noscript><a href="b">x</a></noscript>')
    links("in a template", rest='<template><a href="b">x</a></template>')
    add("seeds with two fragments", {"a": html()}, ("a#1", "a#2"))
    add("the same seed twice", {"a": html()}, ("a", "a"))

    for i in range(len(BROKEN_MARKUP)):
        add(f"broken markup {i + 1}", {"a": page_body(1, ["b"], i), "b": html("B")})
    add("title with spaces", {"a": html("  A \n  B ")})
    add("title with references", {"a": html("A &amp; B &copy &eacute;")})
    add("two titles", {"a": html("First", rest="<title>Second</title>")})
    add("title in an SVG only", {"a": b"<svg><title>Icon</title></svg><p id=end>END</p>"})

    def send(name, *asks, **pages):
        """Requests to `a`, which answers as `pages` says."""
        add(name, {"a": html(), **pages}, asks)

    json_type = {"Content-Type": "application/json"}
    question = '{"q":"café"}'
    post = Ask("a", "POST", json_type, question)
    send("POST", post)
    send("POST without a content type", Ask("a", "POST", payload=question))
    send("PUT", Ask("a", "PUT", json_type, question))
    for method in ("POST", "PUT"):
        send(f"{method} with bytes", Ask("a", method, {"Content-Type": "application/octet-stream"}, b"\x00\xffA\x80"))
    send("POST answered with 500 once", post, a=Page(html(), faults=("500",)))
    for status in (303, 307):
        send(f"POST through a redirect {status}", post, a=moved("b", status), b=html("B"))
    marked = Ask("a", headers={"X-Test": "1"})
    send("custom header and a redirect", marked, a=moved("b"), b=html("B"))
    send("custom header and a redirect to another host", marked, b=html("B"),
         a=moved(f"http://{OTHER_HOST}:{port}/s/custom-header-and-a-redirect-to-another-host/b"))

    broken = Page(html(), 500)
    for options in ({"maxRetries": 3}, {"maxRetries": 0}, {"noRetry": True}, {"noRetry": True, "maxRetries": 3}):
        said = " and ".join(f"{name}: {json.dumps(value)}" for name, value in options.items())
        send(f"request with {said}", Ask("a", options=options), a=broken)
    forms = [Ask("a", "POST", json_type, payload) for payload in (question, "{}")]
    send("two payloads for one URL", *forms)
    send("two payloads and useExtendedUniqueKey", *(replace(form, options={"useExtendedUniqueKey": True}) for form in forms))
    send("the same request twice and alwaysEnqueue", *[Ask("a", options={"alwaysEnqueue": True})] * 2)
    add("handler adds its own URL with alwaysEnqueue", {"again/a": html()}, ("again/a",))
    send("skipNavigation", Ask("a", options={"skipNavigation": True}))

    add("handler fails first", {"fail-first/a": html()}, ("fail-first/a",))
    add("handler fails after saving", {"fail-last/a": html(links=["../b"]), "b": html("B")}, ("fail-last/a",))
    return found


def separate_runs(port):
    """Scenarios that affect the whole crawl: name -> (pages, start paths, job)."""
    wide = {"a": html("A", [f"c{i}" for i in range(6)]), **{f"c{i}": html(f"C{i}") for i in range(6)}}
    deep = {f"{i}": html(f"D{i}", [f"{i + 1}"]) for i in range(5)}
    robots = b"User-agent: *\nDisallow: /s/no/\nAllow: /s/no/but-this\n"
    checked = {"/s/a": html("A", ["/s/no/b", "/s/no/but-this", "/s/hop"]), "/s/no/b": html("B"),
               "/s/no/but-this": html("C"), "/s/hop": moved("/s/no/b")}
    plain = {"Content-Type": "text/plain"}
    one = {"concurrency": 1}
    # Every page gets the same session.
    shared = {**one, "sessions": 1}

    def cookie(page, pair):
        return replace(page, headers={**page.headers, "Set-Cookie": f"{pair}; Path=/"})

    first = cookie(Page(html("A")), "c=1")
    # The handler saves the page and its links, and then takes 2.5 times as long as it may.
    limited = {**one, "handlerTimeoutMs": 1000}

    czech = "<title>Žluť</title><p id=end>END</p>".encode("windows-1250")

    def at_root(pages):
        return {path: page if isinstance(page, Page) else Page(page) for path, page in pages.items()}

    return {
        "at most 3 requests": (at_root({f"/s/{k}": v for k, v in wide.items()}), ["/s/a"], {**one, "maxRequests": 3}),
        "depth 2": (at_root({f"/s/{k}": v for k, v in deep.items()}), ["/s/0"], {**one, "maxDepth": 2}),
        "order with one retry": (
            at_root({**{f"/s/{k}": v for k, v in wide.items()}, "/s/c1": Page(html("C1"), faults=("500",))}),
            ["/s/a"], one),
        "handler waits past its time limit": (
            at_root({"/s/slow-first/a": html(links=["../b"]), "/s/slow-always/c": html("C"), "/s/b": html("B")}),
            ["/s/slow-first/a", "/s/slow-always/c"], limited),
        "handler blocks past its time limit": (
            at_root({"/s/busy-first/a": html(links=["../b"]), "/s/b": html("B")}), ["/s/busy-first/a"], limited),
        "429 once": (at_root({"/s/a": Page(html(), faults=("429",)), "/s/b": html("B")}), ["/s/a", "/s/b"], one),
        "429 with Retry-After: 1": (
            at_root({"/s/a": Page(html(), faults=("429:1",)), "/s/b": html("B")}), ["/s/a", "/s/b"], one),
        "429 with Retry-After: 3600": (
            at_root({"/s/a": Page(html(), always="429:3600"), "/s/b": html("B")}), ["/s/a", "/s/b"], one),
        "robots.txt": (at_root({"/robots.txt": Page(robots, headers=plain), **checked}),
                       ["/s/a", "/s/no/b"], {**one, "respectRobots": True}),
        "robots.txt with gzip": (
            at_root({"/robots.txt": Page(gzip.compress(robots), headers={**plain, "Content-Encoding": "gzip"}), **checked}),
            ["/s/a", "/s/no/b"], {**one, "respectRobots": True}),
        "skipNavigation and robots.txt": (
            at_root({"/robots.txt": Page(robots, headers=plain), **checked}),
            [Ask("/s/no/b", options={"skipNavigation": True}), Ask("/s/no/but-this", options={"skipNavigation": True})],
            {**one, "respectRobots": True}),
        "robots.txt is missing": (at_root(checked), ["/s/a"], {**one, "respectRobots": True}),
        "robots.txt fails with 500": (at_root({"/robots.txt": Page(b"", 500), **checked}),
                                      ["/s/a"], {**one, "respectRobots": True}),
        "cookie for the next page": (at_root({"/s/a": first, "/s/b": html("B")}), ["/s/a", "/s/b"], shared),
        "cookie from a redirect": (
            at_root({"/s/a": cookie(moved("b"), "c=1"), "/s/b": html("B")}), ["/s/a"], shared),
        "cookies and a redirect to another host": (
            at_root({"/s/a": first, "/s/hop": cookie(moved(f"http://{OTHER_HOST}:{port}/s/elsewhere"), "d=2"),
                     "/s/elsewhere": html("E")}), ["/s/a", "/s/hop"], shared),
        # Before it saves anything, the handler sends a request for its own URL with "-extra" at the end. A POST
        # has the bytes 00 ff 41 80 as its body, which aren't UTF-8.
        "extra GET and cookies": (
            at_root({"/s/a": first, "/s/a-extra": cookie(Page(html()), "d=2"), "/s/b": html("B"), "/s/b-extra": html()}),
            ["/s/a", "/s/b"], {**shared, "extra": "GET"}),
        "extra GET answered with 500 once": (
            at_root({"/s/a": html("A"), "/s/a-extra": Page(html(), faults=("500",))}), ["/s/a"], {**shared, "extra": "GET"}),
        "extra POST before the handler fails": (
            at_root({"/s/fail-last/a": html("A"), "/s/fail-last/a-extra": html()}),
            ["/s/fail-last/a"], {**shared, "extra": "POST"}),
        "404 as an error and 503 as a page": (
            at_root({"/s/a": Page(html("A"), 503), "/s/b": Page(html("B"), 404)}), ["/s/a", "/s/b"],
            {**one, "errorStatuses": [404], "ignoreStatuses": [503]}),
        "404 means blocked and 403 doesn't": (
            at_root({"/s/a": Page(html("A"), 403), "/s/b": Page(html("B"), 404)}), ["/s/a", "/s/b"],
            {**one, "blockedStatuses": [404]}),
        "page of a protection service": (
            at_root({"/s/a": html("A"), "/s/b": html("B", rest='<iframe src="/_Incapsula_Resource?x=1"></iframe>')}),
            ["/s/a", "/s/b"], {**one, "retryOnBlocked": True}),
        "suggested encoding": (
            at_root({"/s/a": Page(czech, headers={"Content-Type": "text/html"}),
                     "/s/b": Page("<title>Žluť</title><p id=end>END</p>".encode(), headers={"Content-Type": "text/html; charset=utf-8"})}),
            ["/s/a", "/s/b"], {**one, "suggestEncoding": "windows-1250"}),
        "forced encoding": (
            at_root({"/s/a": Page(czech, headers={"Content-Type": "text/html; charset=iso-8859-1"})}), ["/s/a"],
            {**one, "forceEncoding": "windows-1250"}),
        # Two hooks set a header and the one after the navigation saves the status. Their folders name what they do.
        "hooks around the navigation": (at_root({"/s/a": html("A")}), ["/s/a"], {**one, "hooks": True}),
        "hook before the navigation fails": (at_root({"/s/hook-fails/a": html("A")}), ["/s/hook-fails/a"], {**one, "hooks": True}),
        "hook after the navigation fails": (at_root({"/s/after-fails/a": html("A")}), ["/s/after-fails/a"], {**one, "hooks": True}),
        "hook that skips the navigation": (at_root({"/s/hook-skips/a": html("A")}), ["/s/hook-skips/a"], {**one, "hooks": True}),
        "hooks and status 503": (at_root({"/s/a": Page(html("A"), 503)}), ["/s/a"], {**one, "hooks": True}),
        "hooks and status 404": (at_root({"/s/a": Page(html("A"), 404)}), ["/s/a"], {**one, "hooks": True}),
        "page through a proxy": (at_root({"/s/a": html()}), ["/s/a"], {**one, "proxies": [PROXY]}),
        "proxy refuses with 407": (at_root({"/s/a": html()}), ["/s/a"], {**one, "proxies": [REFUSING_PROXY]}),
    }
