"""The soak has to notice every kind of defect that it claims to rule out."""
import copy
import unittest

import soak
from faults import FaultSite, Hit, random_site


class ProblemTests(unittest.TestCase):
    """Starts from the report of a perfect crawl and breaks one thing at a time."""

    def setUp(self):
        pages, self.alive, self.failed = random_site(7, 80, soak.MAX_FAULTS)
        self.assertTrue(self.failed)
        self.site = FaultSite(pages, stall_s=1)
        self.origin = "http://127.0.0.1:1"
        self.job = {"maxRequests": 1000}
        self.rows = [
            {"event": "page", "url": f"{self.origin}/p/{i}", "status": 200, "title": f"Page {i}", "end": f"END {i}"}
            for i in sorted(self.alive)]
        self.rows += [{"event": "failed", "url": f"{self.origin}/p/{i}"} for i in sorted(self.failed)]
        self.rows.append({"event": "stats", "finished": len(self.alive), "failed": len(self.failed),
                          "skipped": 0, "postponed": 0, "retries": 0})
        self.site.hits = [Hit(f"/p/{i}", None, 0, 0.01, True) for i in self.alive]
        self.site.hits += [Hit(f"/p/{i}", "500", 0, 0.01) for i in self.failed for _ in range(soak.MAX_RETRIES + 1)]

    def found(self, rows=None):
        return soak.problems(rows or self.rows, self.site, self.origin, self.alive, self.failed, self.job)

    def assert_found(self, text, rows=None):
        self.assertTrue(any(text in problem for problem in self.found(rows)), self.found(rows))

    def test_perfect_crawl(self):
        self.assertEqual(self.found(), [])

    def test_lost_and_doubled_rows(self):
        self.assert_found("saved: missing", self.rows[1:])
        self.assert_found("saved: not expected", self.rows[:1] + self.rows)

    def test_failed_callback_missing_or_called_twice(self):
        at = len(self.alive)
        self.assert_found("failed: missing", self.rows[:at] + self.rows[at + 1:])
        self.assert_found("failed: not expected", self.rows[:at + 1] + self.rows[at:])

    def test_cut_off_page_was_accepted(self):
        rows = copy.deepcopy(self.rows)
        rows[0]["end"] = None
        self.assert_found("wrong content", rows)

    def test_statistics_disagree(self):
        rows = copy.deepcopy(self.rows)
        rows[-1]["finished"] -= 1
        self.assert_found("stats: finished", rows)
        self.job = {"maxRequests": 5}
        self.assert_found("stats: more than 5")

    def test_page_fetched_again_after_success(self):
        self.site.hits.append(self.site.hits[0])
        self.assert_found("times after it worked")

    def test_too_few_tries_unknown_page_and_held_connection(self):
        self.site.hits.pop()
        self.assert_found("was given up after")
        self.site.hits.append(Hit("/trap", None, 0, 0.01, True))
        self.assert_found("which no page links to")
        self.site.hits.append(Hit("/p/0", "stall", 0, 60))
        self.assert_found("past the timeout")

    def test_crawl_that_never_ends(self):
        probe, soak.PROBE = soak.PROBE, "sleep"  # It gets the job as its argument.
        self.addCleanup(setattr, soak, "PROBE", probe)
        with self.assertRaisesRegex(AssertionError, "stuck"):
            soak.crawl(60, deadline=0.2)

    def test_same_seed_same_site(self):
        again = random_site(7, 80, soak.MAX_FAULTS)
        self.assertEqual(again[0], self.site.pages)
        self.assertEqual(again[1:], (self.alive, self.failed))
        self.assertEqual(soak.options_for(7), soak.options_for(7))


if __name__ == "__main__":
    unittest.main()
