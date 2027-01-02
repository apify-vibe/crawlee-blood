"""A loopback site that fails on purpose, and a log of every request it got."""
import random
import socket
import struct
import time
from collections import Counter, defaultdict
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock, Thread

# Every kind costs the client one attempt. Names say what the server does, not what the client sees.
STATUS_FAULTS = {"500": 500, "502": 502, "503": 503, "504": 504, "401": 401, "403": 403}
STALLS = ("stall", "stall_headers", "stall_body")
CUTS = ("close", "reset", "reset_body", "short_body", "short_chunked")
FAULTS = (*STATUS_FAULTS, *STALLS, *CUTS)
# With `serve(site, "0.0.0.0")` the site is also an HTTP proxy for itself on these. The second refuses everyone.
PROXY, REFUSING_PROXY = "127.0.0.3", "127.0.0.4"


@dataclass
class Page:
    body: bytes = b""
    status: int = 200
    headers: dict = field(default_factory=dict)
    # One fault per request, in order. After the last one the page works.
    faults: tuple = ()
    # If set, the page never works.
    always: str | None = None
    # The handler saves the page and its links, then fails on the first attempt.
    handler_fails: bool = False
    # How the good answer is sent: "plain", "chunked", "until_close", "slow", "drip" or "late". Dripping takes
    # as long as `stall_s`, without ever pausing for long. A late answer begins after a fifth of `stall_s`.
    delivery: str = "plain"


@dataclass
class Hit:
    path: str
    fault: str | None
    started: float
    # None while the connection is open.
    ended: float | None = None
    # The whole answer was handed to the kernel. The client may still have given up on it.
    complete: bool = False
    method: str = "GET"
    # By name, in any case.
    headers: Mapping = field(default_factory=dict)
    body: bytes = b""
    # The address of the proxy that the request came to.
    proxy: str | None = None


class FaultSite:
    """Pages by path. Each request takes the next fault of its page."""

    def __init__(self, pages, stall_s):
        self.pages = pages
        self.stall_s = stall_s
        self.hits = []
        self.lock = Lock()
        self._asked = Counter()
        self._open = 0
        # The most requests at the same time.
        self.peak = 0

    def begin(self, path, **request):
        page = self.pages.get(path)
        with self.lock:
            turn = self._asked[path]
            self._asked[path] += 1
            fault = None
            if page:
                fault = page.always or (page.faults[turn] if turn < len(page.faults) else None)
            hit = Hit(path, fault, time.monotonic(), **request)
            self.hits.append(hit)
            self._open += 1
            self.peak = max(self.peak, self._open)
        return page, hit

    def end(self, hit):
        with self.lock:
            hit.ended = time.monotonic()
            self._open -= 1

    def settle(self, grace_s):
        """Wait until every connection has ended. Returns the requests that are still open after that."""
        end = time.monotonic() + grace_s
        while True:
            with self.lock:
                still_open = [hit for hit in self.hits if hit.ended is None]
            if not still_open or time.monotonic() >= end:
                return still_open
            time.sleep(0.01)

    def by_path(self):
        found = defaultdict(list)
        with self.lock:
            for hit in self.hits:
                found[hit.path].append(hit)
        return found


def reset(connection):
    """Close with RST, so that the client sees a reset and not an orderly end."""
    connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    connection.close()


def wait_for_client(connection, seconds):
    """Hold the connection open until the client gives up. A client that never does is cut off."""
    connection.settimeout(seconds)
    try:
        while connection.recv(4096):
            pass
    except OSError:
        pass


@contextmanager
def serve(site, address="127.0.0.1"):
    """Yields the origin. `address` 0.0.0.0 also answers on 127.0.0.2, as another host."""
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):
            self.close_connection = True
            # Read it first: closing with unread bytes resets the connection.
            body = self.sent_body()
            # A proxy gets the whole URL.
            path, proxy = self.path, None
            if path.startswith("http://"):
                path, proxy = "/" + path.split("/", 3)[3], self.connection.getsockname()[0]
            page, hit = site.begin(path, method=self.command, headers=self.headers, body=body, proxy=proxy)
            try:
                if proxy == REFUSING_PROXY:
                    self.answer(Page(b"<title>Proxy login needed</title>", 407, {"Proxy-Authenticate": "Basic"}))
                elif page is None:
                    self.answer(Page(b"<title>Unknown page</title>", 404))
                elif hit.fault:
                    self.fail(page, hit.fault)
                    return
                else:
                    self.answer(page)
                hit.complete = True
            except OSError:
                pass  # The client left first.
            finally:
                site.end(hit)

        do_POST = do_PUT = do_GET

        def sent_body(self):
            if self.headers.get("Transfer-Encoding", "").lower() != "chunked":
                return self.rfile.read(int(self.headers.get("Content-Length") or 0))
            body = b""
            while size := int(self.rfile.readline().split(b";")[0], 16):
                body += self.rfile.read(size)
                self.rfile.readline()
            while self.rfile.readline().strip():
                pass  # Trailers.
            return body

        def head(self, page, **framing):
            headers = {"Content-Type": "text/html; charset=utf-8", **page.headers, **framing}
            lines = [f"HTTP/1.1 {page.status} Fixture", "Connection: close"]
            lines += [f"{name.replace('_', '-')}: {value}" for name, value in headers.items() if value is not None]
            return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")

        def answer(self, page):
            out = self.connection
            if page.delivery == "chunked":
                out.sendall(self.head(page, Transfer_Encoding="chunked"))
                for i in range(0, len(page.body), 700):
                    part = page.body[i:i + 700]
                    out.sendall(b"%x\r\n%s\r\n" % (len(part), part))
                out.sendall(b"0\r\n\r\n")
            elif page.delivery == "until_close":
                out.sendall(self.head(page) + page.body)
            elif page.delivery in ("slow", "drip"):
                out.sendall(self.head(page, Content_Length=len(page.body)))
                parts, pause = (5, 0.02) if page.delivery == "slow" else (20, site.stall_s / 20)
                step = len(page.body) // parts + 1
                for i in range(0, len(page.body), step):
                    time.sleep(pause)
                    out.sendall(page.body[i:i + step])
            else:
                if page.delivery == "late":
                    time.sleep(site.stall_s / 5)
                out.sendall(self.head(page, Content_Length=len(page.body)) + page.body)

        def fail(self, page, fault):
            out = self.connection
            half = page.body[:len(page.body) // 2]
            whole = self.head(page, Content_Length=len(page.body))
            kind, _, retry_after = fault.partition(":")
            if kind == "429":
                extra = {"Retry-After": retry_after} if retry_after else {}
                self.answer(Page(b"<title>Fault</title>", 429, extra))
            elif fault in STATUS_FAULTS:
                self.answer(Page(b"<title>Fault</title>", STATUS_FAULTS[fault]))
            elif fault == "stall":
                wait_for_client(out, site.stall_s)
            elif fault == "stall_headers":
                out.sendall(whole[:len(whole) // 2])
                wait_for_client(out, site.stall_s)
            elif fault == "stall_body":
                out.sendall(whole + half)
                wait_for_client(out, site.stall_s)
            elif fault == "close":
                out.shutdown(socket.SHUT_RDWR)
            elif fault == "reset":
                reset(out)
            elif fault == "reset_body":
                out.sendall(whole + half)
                time.sleep(0.01)  # Let the client read the half first.
                reset(out)
            elif fault == "short_body":
                out.sendall(whole + half)
            elif fault == "short_chunked":
                out.sendall(self.head(page, Transfer_Encoding="chunked") + b"%x\r\n%s\r\n" % (len(half), half))
            elif fault == "garbage":
                out.sendall(b"\x00\x01this is not HTTP\r\n\r\n")
            else:
                raise ValueError(f"unknown fault {fault!r}")

        def log_message(self, *args):
            pass

    class Server(ThreadingHTTPServer):
        daemon_threads = True
        request_queue_size = 256

        def handle_error(self, request, client_address):
            pass  # A socket that we reset ourselves.

    with Server((address, 0), Handler) as server:
        thread = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


# Markup that browsers repair. Each keeps the title, the links and the end marker readable.
BROKEN_MARKUP = (
    "<html><head><title>{title}</title><body><div><p>{links}<p id=end>{end}",
    "<title>{title}</title><table><tr><td>{links}<b><i>x</b></i></table></div></span><p id='end'>{end}</p>",
    "<!doctype html><title>{title}</title><!-- <a href='/trap'>no</a> -->{links}<p id=end>{end}</p><a href='/trap",
    "\x00<title>{title}</title>{links}\x00<p id=end>{end}</p></body></html><div",
    "<title>{title}</title><script>'<a href=\"/trap\">'</script>{links}<p id=\"end\" class=a class=b>{end}</p>",
    "<title>{title}</title><select><option>1</select></br>{links}<p id=end>{end}</p><textarea><a href='/trap'>",
)


HANDLER_FAILS = b"<meta name=handler content=fail-last>"


def page_body(i, links, broken=None):
    anchors = " ".join(f'<a href="{link}">link</a>' for link in links)
    # Cut-off answers lose the end marker, so a client that accepts one is noticed.
    filler = "<p>" + "Filler text. " * 90 + "</p>"
    shape = ("<!doctype html><html><head><title>{title}</title></head><body>{links}<p id=end>{end}</p></body></html>"
             if broken is None else BROKEN_MARKUP[broken])
    text = shape.format(title=f"Page {i}", links=filler + anchors, end=f"END {i}")
    body = text.encode("utf-8")
    return body if broken != 3 else body.replace(b"Filler", b"\xff\xfe", 1)


def random_site(seed, size, max_faults):
    """A tree, so that each page can be found through its parent only, plus links that add nothing new.

    Returns the pages and what a correct crawl has to report: the numbers of the pages that work, and
    the paths of those that never do. A page behind a dead one can't be found.
    """
    rng = random.Random(seed)
    parent = {i: rng.randrange(max(0, i - 40), i) for i in range(1, size)}
    children = defaultdict(list)
    for child, of in parent.items():
        children[of].append(child)
    pages, dead = {}, set()
    for i in range(size):
        links = [f"/p/{child}" for child in children[i]]
        # This page, its children under another fragment, and its parent. None of them is new.
        links += [f"/p/{i}#top"]
        links += [f"/p/{child}#again" for child in children[i][:2]]
        links += [f"/p/{parent[i]}"] if i else []
        rng.shuffle(links)
        broken = rng.randrange(len(BROKEN_MARKUP)) if rng.random() < 0.3 else None
        page = Page(page_body(i, links, broken),
                    delivery=rng.choice(("plain", "plain", "chunked", "until_close", "slow")))
        roll = rng.random()
        if i and roll < 0.04:
            page.always = rng.choice([kind for kind in FAULTS if kind not in STALLS])
            dead.add(i)
        elif roll < 0.40:
            page.faults = tuple(rng.choice(FAULTS) for _ in range(rng.randint(1, max_faults)))
        elif roll < 0.50:
            page.handler_fails = True
            page.body = page.body.replace(b"<title>", HANDLER_FAILS + b"<title>", 1)
        pages[f"/p/{i}"] = page
    alive, failed, todo = set(), set(), [0]
    while todo:
        i = todo.pop()
        if i in dead:
            failed.add(i)
            continue
        alive.add(i)
        todo += children[i]
    return pages, alive, failed
