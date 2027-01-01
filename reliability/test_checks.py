"""The soak has to notice every kind of defect that it claims to rule out."""
import copy
import time
import unittest
from unittest import mock

import soak
from faults import FaultSite, Hit, random_site


class ProblemTests(unittest.TestCase):
    """Starts from the report of a perfect crawl and breaks one thing at a time."""

    def setUp(self):
        pages, self.alive, self.failed = random_site(7, 80, soak.MAX_FAULTS)
        self.assertTrue(self.failed)
        for page in pages.values():
            page.handler_fails = False
        self.site = FaultSite(pages, stall_s=1)
        self.origin = "http://127.0.0.1:1"
        self.job = {"maxRequests": 1000}
        self.rows = [
            {"event": "page", "url": f"{self.origin}/p/{i}", "status": 200, "title": f"Page {i}", "end": f"END {i}",
             "retries": 0}
            for i in sorted(self.alive)]
        self.rows += [{"event": "failed", "url": f"{self.origin}/p/{i}", "retries": soak.MAX_RETRIES} for i in sorted(self.failed)]
        self.rows.append({"event": "stats", "finished": len(self.alive), "failed": len(self.failed),
                          "skipped": 0, "postponed": 0, "retries": soak.MAX_RETRIES * len(self.failed)})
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

        self.job = {}
        rows[-1]["finished"] += 1
        rows[-1]["retries"] += 1
        self.assert_found("stats: retries", rows)

    def test_saved_without_a_complete_answer(self):
        self.site.hits.pop(0)
        self.assert_found("was never sent completely")

    def test_page_fetched_again_after_success(self):
        path = self.site.hits[0].path
        for again in (Hit(path, None, 0, 0.01, True), Hit(path, None, 0.2, 0.9, True), Hit(path, "500", 5, 5.1)):
            with self.subTest(again=again):
                self.site.hits.append(again)
                self.assert_found("times after it worked")
                self.site.hits.pop()

    def test_a_failed_handler_may_fetch_its_page_once_more(self):
        path = self.site.hits[0].path
        self.site.pages[path].handler_fails = True
        self.site.hits.append(Hit(path, None, 1, 1.01, True))
        self.assert_found("its handler has to fail there")
        row = next(row for row in self.rows if row["url"] == self.origin + path)
        row["retries"] = 1
        self.rows[-1]["retries"] += 1
        self.assertEqual(self.found(), [])
        self.site.hits.append(Hit(path, None, 2, 2.01, True))
        self.assert_found("times after it worked")

    def test_an_answer_that_came_too_late_may_be_fetched_again(self):
        path = self.site.hits[0].path
        self.site.hits[0] = Hit(path, None, 0, 0.9, True)
        self.site.hits.append(Hit(path, None, 1, 1.01, True))
        self.assertEqual(self.found(), [])

    def test_wrong_number_of_tries(self):
        dead = self.site.hits[-1]
        self.site.pages[dead.path].always = "500"
        self.site.hits.append(dead)
        self.assert_found("was asked for")
        # The HTTP package may double the requests, but not add more.
        self.site.pages[dead.path].always = "close"
        self.site.hits += [dead] * soak.MAX_RETRIES
        self.assertEqual(self.found(), [])
        self.site.hits.append(dead)
        self.assert_found("was asked for")
        del self.site.hits[-soak.MAX_RETRIES - 3:]
        self.assert_found("was asked for")

    def test_wrong_number_of_retries_in_the_rows(self):
        rows = copy.deepcopy(self.rows)
        rows[0]["retries"] = soak.MAX_RETRIES
        self.assert_found("the server was asked 1 times", rows)
        rows = copy.deepcopy(self.rows)
        rows[-2]["retries"] -= 1
        self.assert_found("was given up after", rows)

    def test_unknown_page_and_held_connection(self):
        self.site.hits.append(Hit("/trap", None, 0, 0.01, True))
        self.assert_found("which no page links to")
        self.site.hits.append(Hit("/p/0", "stall", -60, 0))
        self.assert_found("past the timeout")

    def test_connection_that_never_ended(self):
        self.site.hits.append(Hit("/p/0", "stall", time.monotonic() - 5))
        with mock.patch.object(soak, "GRACE_S", 0.05):
            self.assert_found("still open after the crawl")
            self.assert_found("past the timeout")

    def test_crawl_that_never_ends(self):
        probe, soak.PROBE = soak.PROBE, "sleep"  # It gets the job as its argument.
        self.addCleanup(setattr, soak, "PROBE", probe)
        with self.assertRaisesRegex(AssertionError, "stuck"):
            soak.crawl(60, deadline=0.2)

    def test_same_seed_same_site(self):
        self.assertEqual(random_site(7, 80, soak.MAX_FAULTS), random_site(7, 80, soak.MAX_FAULTS))
        self.assertEqual(soak.options_for(7), soak.options_for(7))


if __name__ == "__main__":
    unittest.main()
