"""The soak and parity checks have to notice every kind of defect that they claim to rule out."""
import contextlib
import copy
import io
import json
import time
import unittest
from pathlib import Path
from unittest import mock

import allowed
import parity
import parity_doc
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
        for fault in ("500", "close", "reset"):
            with self.subTest(fault=fault):
                self.site.pages[dead.path].always = fault
                self.site.hits.append(dead)
                self.assert_found("was asked for")
                self.site.hits.pop()
                self.assertEqual(self.found(), [])
        self.site.hits.pop()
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


class ParityTests(unittest.TestCase):
    """Verify parity.compare, CLI filtering/strict checks, and parity_doc.render."""

    @staticmethod
    def _seen(tag):
        return {"result": [f"a 200 \"{tag}\""], "gets": "a"}

    def _entry(self, blood, python, js, **extra):
        row = {"blood": self._seen(blood), "python": self._seen(python), "js": self._seen(js)}
        row.update(extra)
        return row

    def test_compare_identical_and_drift(self):
        same = {"s": self._entry("T", "T", "T")}
        self.assertEqual(parity.compare(same, same, strict=True), [])

        stale = {"s": self._entry("T", "T", "T", verdict="choice", why="old")}
        self.assertTrue(any("no longer differs" in p for p in parity.compare(same, stale)))

        stale_matches = {"s": self._entry("T", "T", "T", matches="js")}
        self.assertTrue(any("must not carry" in p for p in parity.compare(same, stale_matches)))

        only_recorded = {"s": self._entry("T", "T", "T"), "gone": self._entry("T", "T", "T")}
        self.assertTrue(any("gone: in parity.json only" in p for p in parity.compare(same, only_recorded)))

        changed = {"s": self._entry("B", "T", "T")}
        self.assertTrue(any("blood now does" in p for p in parity.compare(changed, same)))

    def test_compare_split_matches_enforcement(self):
        found_js = {"s": self._entry("J", "P", "J")}
        ok_js = {"s": self._entry("J", "P", "J", verdict="split", matches="js", why="matches JS")}
        self.assertEqual(parity.compare(found_js, ok_js, strict=True), [])

        found_py = {"s": self._entry("P", "P", "J")}
        ok_py = {"s": self._entry("P", "P", "J", verdict="split", matches="python", why="matches Python")}
        self.assertEqual(parity.compare(found_py, ok_py, strict=True), [])

        missing_matches = {"s": self._entry("J", "P", "J", verdict="split", why="matches JS")}
        self.assertTrue(any("requires matches" in p for p in parity.compare(found_js, missing_matches)))

        bad_matches = {"s": self._entry("J", "P", "J", verdict="split", matches="rust", why="matches JS")}
        self.assertTrue(any("requires matches" in p for p in parity.compare(found_js, bad_matches)))

        wrong_side = {"s": self._entry("J", "P", "J", verdict="split", matches="python", why="wrong")}
        self.assertTrue(any("blood does not match python" in p for p in parity.compare(found_js, wrong_side)))

        same_upstreams = {"s": self._entry("B", "U", "U")}
        fake_split = {"s": self._entry("B", "U", "U", verdict="split", matches="js", why="fake")}
        problems = parity.compare(same_upstreams, fake_split)
        self.assertTrue(any("requires python and js to differ" in p for p in problems))
        self.assertTrue(any("blood does not match js" in p for p in problems))

    def test_compare_strict_and_non_split_rules(self):
        found = {"s": self._entry("B", "U", "U")}
        for verdict in ("choice", "fix", "missing"):
            rec = {"s": self._entry("B", "U", "U", verdict=verdict, why="reason")}
            self.assertEqual(parity.compare(found, rec, strict=False), [])
            problems = parity.compare(found, rec, strict=True)
            self.assertTrue(any(f"open {verdict} difference under --strict" in p for p in problems), problems)

        with_matches = {"s": self._entry("B", "U", "U", verdict="choice", matches="js", why="reason")}
        self.assertTrue(any("only allowed for split" in p for p in parity.compare(found, with_matches)))

        blank_why = {"s": self._entry("B", "U", "U", verdict="choice", why="   ")}
        self.assertTrue(any("needs a verdict and a reason" in p for p in parity.compare(found, blank_why)))

    def test_select_scenarios_parse_args_and_summary(self):
        names = ["status 400", "429 once", "POST with bytes"]
        self.assertEqual(parity.select_scenarios(names, []), names)
        self.assertEqual(parity.select_scenarios(names, ["429"]), ["429 once"])
        self.assertEqual(parity.select_scenarios(names, ["post", "STATUS"]), ["status 400", "POST with bytes"])

        args = parity.parse_args(["--strict", "--scenario", "429", "--scenario", "status"])
        self.assertTrue(args.strict)
        self.assertFalse(args.record)
        self.assertEqual(args.scenario, ["429", "status"])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parity.parse_args(["--strict", "--record"])

        recorded = {
            "a": self._entry("T", "T", "T"),
            "b": self._entry("J", "P", "J", verdict="split", matches="js", why="js"),
            "c": self._entry("P", "P", "J", verdict="split", matches="python", why="py"),
            "d": self._entry("B", "U", "U", verdict="choice", why="c"),
            "e": self._entry("B", "U", "U", verdict="fix", why="f"),
        }
        self.assertEqual(
            parity.summary_line(recorded),
            "OK parity: 4 known differences (1 identical, 2 split [1 JS, 1 Python], 1 open choice, 1 open fix), nothing new",
        )

    def test_compare_compat_enforcement_and_strict(self):
        # Agreeing upstreams: bloodCompat must match both python and js, and no matches key.
        found_both = {"s": self._entry("S", "U", "U", bloodCompat=self._seen("U"))}
        ok_both = {"s": self._entry("S", "U", "U", bloodCompat=self._seen("U"), verdict="compat", why="safe default")}
        self.assertEqual(parity.compare(found_both, ok_both, strict=True), [])

        # Split upstreams: bloodCompat must match named upstream.
        found_split = {"s": self._entry("S", "P", "J", bloodCompat=self._seen("J"))}
        ok_split = {"s": self._entry("S", "P", "J", bloodCompat=self._seen("J"), verdict="compat", matches="js", why="safe default")}
        self.assertEqual(parity.compare(found_split, ok_split, strict=True), [])

        # Missing bloodCompat observation or recording fails.
        no_obs = {"s": self._entry("S", "U", "U")}
        self.assertTrue(any("requires bloodCompat" in p for p in parity.compare(no_obs, ok_both)))

        # Unchanged bloodCompat == default blood fails.
        same_as_default = {"s": self._entry("U", "U", "U", bloodCompat=self._seen("U"))}
        self.assertTrue(any("no longer differs" in p for p in parity.compare(same_as_default, ok_both)))
        fake_compat = {"s": self._entry("S", "U", "U", bloodCompat=self._seen("S"))}
        fake_rec = {"s": self._entry("S", "U", "U", bloodCompat=self._seen("S"), verdict="compat", why="bad")}
        problems = parity.compare(fake_compat, fake_rec)
        self.assertTrue(any("differ from default blood" in p for p in problems))
        self.assertTrue(any("does not match python and js" in p for p in problems))

        # Agreeing upstreams must not carry matches; split upstreams require valid matches.
        extra_matches = {"s": self._entry("S", "U", "U", bloodCompat=self._seen("U"), verdict="compat", matches="js", why="x")}
        self.assertTrue(any("must not carry matches" in p for p in parity.compare(found_both, extra_matches)))
        missing_matches = {"s": self._entry("S", "P", "J", bloodCompat=self._seen("J"), verdict="compat", why="x")}
        self.assertTrue(any("requires matches" in p for p in parity.compare(found_split, missing_matches)))

        # Non-compat rows must not carry bloodCompat.
        stale_compat = {"s": self._entry("S", "U", "U", bloodCompat=self._seen("U"), verdict="choice", why="x")}
        self.assertTrue(any("bloodCompat is only allowed" in p for p in parity.compare(no_obs, stale_compat)))

    def test_expected_for_scenarios_catches_missing_matching_row(self):
        recorded = {
            "status 400": self._entry("J", "P", "J", verdict="split", matches="js", why="js"),
            "status 404": self._entry("J", "P", "J", verdict="split", matches="js", why="js"),
            "429 once": self._entry("J", "P", "J", verdict="split", matches="js", why="js"),
        }
        expected = parity.expected_for_scenarios(recorded, ["status"])
        self.assertEqual(set(expected), {"status 400", "status 404"})
        # Omitting status 400 from observed results must fail comparison under --scenario status --strict.
        observed_missing = {"status 404": self._entry("J", "P", "J")}
        problems = parity.compare(observed_missing, expected, strict=True)
        self.assertTrue(any("status 400: in parity.json only" in p for p in problems), problems)

    def test_render_includes_matches_column_and_validates(self):
        recorded = {
            "same": self._entry("T", "T", "T"),
            "open": self._entry("B", "U", "U", verdict="choice", why="intentional"),
            "compat_both": self._entry("S", "U", "U", bloodCompat=self._seen("U"), verdict="compat", why="safe default"),
            "compat_js": self._entry("S", "P", "J", bloodCompat=self._seen("J"), verdict="compat", matches="js", why="safe default"),
            "split_js": self._entry("J", "P", "J", verdict="split", matches="js", why="js reason"),
            "split_py": self._entry("P", "P", "J", verdict="split", matches="python", why="py reason"),
        }
        rendered = parity_doc.render(recorded)
        self.assertIn("| Scenario | Matches | BLOOD | Python | JavaScript | Why |", rendered)
        self.assertIn("| Scenario | Compat matches | BLOOD (default) | BLOOD (compat) | Python | JavaScript | Why |", rendered)
        self.assertIn("| compat_both | Both |", rendered)
        self.assertIn("| compat_js | JavaScript |", rendered)
        self.assertIn("2 scenarios (1 JavaScript, 1 Python).", rendered)
        self.assertIn("| split_js | JavaScript |", rendered)
        self.assertIn("| split_py | Python |", rendered)
        self.assertIn("## Different on purpose\n\nBLOOD differs from at least one Crawlee, and there is a reason for it. 1 scenario.\n", rendered)
        self.assertIn("2 compat", parity.summary_line(recorded))

        bad = {"split_bad": self._entry("J", "P", "J", verdict="split", why="missing matches")}
        with self.assertRaises(ValueError):
            parity_doc.render(bad)

        bad_compat = {"compat_bad": self._entry("S", "U", "U", verdict="compat", why="missing bloodCompat")}
        with self.assertRaises(ValueError):
            parity_doc.render(bad_compat)

    def test_allowed_differences_fail_for_unlisted_gone_and_unexplained_rows(self):
        text = """# Title

## Scenarios

Of the 3 scenarios, 1 do the same as Crawlee for
JavaScript, and 2 don't.

| Scenario | Kind | Entry |
|---|---|---|
| one | Probable JS bug | Broken \\| thing |
| two | Extra | Safe default |

## Optimizations

## Probable JS bugs

| Area | JavaScript | Why |
|---|---|---|
| Broken \\| thing | does x | wrong by the standard |

## Much better idiomatic ways

## Extras

| Extra | Why |
|---|---|
| Safe default | protects data |

## Differences to fix
"""
        found = {name: self._entry(blood, "P", "J") for name, blood in (("one", "B"), ("two", "B"), ("three", "J"))}
        self.assertEqual(allowed.check(text, found), [])

        def problem(changed, seen=found, names=None):
            wrong = allowed.check(changed, seen, names)
            self.assertEqual(len(wrong), 1, wrong)
            return wrong[0]

        row = "| two | Extra | Safe default |\n"
        self.assertIn("two: differs from JavaScript, but isn't listed", problem(text.replace(row, "")))
        gone = {**found, "two": self._entry("J", "P", "J")}
        self.assertIn("two: listed, but does the same", problem(text, gone, names=found))
        self.assertIn("sentence", problem(text.replace(row, ""), gone))
        self.assertIn("no such scenario", problem(text.replace(row, row + "| four | Extra | Safe default |\n")))
        self.assertIn("listed twice", problem(text.replace(row, row + row)))
        self.assertIn("isn't one of", problem(text.replace("| two | Extra |", "| two | On purpose |")))
        self.assertIn("no entry 'Safe default' under", problem(text.replace("| two | Extra |", "| two | To fix |")))
        self.assertIn("needs a name and a reason", problem(text.replace("| protects data |", "|  |")))
        self.assertIn("is missing", problem(text.replace("## Optimizations\n", "")))
        # A run of some scenarios knows nothing about the others.
        some = {"one": found["one"]}
        self.assertEqual(allowed.check(text, some, names=found), [])

    def test_recorded_differences_from_javascript_are_all_allowed(self):
        document = Path("/allowed-differences.md")
        if not document.exists():
            document = Path(__file__).parents[1] / "docs" / "allowed-differences.md"
        recorded = json.loads(Path(__file__).with_name("parity.json").read_text())
        self.assertEqual(allowed.check(document.read_text(), recorded), [])

    def test_recorded_parity_json_is_internally_consistent(self):
        recorded = json.loads(Path(__file__).with_name("parity.json").read_text())
        observed = {
            name: {k: seen[k] for k in (*parity.CLIENTS, "bloodCompat") if k in seen}
            for name, seen in recorded.items()
        }
        self.assertEqual(parity.compare(observed, recorded, strict=False), [])


if __name__ == "__main__":
    unittest.main()
