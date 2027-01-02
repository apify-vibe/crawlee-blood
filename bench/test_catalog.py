"""Offline contract tests. The launcher gives this container only a loopback interface."""
import http.client
import json
import subprocess
import sys
import threading
import time
import unittest
from collections import Counter
from contextlib import contextmanager, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import catalog
from store.generate import SIZE, build

FULL = sys.argv[1:] == ["--test-full"]


@contextmanager
def serve(server):
    with server:
        thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


@contextmanager
def recording(status=200, body=None, wait=0):
    calls = []

    class Record(BaseHTTPRequestHandler):
        def do_GET(self):
            calls.append((self.path, time.monotonic(), self.headers.get("User-Agent"), self.headers.get("Cookie")))
            time.sleep(wait)
            self.send_response(status)
            if status == 302:
                self.send_header("Location", "/other")
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Set-Cookie", "seen=yes")
            self.end_headers()
            self.wfile.write(body or f"<title>{self.path}</title><h1>A &amp; <b>B</b></h1>".encode())

        def log_message(self, *args):
            pass

    with serve(ThreadingHTTPServer(("127.0.0.1", 0), Record)) as origin:
        yield origin, calls


def sitemap():
    return "<urlset xmlns='http://www.sitemaps.org/schemas/sitemap/0.9'>" + "".join(
        f"<url><loc>{catalog.TEST_SITE}/scraping/large-catalog/product/{i}</loc></url>" for i in range(2000)
    ) + "</urlset>"


class CatalogTests(unittest.TestCase):
    def test_only_named_targets_and_exact_sizes(self):
        codes = [f"B{i:09d}" for i in range(10)]
        self.assertEqual(catalog.target(["amazon", "--permitted", *codes])[1:4], ((10,), 1, 5000))
        self.assertEqual(catalog.target(["testingurl"])[1:4], ((1, 10, 100, 1000), 4, 250))
        args = ["hosted", "https://my-run.runs.apify.net"]
        self.assertEqual(catalog.target(args)[4], [f"/p/{i}" for i in range(SIZE)])
        for bad in (["amazon", *codes], ["amazon", "--permitted", *codes[:-1], codes[0]],
                    ["amazon", "--permitted", *codes, "other"], ["hosted", "http://127.0.0.1"],
                    ["hosted", args[1] + "@evil.example"], ["hosted", args[1] + "/foo"], ["testingurl", "/more"]):
            with self.assertRaises(ValueError):
                catalog.target(bad)
        with patch("catalog.socket.getaddrinfo", return_value=[(0, 0, 0, "", ("198.18.0.1", 443))]):
            with self.assertRaises(ValueError):
                catalog.public_address(catalog.TEST_SITE)

    def test_rules_and_guidance_before_catalog(self):
        metadata = {"/robots.txt": "User-agent: *\nAllow: /",
                    "/": "Go ahead and scrape this site. No rate limiting except ... <a>Large catalog</a>",
                    catalog.SITEMAP: sitemap()}
        calls = []

        def fetch(origin, path, types):
            calls.append(path)
            return metadata[path]

        paths, _ = catalog.preflight(catalog.TEST_SITE, [], 0, fetch)
        self.assertEqual(calls, list(metadata))
        self.assertEqual(len(set(paths)), 1000)
        metadata["/robots.txt"] += "\nDisallow: /scraping/large-catalog/product/1$"
        with self.assertRaises(ValueError):
            catalog.preflight(catalog.TEST_SITE, [], 0, fetch)
        metadata["/robots.txt"] = "User-agent: *\nDisallow: /*sitemap*"
        calls.clear()
        with self.assertRaises(ValueError):
            catalog.preflight(catalog.TEST_SITE, [], 0, fetch)
        self.assertEqual(calls, ["/robots.txt"])
        metadata["/robots.txt"] = "User-agent: *\nAllow: /"
        metadata["/"] = "Crawling disabled"
        with self.assertRaises(ValueError):
            catalog.preflight(catalog.TEST_SITE, [], 0, fetch)
        for rules in ("", "<html>oops", "User-agent: CrawleeBlood\nCrawl-delay: 0.3"):
            with self.assertRaises(ValueError):
                catalog.allowed(rules, ["/x"], 250)

    def test_sitemap_cannot_change_host_or_repeat_pages(self):
        xml = sitemap()
        for bad in (xml.replace("product/10<", "product/9<"), xml.replace("product/10<", "../other<"),
                    xml.replace(catalog.TEST_SITE, "https://other.invalid", 1), "<!DOCTYPE x>" + xml):
            with self.assertRaises(ValueError):
                catalog.products(bad)

    def test_rotated_same_paths_mismatch_and_stop(self):
        seen = []

        def measure(name, origin, paths, *args):
            seen.append((name, tuple(paths)))
            return dict(client=name, successes=len(paths), blocked=False, errors=[], fields_sha256="same")

        names = list(catalog.CLIENTS)
        paths = [f"/{n}" for n in range(1000)]
        with patch("catalog.measure", measure):
            report = catalog.compare(catalog.TEST_SITE, catalog.SIZES, 4, 0, paths, "test", "rules")
        self.assertTrue(report["complete"])
        for i, size in enumerate(catalog.SIZES):
            self.assertEqual(seen[i*4:i*4+4], [(n, tuple(paths[:size])) for n in names[i:] + names[:i]])

        def changed(name, origin, paths, *args):
            result = measure(name, origin, paths, *args)
            result.update(blocked=name == names[0] and len(paths) == 10, fields_sha256=name)
            return result
        with patch("catalog.measure", changed):
            report = catalog.compare(catalog.TEST_SITE, catalog.SIZES, 4, 0, paths, "test", "rules")
        self.assertFalse(report["complete"])
        self.assertFalse(report["runs"][0]["correct"])  # Four complete crawls with differing fields
        self.assertEqual(report["runs"][-1]["skipped"], names[:1])

    def test_bad_rows_and_amazon_has_no_times_or_text(self):
        name = next(iter(catalog.CLIENTS))
        url = catalog.AMAZON + "/dp/0123456789"
        row = dict(url=url, loaded=url, title="Example", heading="Item", status=200)
        with patch("catalog.metered") as run:
            run.return_value = (json.dumps(row) + '\n{"blocked":true}\n').encode(), None, 1, 0.125, 3.5
            self.assertEqual(catalog.measure(name, catalog.AMAZON, ["/dp/0123456789"], 1, 5000),
                             dict(client=name, successes=1, blocked=True))
            row.update(url="http://site/a", loaded="http://site/a")
            run.return_value = (json.dumps(row) + "\n" + json.dumps(row) + "\ninvalid\n").encode(), None, 1, 0.125, 3.5
            bad = catalog.measure(name, "http://site", ["/a", "/b"], 4, 0)
            self.assertEqual(bad["successes"], 1)
            self.assertEqual(len(bad["errors"]), 3)
            self.assertEqual((bad["cpu_s"], bad["peak_rss_mib"]), (0.125, 3.5))

    def test_incomplete_process_has_no_client_metrics(self):
        for script, reason in [("raise SystemExit(7)", "exit 7"), ("import time; time.sleep(30)", "timeout")]:
            _, failure, wall, cpu, rss = catalog.metered([sys.executable, "-c", script], timeout=1)
            self.assertEqual(failure, reason)
            self.assertGreater(wall, 0)
            self.assertIsNone(cpu)
            self.assertIsNone(rss)

    def test_clients_headers_pacing_and_fields(self):
        paths = [f"/{n}" for n in range(6)]
        expected = {p: (p, "A & B") for p in paths}
        for name in catalog.CLIENTS:
            with self.subTest(name=name), recording(wait=0.1) as (origin, calls):
                result = catalog.measure(name, origin, paths, 4, 50, expected)
                self.assertEqual(result["errors"], [], result)
                self.assertGreater(result["cpu_s"], 0)
                self.assertGreater(result["peak_rss_mib"], 0)
                self.assertEqual(Counter(c[0] for c in calls), Counter(paths))
                self.assertTrue(all(c[2:] == (catalog.AGENT, None) for c in calls), calls)
                self.assertTrue(all(b[1] - a[1] >= 0.035 for a, b in zip(calls, calls[1:])), calls)

    def test_clients_stop_and_refuse_redirects(self):
        for name in catalog.CLIENTS:
            for status, body in [(403, None), (429, None), (200, b"<title>Robot Check</title>"),
                                 (503, b"<form>CAPTCHA</form>"), (302, None)]:
                with self.subTest(name=name, status=status), recording(status, body) as (origin, calls):
                    paths = ["/one"] if status == 302 else ["/one", "/two", "/three"]
                    result = catalog.measure(name, origin, paths, 1, 10)
                    self.assertEqual(len(calls), 1, (calls, result))
                    self.assertEqual(result["successes"], 0)
                    self.assertEqual(result["blocked"], status != 302, result)

    def test_waiting_workers_stop_on_a_refusal(self):
        for name in catalog.CLIENTS:
            with self.subTest(name=name), recording(403) as (origin, calls):
                result = catalog.measure(name, origin, [f"/{n}" for n in range(10)], 4, 250)
                self.assertTrue(result["blocked"], result)
                self.assertEqual(len(calls), 1, calls)

    def test_hosted_store(self):
        size = SIZE if FULL else 12
        paths = [f"/p/{i}" for i in range(size)]
        with open("products.ndjson", "w", encoding="utf-8") as data, redirect_stdout(data):
            build()
        with subprocess.Popen(["node", "bench/store/server.mjs", "--loopback"],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as server:
            try:
                port = int(server.stdout.readline())
                origin = f"http://127.0.0.1:{port}"
                client = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                client.request("GET", "/robots.txt")
                rules = client.getresponse().read().decode()
                catalog.allowed(rules, paths, 0)
                with self.assertRaises(ValueError):
                    catalog.allowed(rules, ["/private"], 0)
                for path in ("/p/10000", "/p/0001", "/p/1?other", "/server.mjs"):
                    client.request("GET", path)
                    reply = client.getresponse()
                    self.assertEqual(reply.status, 404)
                    self.assertFalse(reply.read())
                client.close()
                report = catalog.compare(origin, (size,), 4, 0, paths, "test", "rules")
            finally:
                server.stdin.close()
        self.assertEqual(server.returncode, 0)
        self.assertEqual(report["site"], "controlled hosted store")
        for result in report["runs"][0]["results"]:
            print(result["client"], result["successes"], result["errors"][:2], file=sys.stderr)
        self.assertTrue(report["complete"])


if __name__ == "__main__":
    if unittest.main(argv=[sys.argv[0]], verbosity=2, exit=False).result.wasSuccessful():
        print("passed")
    else:
        sys.exit(1)
