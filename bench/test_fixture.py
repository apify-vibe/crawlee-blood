"""Check client output and GET counts independently of the crawlers."""
import unittest

from fixture import Site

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


if __name__ == "__main__":
    unittest.main()
