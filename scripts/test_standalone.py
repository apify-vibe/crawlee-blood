"""Run a binary copied from its final Actor image against local fixtures."""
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


class HttpTests(unittest.TestCase):
    def run_actor(self, data, loopback=True):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "key_value_stores/default/INPUT.json"
            source.parent.mkdir(parents=True)
            source.write_text(json.dumps(data))
            env = {"APIFY_LOCAL_STORAGE_DIR": root}
            if loopback:
                env["APIFY_TEST_LOOPBACK"] = "1"
            result = subprocess.run(["/tmp/actor"], env=env, timeout=15, capture_output=True)
            files = sorted((Path(root) / "datasets/default").glob("[0-9]*.json"))
            return result, [json.loads(path.read_text()) for path in files]

    def crawl(self, maximum, *, loopback=True):
        site = Site(5)
        site.pages["/p/0"] = (
            b"<title>One &amp; two</title><h1>Root</h1>"
            b'<a href="http://localhost/skip">Off host</a>'
            b'<a href="/p/0#again">Same page</a><a href="/p/1">One</a>'
            b'<a href="/p/2">Two</a>'
        )
        with serve(site) as origin:
            data = {"startUrls": [{"url": f"{origin}/p/0"}], "maxRequests": maximum}
            result, rows = self.run_actor(data, loopback)
        return result, site, origin, rows

    def test_page_title_prefers_nonblank_head_text_then_metadata(self):
        cases = [
            # The blog's server HTML includes both a Docusaurus title and Open Graph metadata.
            (b'<title data-rh=true>Blog &amp; guides</title><meta property=og:title content="Card">', "Blog & guides"),
            (b'<title> </title><title>Page</title><meta property=og:title content="Card">', "Page"),
            (b'<title>\n</title><meta name=twitter:title content="Tweet">'
             b'<meta property=og:title content=" Blog &amp; news ">', "Blog & news"),
            (b'<meta property=og:title content=" "><meta name=twitter:title content="Card">', "Card"),
            (b'<meta property=og:title content="Blog">', "Blog"),
            (b'<script>document.title = "Dynamic"</script>', ""),
        ]
        site = Site(len(cases))
        for i, (head, _) in enumerate(cases):
            site.pages[f"/p/{i}"] = (
                b"<!doctype html><head>" + head + b"</head><body>"
                b"<svg><title>Icon</title></svg><h1>Heading</h1></body>"
            )
        with serve(site) as origin:
            starts = [{"url": origin + path} for path in site.pages]
            result, rows = self.run_actor({"startUrls": starts, "maxRequests": len(cases)})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([row["title"] for row in rows], [title for _, title in cases])
        self.assertEqual([row["heading"] for row in rows], ["Heading"] * len(cases))

    def assert_heading(self, html, expected):
        site = Site(1)
        site.pages["/p/0"] = html
        with serve(site) as origin:
            result, rows = self.run_actor({"startUrls": [{"url": origin + "/p/0"}], "maxRequests": 1})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([row["heading"] for row in rows], [expected])

    def test_heading_prefers_first_h1_even_after_h2(self):
        self.assert_heading(b"<h2>Intro</h2><h1>Blog</h1><h1>News</h1>", "Blog")

    def test_heading_uses_first_h2_without_h1(self):
        self.assert_heading(b"<h2>First post</h2><h2>Second post</h2>", "First post")

    def test_heading_is_empty_without_h1_or_h2(self):
        self.assert_heading(b"<title>Blog</title><h3>Archive</h3>", "")

    def test_dead_link_is_permanent_and_only_failed_seeds_fail_the_run(self):
        for start_bad in (False, True):
            site = Site(1)
            site.pages["/p/0"] = b'<a href="/missing">dead</a>'
            with serve(site) as origin:
                starts = [{"url": origin + "/p/0"}]
                if start_bad:
                    starts.append({"url": origin + "/missing"})
                result, rows = self.run_actor({"startUrls": starts, "maxRequests": 3})
            self.assertEqual(result.returncode, int(start_bad), result.stderr)
            self.assertEqual(site.hits, Counter(["/p/0", "/missing"]))
            self.assertIn(b"Pages failed: 1", result.stdout)
            self.assertEqual([row["url"] for row in rows], [origin + "/p/0"])

    def test_redirect_keeps_original_host_for_links(self):
        hits = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                hits.append(self.path)
                self.send_response(302 if self.path == "/start" else 200)
                if self.path == "/start":
                    self.send_header("Location", other + "/landing")
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                if self.path == "/landing":
                    self.wfile.write(f'<a href="/offsite">Other</a><a href="{origin}/back">Back</a>'.encode())

            def log_message(self, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), Handler) as first, HTTPServer(("127.0.0.2", 0), Handler) as second:
            origin = f"http://127.0.0.1:{first.server_port}"
            other = f"http://127.0.0.2:{second.server_port}"
            threads = [Thread(target=s.serve_forever, args=(0.02,), daemon=True) for s in (first, second)]
            for thread in threads:
                thread.start()
            try:
                result, rows = self.run_actor({"startUrls": [{"url": origin + "/start"}], "maxRequests": 4})
            finally:
                first.shutdown()
                second.shutdown()
                for thread in threads:
                    thread.join()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(hits, ["/start", "/landing", "/back"])
        self.assertEqual([row["url"] for row in rows], [other + "/landing", origin + "/back"])

    def test_limit_counts_seeds_and_new_pages(self):
        for limit in (1, 2, 3):
            with self.subTest(limit=limit):
                result, site, origin, rows = self.crawl(limit)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(site.hits, Counter(f"/p/{i}" for i in range(limit)))
                expected = [{"url": f"{origin}/p/0", "title": "One & two", "heading": "Root"}]
                for i in range(1, limit):
                    heading = site.products[f"/p/{i}"][0]
                    expected.append({"url": f"{origin}/p/{i}", "heading": heading, "title": heading + " | Daypacks"})
                self.assertEqual(rows, expected)

    def test_reject_limits_and_non_opted_in_loopback(self):
        for limit, allowed in ((0, True), (101, True), ("2", True), (1, False)):
            with self.subTest(limit=limit, allowed=allowed):
                result, site, _, rows = self.crawl(limit, loopback=allowed)
                self.assertGreater(result.returncode, 0)
                self.assertFalse(site.hits)
                self.assertFalse(rows)


INPUT = ("GET", "/v2/key-value-stores/kv/records/INPUT")
RUN = ("GET", "/v2/actor-runs/run")
QUEUE = ("POST", "/v2/request-queues/rq/requests")
CHARGE = ("POST", "/v2/actor-runs/run/charge")
OUTPUT = ("PUT", "/v2/key-value-stores/kv/records/OUTPUT")
PUSH = ("POST", "/v2/datasets/ds/items")
URL = "https://example.com/p#section"


class StorageTests(unittest.TestCase):
    def exercise(self, limit=None, *, duplicate=False, price=0.005, maximum=0.005, previous=None,
                 error_at=None, url=URL, at_home=False, item_price=None, event_name=None, model="PAY_PER_EVENT"):
        data = {"url": url}
        if limit is not None:
            data["maxChargeMicrousd"] = limit
        if event_name:
            data["eventName"] = event_name
        run = {
            "options": {"maxTotalChargeUsd": maximum},
            "chargedEventCounts": previous or {},
            "pricingInfo": {
                "pricingModel": model,
                "isPPEPlatformUsagePaidByUser": False,
                "pricingPerEvent": {"actorChargeEvents": {"request-queued": {"eventPriceUsd": price}}},
            },
        }
        if item_price is not None:
            events = run["pricingInfo"]["pricingPerEvent"]["actorChargeEvents"]
            events["apify-default-dataset-item"] = {"eventPriceUsd": item_price}
        if model is None:
            del run["pricingInfo"]
        queue = {"requestId": "entry", "wasAlreadyPresent": duplicate, "wasAlreadyHandled": False}
        replies = {INPUT: data, RUN: {"data": run}, QUEUE: {"data": queue}, CHARGE: {}, OUTPUT: {}, PUSH: {}}
        calls = []

        class Handler(BaseHTTPRequestHandler):
            def handle_operation(self):
                op = self.command, self.path
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                calls.append((op, json.loads(body) if body else None, self.headers.get("Idempotency-Key")))
                if "Authorization" in self.headers or op not in replies or op == error_at:
                    self.send_error(500)
                    return
                response = json.dumps(replies[op]).encode()
                self.send_response(201 if self.command == "POST" else 200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(response)))
                self.end_headers()
                self.wfile.write(response)

            do_GET = do_PUT = do_POST = handle_operation

            def log_message(self, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
            thread.start()
            try:
                env = {"APIFY_TEST_LOOPBACK_PORT": str(server.server_port)}
                if at_home:
                    env["APIFY_IS_AT_HOME"] = "1"
                result = subprocess.run(["/tmp/actor"], env=env, timeout=15, capture_output=True)
            finally:
                server.shutdown()
                thread.join()
        return result, calls

    def test_queue_and_receipt(self):
        for limit, duplicate in ((None, False), (0, False), (5000, False), (10000, True)):
            with self.subTest(limit=limit, duplicate=duplicate):
                result, calls = self.exercise(limit, duplicate=duplicate)
                self.assertEqual(result.returncode, 0, result.stderr)
                charged = bool(limit) and not duplicate
                expected = [(INPUT, None, None), (RUN, None, None)]
                expected.append((QUEUE, {"url": URL, "uniqueKey": URL.split("#")[0]}, None))
                receipt = {"url": URL, "requestId": "entry", "wasAlreadyPresent": duplicate}
                expected.append((PUSH, receipt, None))
                if charged:
                    expected.append((CHARGE, {"eventName": "request-queued", "count": 1}, "run-entry"))
                expected.append((OUTPUT, {"receipt": receipt, "charged": charged}, None))
                self.assertEqual(calls, expected)

    def test_invalid_budget_or_input(self):
        for options in ({"limit": 10001}, {"limit": -1}, {"limit": "1"}, {"url": "http://example.org/"},
                        {"limit": 5000, "event_name": "apify-default-dataset-item"}):
            result, calls = self.exercise(**options)
            self.assertGreater(result.returncode, 0)
            self.assertEqual(calls, [(INPUT, None, None)])

    def test_both_caps_and_no_previous_charges(self):
        for options in ({"price": 0.005001}, {"maximum": 0.004999}, {"price": None}, {"maximum": None},
                        {"price": 0}, {"previous": {"request-queued": 1}}):
            result, calls = self.exercise(5000, **options)
            self.assertGreater(result.returncode, 0)
            self.assertEqual(calls, [(INPUT, None, None), (RUN, None, None)])

    def test_synthetic_item_cost_never_triggers_a_second_explicit_charge(self):
        for limit, maximum in ((0, 0.006), (5999, 0.006), (6000, 0.005999)):
            result, calls = self.exercise(limit, maximum=maximum, item_price=0.001)
            self.assertGreater(result.returncode, 0)
            self.assertEqual(calls, [(INPUT, None, None), (RUN, None, None)])
        result, calls = self.exercise(6000, maximum=0.006, item_price=0.001)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([call[0] for call in calls], [INPUT, RUN, QUEUE, PUSH, CHARGE, OUTPUT])
        self.assertEqual(calls[4][1], {"eventName": "request-queued", "count": 1})

    def test_free_run_and_reject_unbudgeted_per_result(self):
        for model in (None, "FREE"):
            result, calls = self.exercise(model=model)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual([call[0] for call in calls], [INPUT, RUN, QUEUE, PUSH, OUTPUT])
        result, calls = self.exercise(model="PRICE_PER_DATASET_ITEM")
        self.assertGreater(result.returncode, 0)
        self.assertEqual(calls, [(INPUT, None, None), (RUN, None, None)])

    def test_first_error_stops_writes_and_never_retries(self):
        operations = [INPUT, RUN, QUEUE, PUSH, CHARGE, OUTPUT]
        for index, op in enumerate(operations):
            result, calls = self.exercise(5000, error_at=op)
            self.assertGreater(result.returncode, 0)
            self.assertEqual([call[0] for call in calls], operations[:index + 1])

    def test_platform_ignores_loopback_override(self):
        result, calls = self.exercise(at_home=True)
        self.assertGreater(result.returncode, 0)
        self.assertFalse(calls)


if __name__ == "__main__":
    unittest.main(verbosity=2)
