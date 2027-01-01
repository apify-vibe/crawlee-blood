"""Run the browser pages Actor against a loopback-only shop and record all requests."""
import json
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class FixtureServer(ThreadingHTTPServer):
    def __init__(self):
        super().__init__(("127.0.0.1", 0), Shop)
        self.hits = []
        self.connections = 0

    def get_request(self):
        client = super().get_request()
        self.connections += 1
        return client


class Shop(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.hits.append(self.path)
        self.send_response(302 if self.path == "/redirect" else 200)
        if self.path == "/redirect":
            self.send_header("Location", "/blocked")
        self.send_header("Content-Type", "text/plain" if self.path == "/robots.txt" else "text/html")
        self.end_headers()
        if self.path == "/robots.txt":
            self.wfile.write(b"User-agent: *\nDisallow: /hidden\n")
        elif self.path == "/page":
            target = f"http://127.0.0.1:{self.server.server_port}/blocked"
            self.wfile.write(f"""<!doctype html><title>Title</title>
                <meta http-equiv="refresh" content="0;url={target}">
                <h1>One     &amp; two</h1>
                <div hidden>secret</div><div style="display:none">invisible</div>
                <script>document.body.innerText = 'ran'; fetch('{target}')</script>
                <iframe src="{target}"></iframe><img src="{target}">
                <div onclick="fetch('{target}')">Český text &lt;script&gt;</div>
                <pre>a   b</pre>""".encode())
        elif self.path == "/links":
            self.wfile.write(b'<a href="/links#again">Here</a><a href="/next">Next</a><a href="/third">Last</a>')
        elif self.path == "/huge":
            self.wfile.write(b"x" * (1024 * 1024 + 1))
        else:
            self.wfile.write(b"<article><p>Another</p><p>page</p></article>")


class BrowserPagesTests(unittest.TestCase):
    def setUp(self):
        self.server = FixtureServer()
        self.origin = f"http://127.0.0.1:{self.server.server_port}"
        self.worker = threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True)
        self.worker.start()

    def tearDown(self):
        self.server.shutdown()
        self.worker.join()
        self.server.server_close()

    def crawl(self, urls, maximum=1, *, fixture=True, expected=0):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "key_value_stores/default/INPUT.json"
            source.parent.mkdir(parents=True)
            data = {"startUrls": [{"url": url} for url in urls], "maxRequests": maximum}
            source.write_text(json.dumps(data))
            env = {"HOME": root, "APIFY_LOCAL_STORAGE_DIR": root}
            if fixture:
                env["APIFY_TEST_LOOPBACK"] = "1"
            result = subprocess.run(["/usr/local/bin/actor"], capture_output=True, timeout=30, env=env)
            self.assertEqual(result.returncode, expected, (result.stderr, result.stdout))
            files = sorted((Path(root) / "datasets/default").glob("[0-9]*.json"))
            return [json.loads(path.read_text()) for path in files]

    def test_browser_layout_and_no_page_script_or_secondary_requests(self):
        page = self.origin + "/page"
        rows = self.crawl([page, page + "#duplicate", self.origin + "/next", self.origin + "/third"], 2)
        self.assertEqual(self.server.hits, ["/robots.txt", "/page", "/next"])
        self.assertEqual([row["url"] for row in rows], [page, self.origin + "/next"])
        self.assertEqual(rows[0]["text"].splitlines(), ["One & two", "Český text <script>", "a   b"])
        self.assertEqual(rows[1]["text"], "Another\n\npage")

    def test_discovered_links_share_the_limit(self):
        rows = self.crawl([self.origin + "/links"], 2)
        self.assertEqual(self.server.hits, ["/robots.txt", "/links", "/next"])
        self.assertEqual([row["url"] for row in rows], [self.origin + "/links", self.origin + "/next"])

    def test_validation_and_private_address_block(self):
        for url in [self.origin, self.origin.replace("http:", "https:"), "file:///tmp/no", "https://a@localhost/"]:
            self.assertFalse(self.crawl([url], fixture=False, expected=1))
        for limit in [0, 11, "1"]:
            self.assertFalse(self.crawl([self.origin], limit, expected=1))
        self.assertFalse(self.crawl([], expected=1))
        self.assertFalse(self.crawl([self.origin] * 11, expected=1))
        # A TLS ClientHello could reach the socket without producing a GET.
        self.assertEqual(self.server.connections, 0)

    def test_redirect_robots_and_oversize_responses(self):
        self.assertFalse(self.crawl([self.origin + path for path in ["/redirect", "/hidden", "/huge"]], 3, expected=1))
        self.assertEqual(self.server.hits, ["/robots.txt", "/redirect", "/huge"])


if __name__ == "__main__":
    unittest.main()
