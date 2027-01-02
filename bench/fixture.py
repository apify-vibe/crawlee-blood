"""One static product tree, generated before the clock starts."""
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from random import Random
from threading import Barrier, BrokenBarrierError, Lock, Thread
from time import monotonic_ns, sleep

SEED = 1729
FIRST_CHILDREN = {"/p/1", "/p/2", "/p/3", "/p/4"}
OVERLAP_TIMEOUT_S = 5
# Keep spare workers so a fifth simultaneous GET can still fail validation.
SERVER_WORKERS = 16


def product_page(i, model, price, children):
    """Make extraction depend on entity decoding, nesting, and recovery from bad HTML."""
    title = f"Ridge &amp; Trail&reg; {model} &#x23;{i:05d}"
    # The model span on every third page loses its closing tag in the shop template.
    close = "" if i % 3 == 0 else "</span>"
    heading = (f'<span class="brand">Ridge &amp; Trail&reg;</span> '
               f'<span class="model">{model} &#x23;{i:05d}{close}')
    whole, cents = price.split(".")
    offer = json.dumps({
        "@context": "https://schema.org", "@type": "Product", "sku": f"DP-{i:05d}",
        "name": model, "offers": {"@type": "Offer", "price": price, "priceCurrency": "USD"},
    })
    links = "".join(
        f'<li><a href="/p&#47;{j}" data-sku="DP-{j:05d}"><span>Related {j}</span></a></li>'
        for j in children
    )
    gallery = "".join(
        f'<figure><img src="/images/{i}/{view}.jpg" alt="{title}, {view} view" '
        f'width="640" height="480" loading="lazy"><figcaption>{view}</figcaption></figure>'
        for view in ("front", "back", "side", "interior")
    )
    variants = "".join(
        f'<li><label><input type="radio" name="color" value="{color}">'
        f'{color} ({(i + j) % 12} in stock)</label></li>'
        for j, color in enumerate(("Navy", "Slate", "Pine", "Sand", "Rust"))
    )
    specs = (
        ("Capacity", f"{18 + i % 8} L"), ("Weight", f"{720 + i % 100} g"),
        ("Height", f"{42 + i % 6} cm"), ("Width", "28 cm"), ("Depth", "17 cm"),
        ("Shell", "Recycled nylon"), ("Lining", "Polyester"), ("Closure", "Zip"),
        ("Laptop sleeve", "14 inches"), ("Bottle pockets", "Two"), ("Care", "Hand wash"),
    )
    rows = "".join(f'<tr><th scope="row">{key}</th><td>{value}</td></tr>' for key, value in specs)
    comments = (
        "The side pockets hold my water bottles even when I ride over cobbles.",
        "My laptop fits in the sleeve with room for a notebook and a charger.",
        "The shoulder straps took a few days to soften. Now I use it every day.",
        "I can reach the small front pocket without taking the pack off.",
        "The zipper catches on the lining if I pack too much into the front.",
        "It fits under a train seat with a change of clothes and a pair of shoes.",
        "I would prefer a longer key clip, but the main pocket is easy to open.",
        "My back stays dry on short walks. I use a rain cover in heavier weather.",
        "The top handle makes it easy to pull the bag out of a locker.",
        "I use the inside pocket for my wallet and the outside one for my phone.",
    )
    reviews = "".join(
        f'<article class="review" data-id="{i}-{j}"><header><strong>{3 + (i + j) % 3} out of 5</strong>'
        f' <time datetime="2026-10-{j:02d}">October {j}</time></header><p>{comment}</p>'
        f'<footer>Verified purchase <button type="button">Helpful ({(i + j) % 20})</button></footer></article>'
        for j, comment in enumerate(comments, 1)
    )
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        f'<title>{title} | Daypacks</title><meta name="description" content="Daypack {i} for everyday use.">'
        f'<script type="application/ld+json">{offer}</script>'
        # These look like matches but must produce neither rows nor requests.
        """<script>if (window.innerWidth < 640) {
            window.preview = '<h1>Preview</h1><a href="/preview">Quick view</a>';
        }</script></head><body>"""
        '<!-- <span class="price">0.00</span><a href="/sale">Sale</a> -->'
        '<header><nav>Shop &gt; Bags &gt; Daypacks</nav></header><main id="store">'
        f'<article class="listing"><div class="columns"><section class="gallery">{gallery}</section>'
        f'<section class="product"><header><h1>{heading}</h1><p>SKU DP-{i:05d}</p></header>'
        '<div class="offer"><p>USD&nbsp;<span class="current price">'
        f'<b>{whole}</b>&#46;<small>{cents}</small></span></p></div>'
        '<p>A lightweight daypack with a padded laptop sleeve, adjustable straps and a chest buckle.</p>'
        f'<form><fieldset><legend>Choose a color</legend><ul>{variants}</ul></fieldset>'
        '<button type="submit">Add to cart</button></form></section></div>'
        '<aside><p>Ships in 2&ndash;3 days.</strong><p>Collect in store.</aside>'
        f'<table><caption>Specifications</caption><tbody>{rows}</tbody></table>'
        f'<section><h2>Reviews</h2>{reviews}</section></article>'
        f'<nav aria-label="Related products"><ul>{links}</ul></nav>'
        '</main><footer>Free returns within 30 days of delivery.</footer></body></html>'
    )


class Site:
    def __init__(self, size, concurrency=1, response_delay_ms=0):
        if size < 1 or concurrency not in (1, 4) or (concurrency == 4 and 1 < size < 5):
            raise ValueError("use a positive page count and concurrency 1, or 4 with one or at least five pages")
        rng = Random(SEED)
        self.pages = {}
        self.products = {}
        self.concurrency = concurrency
        self.response_delay_ms = response_delay_ms
        self._lock = Lock()
        for i in range(size):
            path = f"/p/{i}"
            model = ("Alpine", "City", "Café", "Coastal")[i % 4] + " Daypack"
            name = f"Ridge & Trail® {model} #{i:05d}"
            price = f"{rng.randrange(100_000) / 100:.2f}"
            self.products[path] = (name, price)
            children = range(4 * i + 1, min(4 * i + 5, size))
            self.pages[path] = product_page(i, model, price, children).encode("utf-8")
        self.reset()

    def reset(self):
        """Start a new client run against the same immutable pages."""
        with self._lock:
            self.hits = Counter()
            self.first_page_ns = None
            self.peak = self._active = 0
            # A one-page crawl has no child requests to synchronize, even at limit four.
            overlap = self.concurrency == 4 and len(self.pages) > 1
            self._gate = Barrier(4, timeout=OVERLAP_TIMEOUT_S) if overlap else None

    @contextmanager
    def request(self, path):
        with self._lock:
            self.hits[path] += 1
            self._active += 1
            self.peak = max(self.peak, self._active)
            gate = self._gate if path in FIRST_CHILDREN and self.hits[path] == 1 else None
        try:
            if gate:
                # Only the root's children wait. A timeout invalidates the run even
                # if four other requests happen to overlap later.
                try:
                    gate.wait()
                except BrokenBarrierError:
                    pass
            body = self.pages.get(path)
            if body is not None and self.response_delay_ms:
                # Count the wait as active, but let other requests wait in parallel.
                sleep(self.response_delay_ms / 1000)
            yield body
        finally:
            # Stop counting before the client can see the response and send another GET.
            with self._lock:
                self._active -= 1

    def validate(self, origin, output):
        expected = {f"{origin}{path}\t{name}\t{price}" for path, (name, price) in self.products.items()}
        for line in output:
            row = line.rstrip("\n")
            if row not in expected:
                raise ValueError(f"duplicate or incorrect row: {row[:200]!r}")
            expected.remove(row)
        if expected:
            raise ValueError(f"{len(expected)} missing rows, e.g. {next(iter(expected))}")
        with self._lock:
            if self.hits != Counter(self.pages.keys()):
                raise ValueError("expected exactly one GET per page")
            if self._gate is None and self.peak != 1:
                raise ValueError(f"expected one active GET, peak {self.peak}")
            if self._gate and (self._gate.broken or self.peak != self.concurrency):
                raise ValueError(f"expected four overlapping GETs, peak {self.peak}, timeout {self._gate.broken}")


@contextmanager
def serve(site):
    class ShopServer(ThreadingHTTPServer):
        def process_request(self, request, client_address):
            workers.submit(self.process_request_thread, request, client_address)

    class Handler(BaseHTTPRequestHandler):
        # A partial request must not keep the pool alive after a failed crawl.
        timeout = 15

        def do_GET(self):
            with site.request(self.path) as body:
                if body is not None:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Connection", "close")
            if body is None:
                self.send_error(404)
                return
            self.end_headers()
            # Stamp before sending the body. A one-page client can exit before write() returns.
            if self.path == "/p/0":
                site.first_page_ns = monotonic_ns()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    with ThreadPoolExecutor(SERVER_WORKERS) as workers, ShopServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()
