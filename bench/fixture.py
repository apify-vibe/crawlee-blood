"""One static product tree, generated before the clock starts."""
from collections import Counter
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from random import Random
from threading import Thread

SEED = 1729


class Site:
    def __init__(self, size):
        rng = Random(SEED)
        self.pages = {}
        self.products = {}
        self.hits = Counter()
        for i in range(size):
            path = f"/p/{i}"
            name = f"Product {i:05d}"
            price = f"{rng.randrange(100_000) / 100:.2f}"
            self.products[path] = (name, price)
            children = range(4 * i + 1, min(4 * i + 5, size))
            links = "".join(f'<a href="/p/{j}">Related {j}</a>' for j in children)
            html = (
                '<!doctype html><html><head><meta charset="utf-8"><title>Shop</title></head>'
                f'<body><main><h1>{name}</h1><span class="price">{price}</span>'
                f'<nav>{links}</nav></main></body></html>'
            )
            self.pages[path] = html.encode("ascii")

    def validate(self, origin, output):
        expected = {f"{origin}{path}\t{name}\t{price}" for path, (name, price) in self.products.items()}
        for line in output:
            row = line.rstrip("\n")
            if row not in expected:
                raise ValueError(f"duplicate or incorrect row: {row[:200]!r}")
            expected.remove(row)
        if expected:
            raise ValueError(f"{len(expected)} missing rows, e.g. {next(iter(expected))}")
        if self.hits != Counter(self.pages.keys()):
            raise ValueError("expected exactly one GET per page")


@contextmanager
def serve(site):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            site.hits[self.path] += 1
            body = site.pages.get(self.path)
            if body is None:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()
