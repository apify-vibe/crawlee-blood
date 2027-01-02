"""Check client output and GET counts independently of the crawlers."""
import unittest
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from threading import current_thread
from unittest.mock import patch
from urllib.request import urlopen

from fixture import SERVER_WORKERS, Site, serve
from measure import fixture_sha256

ORIGIN = "http://127.0.0.1:8000"


class FixtureValidationTests(unittest.TestCase):
    def setUp(self):
        self.site = Site(2)
        for path in self.site.pages:
            with self.site.request(path):
                pass
        self.rows = [
            f"{ORIGIN}{path}\t{name}\t{price}\n"
            for path, (name, price) in self.site.products.items()
        ]

    def test_accepts_complete_output_in_any_order(self):
        self.site.validate(ORIGIN, reversed(self.rows))

    def test_rejects_duplicate_row(self):
        with self.assertRaisesRegex(ValueError, "duplicate or incorrect row"):
            self.site.validate(ORIGIN, self.rows + [self.rows[0]])

    def test_rejects_missing_row(self):
        with self.assertRaisesRegex(ValueError, "missing rows"):
            self.site.validate(ORIGIN, self.rows[:-1])

    def test_rejects_malformed_row(self):
        self.rows[0] = self.rows[0].replace("\t", ",")
        with self.assertRaisesRegex(ValueError, "duplicate or incorrect row"):
            self.site.validate(ORIGIN, self.rows)

    def test_rejects_undecoded_entity(self):
        self.rows[0] = self.rows[0].replace("®", "&reg;")
        with self.assertRaisesRegex(ValueError, "incorrect row"):
            self.site.validate(ORIGIN, self.rows)

    def test_rejects_script_or_comment_request(self):
        self.site.hits["/preview"] += 1
        with self.assertRaisesRegex(ValueError, "exactly one GET"):
            self.site.validate(ORIGIN, self.rows)

    def test_rejects_overlap_at_limit_one(self):
        self.site.reset()
        with self.site.request("/p/0"), self.site.request("/p/1"):
            pass
        with self.assertRaisesRegex(ValueError, "peak 2"):
            self.site.validate(ORIGIN, self.rows)

    def test_rejects_duplicate_get_with_correct_output(self):
        self.site.hits["/p/0"] += 1
        with self.assertRaisesRegex(ValueError, "exactly one GET per page"):
            self.site.validate(ORIGIN, self.rows)

    def test_rejects_missing_get_with_correct_output(self):
        del self.site.hits["/p/1"]
        with self.assertRaisesRegex(ValueError, "exactly one GET per page"):
            self.site.validate(ORIGIN, self.rows)


class ProductLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.links.append(dict(attrs)["href"])


class ThreadedFixtureTests(unittest.TestCase):
    def test_one_page_at_limit_four_requires_one_get_and_one_correct_row(self):
        shop = Site(1, concurrency=4)
        name, price = shop.products["/p/0"]
        rows = [f"{ORIGIN}/p/0\t{name}\t{price}"]
        for _ in range(2):
            shop.reset()
            with shop.request("/p/0"):
                pass
            self.assertEqual(shop.peak, 1)
            shop.validate(ORIGIN, rows)
            with self.assertRaisesRegex(ValueError, "missing rows"):
                shop.validate(ORIGIN, [])
            shop.peak = 2
            with self.assertRaisesRegex(ValueError, "peak 2"):
                shop.validate(ORIGIN, rows)
            shop.hits["/p/0"] += 1
            with self.assertRaisesRegex(ValueError, "exactly one GET"):
                shop.validate(ORIGIN, rows)

    def test_four_requests_need_four_children_except_on_a_single_page(self):
        for size in (0, 2, 3, 4):
            with self.assertRaises(ValueError):
                Site(size, concurrency=4)

    def test_only_delayed_product_requests_wait_before_returning_the_body(self):
        baseline = Site(1)
        shop = Site(1, response_delay_ms=2)
        with patch("fixture.sleep") as wait:
            with baseline.request("/p/0"), shop.request("/missing"):
                wait.assert_not_called()
            for _ in range(2):
                shop.reset()
                with shop.request("/p/0") as body:
                    wait.assert_called_once_with(0.002)
                    self.assertEqual(body, baseline.pages["/p/0"])
                wait.reset_mock()

    def test_server_reuses_workers_and_joins_them_on_exit(self):
        shop = Site(1)
        threads = set()
        request = shop.request

        def record_worker(path):
            threads.add(current_thread())
            return request(path)

        with patch.object(shop, "request", record_worker), serve(shop) as origin:
            for _ in range(SERVER_WORKERS + 1):
                with urlopen(origin + "/p/0", timeout=5) as response:
                    self.assertEqual(response.read(), shop.pages["/p/0"])
        self.assertGreater(len(threads), 0)
        self.assertLessEqual(len(threads), SERVER_WORKERS)
        self.assertFalse(any(thread.is_alive() for thread in threads))

    def test_first_page_clock_resets_between_clients(self):
        shop = Site(5)
        with serve(shop) as origin:
            for path in ("/p/0", "/p/1"):
                with urlopen(origin + path, timeout=5) as response:
                    response.read()
                if path == "/p/0":
                    first = shop.first_page_ns
                    self.assertGreater(first, 0)
                self.assertEqual(shop.first_page_ns, first)
        shop.reset()
        self.assertIsNone(shop.first_page_ns)

    def test_same_pages_and_expected_rows_at_both_limits(self):
        serial = Site(31)
        shop = Site(31, concurrency=4)
        self.assertEqual(shop.products, serial.products)
        self.assertEqual(shop.pages, serial.pages)
        self.assertEqual(shop.products["/p/0"], ("Ridge & Trail® Alpine Daypack #00000", "856.87"))
        self.assertIn("Café", shop.products["/p/2"][0])
        self.assertIn(b"00000</h1>", shop.pages["/p/0"])
        self.assertIn(b"00001</span></h1>", shop.pages["/p/1"])
        self.assertIn(b"<b>856</b>&#46;<small>87</small>", shop.pages["/p/0"])

    def test_decoded_links_ignore_script_and_comment_markup(self):
        shop = Site(31)
        for i, body in enumerate(shop.pages.values()):
            self.assertGreater(len(body), 5 * 1024)
            self.assertIn(b'href="/preview"', body)
            self.assertIn(b'href="/sale"', body)
            parser = ProductLinks()
            parser.feed(body.decode("utf-8"))
            parser.close()
            self.assertEqual(parser.links, [f"/p/{j}" for j in range(4 * i + 1, min(4 * i + 5, 31))])

    def test_fixture_digest_covers_paths_and_bodies_in_stable_order(self):
        pages = Site(5).pages
        digest = fixture_sha256(pages)
        self.assertEqual(digest, fixture_sha256(dict(reversed(list(pages.items())))))
        self.assertNotEqual(digest, fixture_sha256({**pages, "/p/0": b"changed"}))
        self.assertNotEqual(fixture_sha256({"/p/1": b"2"}), fixture_sha256({"/p/12": b""}))

    def test_rejects_excess_concurrency_with_correct_rows(self):
        shop = Site(5, concurrency=4)
        shop.hits.update(shop.pages.keys())
        shop.peak = 5
        rows = [f"{ORIGIN}{path}\t{name}\t{price}" for path, (name, price) in shop.products.items()]
        with self.assertRaisesRegex(ValueError, "peak 5"):
            shop.validate(ORIGIN, rows)

    def test_overlapping_gets_required_on_every_run(self):
        shop = Site(5, concurrency=4, response_delay_ms=2)
        with serve(shop) as origin:
            def fetch(path):
                with urlopen(origin + path, timeout=10) as response:
                    return response.read()

            rows = [f"{origin}{path}\t{name}\t{price}" for path, (name, price) in shop.products.items()]
            self.assertEqual(fetch("/p/0"), shop.pages["/p/0"])
            with ThreadPoolExecutor(max_workers=4) as pool:
                children = list(shop.pages)[1:]
                self.assertEqual(list(pool.map(fetch, children)), [shop.pages[path] for path in children])
            self.assertEqual(shop.peak, 4)
            shop.validate(origin, rows)

            with patch("fixture.OVERLAP_TIMEOUT_S", 0.01):
                shop.reset()
            self.assertEqual(shop.peak, 0)
            self.assertFalse(shop.hits)
            for path in shop.pages:
                fetch(path)
            self.assertEqual(shop.peak, 1)
            with self.assertRaisesRegex(ValueError, "four overlapping GETs.*timeout True"):
                shop.validate(origin, rows)


if __name__ == "__main__":
    unittest.main()
