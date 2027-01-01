"""Check client output and GET counts independently of the crawlers."""
import re
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from urllib.request import urlopen

from fixture import Site, serve

ORIGIN = "http://127.0.0.1:8000"


class FixtureValidationTests(unittest.TestCase):
    def setUp(self):
        self.site = Site(2)
        self.site.hits.update(self.site.pages.keys())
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

    def test_rejects_duplicate_get_with_correct_output(self):
        self.site.hits["/p/0"] += 1
        with self.assertRaisesRegex(ValueError, "exactly one GET per page"):
            self.site.validate(ORIGIN, self.rows)

    def test_rejects_missing_get_with_correct_output(self):
        del self.site.hits["/p/1"]
        with self.assertRaisesRegex(ValueError, "exactly one GET per page"):
            self.site.validate(ORIGIN, self.rows)


class ThreadedFixtureTests(unittest.TestCase):
    def test_larger_pages_keep_products_and_links(self):
        small = Site(31)
        shop = Site(31, concurrency=4)
        self.assertEqual(shop.products, small.products)
        self.assertEqual(shop.pages, Site(31, concurrency=4).pages)
        for path, body in shop.pages.items():
            self.assertGreater(len(body), 5 * 1024)
            self.assertEqual(re.findall(rb'href="([^"]+)"', body), re.findall(rb'href="([^"]+)"', small.pages[path]))

    def test_rejects_excess_concurrency_with_correct_rows(self):
        shop = Site(5, concurrency=4)
        shop.hits.update(shop.pages.keys())
        shop.peak = 5
        rows = [f"{ORIGIN}{path}\t{name}\t{price}" for path, (name, price) in shop.products.items()]
        with self.assertRaisesRegex(ValueError, "peak 5"):
            shop.validate(ORIGIN, rows)

    def test_overlapping_gets_required_on_every_run(self):
        shop = Site(5, concurrency=4)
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
