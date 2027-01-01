"""Exercise the compiled Actor and API probe on loopback in the offline benchmark image."""
import html
import json
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

sys.path.insert(0, "/bench")
from fixture import Site, serve


class LocalActorTests(unittest.TestCase):
    def setUp(self):
        storage = tempfile.TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        self.root = Path(storage.name)
        self.input = self.root / "key_value_stores/default/INPUT.json"
        self.input.parent.mkdir(parents=True)
        self.dataset = self.root / "datasets/default"

    def run_actor(self, loopback=True, at_home=False, input_key=None):
        env = {"APIFY_LOCAL_STORAGE_DIR": str(self.root)}
        if loopback:
            env["APIFY_TEST_LOOPBACK"] = "1"
        if at_home:
            env["APIFY_IS_AT_HOME"] = "1"
        if input_key is not None:
            env["ACTOR_INPUT_KEY"] = input_key
        result = subprocess.run(["/tmp/actor"], cwd=self.root, env=env, timeout=15, stdout=subprocess.PIPE)
        self.progress = result.stdout.decode().splitlines()
        return result.returncode

    def assert_rows(self, expected):
        metadata = self.dataset / "__metadata__.json"
        if expected or metadata.exists():
            self.assertEqual(json.loads(metadata.read_bytes())["item_count"], len(expected))
        files = sorted(path for path in self.dataset.glob("*.json") if path != metadata)
        self.assertEqual([path.name for path in files], [f"{i:09d}.json" for i in range(1, len(expected) + 1)])
        self.assertEqual([json.loads(path.read_bytes()) for path in files], expected)

    def test_extract_only_start_urls_and_append_on_restart(self):
        site = Site(5)
        with serve(site) as origin:
            expected = []
            for paths in (["/p/0", "/p/1"], ["/p/2"]):
                urls = [{"url": origin + path} for path in paths]
                for path in paths:
                    # Also exercise entity decoding on the original small shop.
                    page = site.pages[path].replace(b"<title>Shop", f"<title>Shop &amp; gear {path}".encode())
                    site.pages[path] = page
                    title = page.split(b"<title>")[1].split(b"</title>")[0].decode()
                    expected.append({"url": origin + path, "title": html.unescape(title)})
                self.input.write_text(json.dumps({"startUrls": urls}))
                self.assertEqual(self.run_actor(), 0)
                self.assertEqual(self.progress, [
                    "Starting page crawl",
                    *(f"Start URL: {origin}{path}" for path in paths),
                    f"Items saved: {len(paths)}",
                    "Done",
                ])
                self.assert_rows(expected)
                self.assertEqual(site.hits, Counter(paths))
                site.reset()

    def test_blank_title_uses_head_metadata(self):
        site = Site(2)
        site.pages["/p/0"] = b'<title> </title><meta data-rh=true property=og:title content="Blog &amp; guides">'
        site.pages["/p/1"] = b'<meta name=twitter:title content="Card"><body><svg><title>Icon</title></svg>'
        with serve(site) as origin:
            starts = [{"url": origin + path} for path in site.pages]
            self.input.write_text(json.dumps({"startUrls": starts}))
            self.assertEqual(self.run_actor(), 0)
            self.assert_rows([dict(starts[0], title="Blog & guides"), dict(starts[1], title="Card")])

    def test_cli_input_key_and_svg_title_without_page_title(self):
        site = Site(1)
        site.pages["/p/0"] = b"<html><body><svg><title>Cart icon</title></svg></body></html>"
        with serve(site) as origin:
            url = origin + "/p/0"
            self.input.write_text("{}")
            self.input.with_name("__CLI_INPUT.json").write_text(json.dumps({"startUrls": [{"url": url}]}))
            self.assertGreater(self.run_actor(input_key="../__CLI_INPUT"), 0)
            self.assertEqual(self.run_actor(input_key="__CLI_INPUT"), 0)
            self.assert_rows([{"url": url, "title": ""}])
            self.assertEqual(site.hits, Counter(["/p/0"]))

    def test_reject_invalid_input(self):
        too_many = json.dumps({"startUrls": [{"url": "http://127.0.0.1/"}] * 101})
        for data in ("{", "{}", '{"startUrls":"bad"}', '{"startUrls":[]}', '{"startUrls":[{}]}', too_many):
            with self.subTest(data=data):
                self.input.write_text(data)
                self.assertGreater(self.run_actor(), 0)
                self.assert_rows([])

    def test_loopback_requires_opt_in_and_local_mode(self):
        site = Site(5)
        with serve(site) as origin:
            self.input.write_text(json.dumps({"startUrls": [{"url": origin + "/p/0"}]}))
            for options in ({"loopback": False}, {"at_home": True}):
                with self.subTest(**options):
                    self.assertGreater(self.run_actor(**options), 0)
                    self.assertFalse(site.hits)
                    self.assert_rows([])

    def test_loopback_never_follows_redirects(self):
        calls = []

        class Redirect(BaseHTTPRequestHandler):
            def do_GET(self):
                calls.append(self.path)
                self.send_response(302)
                self.send_header("Location", "/other")
                self.end_headers()

            def log_message(self, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), Redirect) as server:
            thread = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
            thread.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}/start"
                self.input.write_text(json.dumps({"startUrls": [{"url": url + "?filter=blue#detail"}]}))
                self.assertGreater(self.run_actor(), 0)
                self.assertEqual(self.progress, ["Starting page crawl", f"Start URL: {url}", "Items saved: 0"])
            finally:
                server.shutdown()
                thread.join()
        self.assertEqual(calls, ["/start?filter=blue"])
        self.assert_rows([])


CALLS = [
    ("GET", "/v2/key-value-stores/kv/records/INPUT", None),
    ("POST", "/v2/datasets/ds/items", {"ok": True}),
    ("PUT", "/v2/key-value-stores/kv/records/OUTPUT", {"ok": True}),
    ("POST", "/v2/request-queues/rq/requests", {"url": "https://example.org/", "uniqueKey": "example"}),
]


class ApiProbeTests(unittest.TestCase):
    def check_probe(self, fail_at=None, status=200, error_body=b'{"ok":true}'):
        calls = []

        class Handler(BaseHTTPRequestHandler):
            def handle_call(self):
                if "Authorization" in self.headers or "Proxy-Authorization" in self.headers or "?" in self.path:
                    calls.append("unexpected authorization or query string")
                    self.send_error(403)
                    return
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                if self.command == "GET" and body:
                    calls.append("unexpected GET body")
                    self.send_error(400)
                    return
                if body and self.headers.get_content_type() != "application/json":
                    calls.append("expected application/json")
                    self.send_error(415)
                    return
                code, data = (200, b'{"ok":true}') if self.command == "GET" else (201, b"")
                if len(calls) == fail_at:
                    # Keep valid JSON on HTTP errors so a parse failure cannot mask a bad status check.
                    code, data = status, error_body
                calls.append((self.command, self.path, json.loads(body) if body else None))
                self.send_response(code)
                if 300 <= code < 400:
                    self.send_header("Location", "/redirected")
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PUT = handle_call

            def log_message(self, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
            thread.start()
            try:
                origin = f"http://127.0.0.1:{server.server_port}"
                result = subprocess.run(["/tmp/probe", origin], env={}, timeout=15)
            finally:
                server.shutdown()
                thread.join()
        expected = CALLS if fail_at is None else CALLS[:fail_at + 1]
        # Preserve the JSON distinction between true and 1, which compare equal in Python.
        self.assertEqual(json.dumps(calls, sort_keys=True), json.dumps(expected, sort_keys=True))
        if fail_at is None:
            self.assertEqual(result.returncode, 0)
        else:
            self.assertGreater(result.returncode, 0)

    def test_read_push_write_and_enqueue(self):
        self.check_probe()

    def test_reject_malformed_input_record(self):
        self.check_probe(fail_at=0, status=200, error_body=b'{"ok":')

    def test_stop_on_server_error_or_redirect(self):
        for status in (500, 302, 307):
            for index, (method, path, _) in enumerate(CALLS):
                with self.subTest(status=status, method=method, path=path):
                    self.check_probe(index, status)


if __name__ == "__main__":
    unittest.main(verbosity=2)
