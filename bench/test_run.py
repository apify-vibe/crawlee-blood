"""Run bench/run.sh with a pretend container engine and Git, so that no test needs a measurement."""
import copy
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from fixture import Site, serve
from measure import (CLIENTS, REPEATS, SIZES, SLOWER, compare, compare_markdown, final_summary,
                     markdown, read_reports, size_mib, summarize)

REVISION = "a" * 40
BLOOD = "BLOOD HttpCrawler"
RUST = "Rust HtmlCrawler"


def report(delay, concurrency, blood_wall=1.0, revision=REVISION):
    """A full report in which every client takes one second, except BLOOD."""
    return dict(
        revision=revision, seed=1, fixture="test", server_workers=16, concurrency=concurrency,
        response_delay_ms=delay, repetitions=REPEATS,
        machine=dict(cpus=4, blood_binary_bytes=concurrency, crawlee_rs="c" * 40,
                     rustc="rustc 1.90.0", rust_binary_bytes=2**20),
        results=[
            dict(client=client, pages=pages, fixture_sha256=f"digest {pages}",
                 runs=[dict(wall_s=blood_wall if client == BLOOD else 1.0, cpu_s=0.5, pages_per_s=pages,
                            peak_rss_mib=10, install_mib=1, total_mib=2, first_page_ms=10)] * REPEATS)
            for pages in SIZES[delay] for client in CLIENTS
        ])


def reports(at_four=0.9):
    return [report(delay, concurrency, at_four if concurrency == 4 else 1.0)
            for delay in SIZES for concurrency in (1, 4)]


BAD_TIMES = (float("nan"), float("inf"), 0, -1.0)


def twice(made):
    """The rows of BLOOD at one request once more, in the report at four."""
    made[1]["results"] += [row for row in made[0]["results"] if row["client"] == BLOOD]
    return made


def timed(made, key, value):
    """One sample of BLOOD at four requests with another time."""
    row = next(row for row in made[1]["results"] if row["client"] == BLOOD)
    row["runs"] = [{**row["runs"][0], key: value}, *row["runs"][1:]]
    return made


def verdict(rows):
    with redirect_stdout(io.StringIO()) as printed:
        status = compare_markdown(REVISION, rows)
    return status, printed.getvalue()


class RustClientTests(unittest.TestCase):
    def test_handler_failure_exits_without_retrying(self):
        site = Site(1)
        site.pages["/p/0"] = b"<h1>Missing price</h1>"
        with serve(site) as origin:
            done = subprocess.run([*CLIENTS[RUST], origin + "/p/0", "1"], capture_output=True, timeout=30)
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(site.hits, {"/p/0": 1})
        self.assertFalse(done.stdout)

    def test_same_hostname_and_first_matches(self):
        site = Site(1)
        with serve(site) as origin:
            other = origin.replace("127.0.0.1", "localhost")
            site.pages["/p/0"] += (
                f'<h1>Second title</h1><span class="price">0</span><a href="{other}/other">skip</a>'
            ).encode()
            rows = subprocess.check_output([*CLIENTS[RUST], origin + "/p/0", "1"], text=True, timeout=30)
        site.validate(origin, rows.splitlines())


class CompareTests(unittest.TestCase):
    def test_runtime_size_excludes_global_packages_bytecode_and_duplicate_links(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            packages = root / "site-packages"
            packages.mkdir()
            (packages / "package.py").write_bytes(b"global")
            (root / "module.py").write_bytes(b"abcd")
            (root / "module.pyc").write_bytes(b"compiled")
            link = root / "link"
            link.symlink_to(root / "module.py")
            self.assertEqual(size_mib(root, exclude=packages), 4 / 2**20)
            self.assertEqual(size_mib(link), 4 / 2**20)

    def test_summary_recomputes_medians_and_rejects_bad_samples(self):
        made = reports()
        row = made[0]["results"][0]
        row["summary"] = {"first_page_ms": {"median": 99}}
        row["runs"][0] = dict(row["runs"][0], first_page_ms=800)
        out = final_summary(REVISION, made, 1234)
        self.assertEqual(out["medians"][0]["first_page_ms"], 10)
        for key, value in (("first_page_ms", 1001), ("total_mib", 0.1), ("peak_rss_mib", float("nan"))):
            with self.assertRaises(ValueError):
                final_summary(REVISION, timed(reports(), key, value), 1234)

    def test_limit_four_report_expects_one_request_for_a_single_page_only(self):
        made = report(0, 4)
        made["threaded"] = True
        for row in made["results"]:
            row["html_bytes"] = dict(min=100, max=200)
            for run in row["runs"]:
                run.update(peak_requests=1 if row["pages"] == 1 else 4, pages_per_s=1,
                           peak_rss_mib=1, install_mib=1, cpu_s=0.00012)
            row["summary"] = summarize(row["runs"])
        with redirect_stdout(io.StringIO()) as printed:
            markdown(made)
        self.assertIn("1 page, 100–200 bytes each. Every run peaked at one request", printed.getvalue())
        self.assertIn("0.00012", printed.getvalue())
        for pages, wrong_peak in ((1, 4), (10, 1)):
            broken = copy.deepcopy(made)
            row = next(r for r in broken["results"] if r["pages"] == pages)
            row["runs"][0]["peak_requests"] = wrong_peak
            with redirect_stdout(io.StringIO()), self.assertRaisesRegex(ValueError, "unexpected request peaks"):
                markdown(broken)

    def test_includes_rust_in_every_workload_without_changing_the_blood_gate(self):
        made = reports()
        for report_at_four in made[1::2]:
            for row in report_at_four["results"]:
                if row["client"] == RUST:
                    row["runs"] = [dict(wall_s=2.0, cpu_s=1.5)] * REPEATS
        rows = compare(REVISION, made)
        rust = [row for row in rows if row["client"] == RUST]
        self.assertEqual(rust, [
            dict(pages=pages, delay=delay, client=RUST, wall=[1.0, 2.0], cpu=[0.5, 1.5])
            for delay, sizes in SIZES.items() for pages in sizes
        ])
        self.assertEqual(verdict(rows)[0], 0)

    def test_requires_rust_build_details_even_if_missing_from_every_report(self):
        for key in ("crawlee_rs", "rustc", "rust_binary_bytes"):
            made = reports()
            for one in made:
                del one["machine"][key]
            with self.assertRaisesRegex(ValueError, "Crawlee Rust"):
                compare(REVISION, made)

    def test_passes_if_four_requests_take_no_longer(self):
        for at_four in (0.9, 1.0):
            status, text = verdict(compare(REVISION, reports(at_four)))
            self.assertEqual(status, 0)
            self.assertIn("Passed.", text)

    def test_reports_small_sizes_for_every_client_without_gating_them(self):
        self.assertEqual(SIZES, {0: (1, 10, 100, 1000, 10000), 2: (1000,)})
        rows = compare(REVISION, reports())
        small = [row for row in rows if row["pages"] < 1000]
        self.assertEqual(len(small), 3 * 4)
        for row in small:
            row["wall"] = [1.0, 2.0]
        status, text = verdict(rows)
        self.assertEqual(status, 0)
        self.assertIn("Smaller sizes are for reference only", text)
        for row in small:
            self.assertIn(f"| {row['pages']} | 0 | {row['client']} |", text)
        self.assertEqual(text.count("+100.0%"), len(small))

    def test_fails_only_on_slower_large_blood_workloads(self):
        for pages, delay in ((1000, 0), (10000, 0), (1000, 2)):
            rows = compare(REVISION, reports())
            row, = [r for r in rows if (r["client"], r["pages"], r["delay"]) == (BLOOD, pages, delay)]
            row["wall"] = [1.0, 1.001]
            name = f"{pages:,} pages{' with the delay' if delay else ''}."
            status, text = verdict(rows)
            self.assertEqual(status, SLOWER)
            self.assertIn(f"longer than one** on {name}", text)
        others = compare(REVISION, reports())
        for row in others:
            if row["client"] != BLOOD:
                row["wall"] = [1.0, 2.0]
        self.assertEqual(verdict(others)[0], 0)

    def test_takes_the_median_of_the_samples(self):
        late = reports(1.1)
        for made in late:
            for row in made["results"]:
                # A wrong summary in the file doesn't help.
                row["summary"] = dict(wall_s=dict(median=0.1))
        self.assertEqual(verdict(compare(REVISION, late))[0], SLOWER)
        outlier = reports()
        outlier[1]["results"][0]["runs"] = [dict(wall_s=wall, cpu_s=0.5) for wall in (0.9, 9, 0.9, 9, 0.9)]
        self.assertEqual(compare(REVISION, outlier)[0]["wall"], [1.0, 0.9])

    def test_refuses_reports_that_do_not_belong_together(self):
        def change(path, value):
            made = copy.deepcopy(reports())
            part = made[3]
            for key in path[:-1]:
                part = part[key]
            part[path[-1]] = value
            return made

        for broken in (
            [], reports()[:3], reports() + reports()[:1], reports()[:3] + reports()[:1],
            change(["revision"], "b" * 40), change(["fixture"], "other"), change(["machine", "cpus"], 8),
            change(["machine", "crawlee_rs"], "d" * 40),
            change(["results"], []), change(["results", 0, "runs"], [dict(wall_s=1.0, cpu_s=0.5)]),
            change(["results", 0, "fixture_sha256"], "other"),
            [report(delay, concurrency, revision="b" * 40) for delay in SIZES for concurrency in (1, 4)],
            twice(reports()), *(timed(reports(), key, value) for key in ("wall_s", "cpu_s") for value in BAD_TIMES),
        ):
            with self.assertRaises(ValueError):
                compare(REVISION, broken)

    def test_reads_documents_one_after_the_other(self):
        text = "\n".join(json.dumps(made, indent=2) for made in reports())
        self.assertEqual(read_reports(text + "\n"), reports())
        self.assertEqual(read_reports(" \n"), [])


GIT = """#!/bin/sh
case "$1" in
    rev-parse) cat "$STATE/head" ;;
    status) cat "$STATE/changes" ;;
esac
"""
# Builds name an image. A measurement prints the next report. Everything else is the real script.
ENGINE = f"""#!{sys.executable}
import os, subprocess, sys
from pathlib import Path
state = Path(os.environ["STATE"])
args = sys.argv[1:]
if args[0] == "build":
    print("image")
elif args[:2] == ["image", "inspect"]:
    print(123456789)
elif "--compare" in args or "--summary" in args:
    compare = args[args.index("--compare" if "--compare" in args else "--summary"):]
    sys.exit(subprocess.run([sys.executable, "/bench/measure.py", *compare]).returncode)
elif "--markdown" in args:
    sys.stdin.read()
    print("# Report")
elif "benchmark" in args:
    sys.stdin.read()
    with open(state / "calls", "a") as calls:
        print(*args[args.index("benchmark") + 1:], file=calls)
    count = len((state / "calls").read_text().splitlines())
    if os.environ.get("CHANGE_AT") == str(count):
        (state / os.environ["CHANGE"]).write_text("changed\\n")
    if os.environ.get("FAKE_AT") == str(count):
        # The checkout is the working directory. BLOOD looks faster at four requests in the saved report.
        saved, = Path("bench/results").glob("*-c4.json")
        saved.write_text(saved.read_text().replace("1.01", "0.91"))
    print((state / f"report{{count}}").read_text())
"""


class FinalRunTests(unittest.TestCase):
    def final(self, made, changes="", **env):
        """Runs bench/run.sh --final. Returns the process, the calls and the saved files by name."""
        with tempfile.TemporaryDirectory() as work:
            root, state, tools = (Path(work) / name for name in ("checkout", "state", "tools"))
            for folder in (root / "bench", state, tools):
                folder.mkdir(parents=True)
            shutil.copy("/bench/run.sh", root / "bench")
            for name, text in (("git", GIT), ("engine", ENGINE)):
                (tools / name).write_text(text)
                (tools / name).chmod(0o755)
            (state / "head").write_text(REVISION + "\n")
            (state / "changes").write_text(changes)
            (state / "calls").touch()
            for number, one in enumerate(made, 1):
                (state / f"report{number}").write_text(json.dumps(one))
            done = subprocess.run(
                ["bash", root / "bench/run.sh", "--final"], capture_output=True, text=True, timeout=60,
                env={**os.environ, "PATH": f"{tools}:{os.environ['PATH']}", "STATE": str(state),
                     "CONTAINER_ENGINE": str(tools / "engine"), **env})
            results = root / "bench/results"
            saved = {path.name: path.read_text() for path in results.iterdir()} if results.exists() else {}
            return done, (state / "calls").read_text().splitlines(), saved

    def test_measures_all_four_and_saves_the_verdict_with_the_commit(self):
        done, calls, saved = self.final(reports())
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(calls, [f"{REVISION} 1", f"{REVISION} 4", f"{REVISION} 1 --delayed", f"{REVISION} 4 --delayed"])
        self.assertTrue(all(REVISION[:12] in name for name in saved))
        for setting in ("c1", "c4", "c1-delayed", "c4-delayed"):
            self.assertEqual(len([name for name in saved if name.endswith(f"-{setting}.json")]), 1)
        final = [text for name, text in saved.items() if name.endswith(".final.md")]
        self.assertEqual(len(final), 1)
        self.assertIn(f"at `{REVISION}`", final[0])
        self.assertIn("Passed.", final[0])
        summary, = [json.loads(text) for name, text in saved.items() if name.endswith(".final.json")]
        self.assertEqual(summary["revision"], REVISION)
        self.assertTrue(summary["blood_timing_passed"])
        self.assertEqual(summary["runner_image_bytes"], 123456789)
        self.assertEqual(len(summary["medians"]), 48)
        self.assertEqual({(r["pages"], r["response_delay_ms"], r["concurrency"], r["client"])
                          for r in summary["medians"]},
                         {(p, d, c, name) for d, sizes in SIZES.items() for p in sizes
                          for c in (1, 4) for name in CLIENTS})
        for client in CLIENTS:
            self.assertEqual(final[0].count(f"| {client} |"), 6)
        self.assertFalse([name for name in saved if name.endswith(".partial")])

    def test_a_slower_blood_fails_loudly_and_keeps_the_results(self):
        done, calls, saved = self.final(reports(1.01))
        self.assertEqual(done.returncode, 1)
        self.assertIn("FAILED: four requests took BLOOD longer than one.", done.stderr)
        self.assertEqual(len(calls), 4)
        self.assertEqual(len([text for name, text in saved.items() if name.endswith(".final.md") and "FAILED" in text]), 1)
        summary, = [json.loads(text) for name, text in saved.items() if name.endswith(".final.json")]
        self.assertFalse(summary["blood_timing_passed"])

    def test_a_changed_checkout_measures_nothing(self):
        done, calls, saved = self.final(reports(), changes=" M crawlee/crawler.blood\n")
        self.assertEqual((done.returncode, calls, saved), (1, [], {}))
        self.assertIn(f"isn't exactly {REVISION}", done.stderr)

    def test_a_change_during_a_measurement_ends_the_run(self):
        for change in ("changes", "head"):
            done, calls, saved = self.final(reports(), CHANGE=change, CHANGE_AT="2")
            self.assertEqual((done.returncode, len(calls)), (1, 2))
            self.assertFalse([name for name in saved if name.endswith(".final.md")])

    def test_a_saved_report_that_changes_is_no_verdict(self):
        for at in ("3", "4"):
            done, calls, saved = self.final(reports(1.01), FAKE_AT=at)
            self.assertEqual((done.returncode, len(calls)), (1, 4))
            self.assertIn("-c4.json isn't what was measured", done.stderr)
            self.assertFalse([name for name in saved if ".final." in name])

    def test_a_comparison_that_is_not_possible_is_no_verdict(self):
        mixed = reports()
        mixed[2] = report(2, 1, revision="b" * 40)
        missing = reports()
        missing[3]["results"] = [row for row in missing[3]["results"] if row["client"] != RUST]
        other = [report(delay, concurrency, revision="b" * 40) for delay in SIZES for concurrency in (1, 4)]
        for made, reason in (
            (mixed, "only reports of"), (other, "only reports of"), (twice(reports(1.01)), "exactly one row"),
            (missing, "exactly one row"),
            *((timed(reports(1.01), "wall_s", value), "positive, finite") for value in BAD_TIMES),
        ):
            done, _, saved = self.final(made)
            self.assertEqual(done.returncode, 1)
            self.assertIn(reason, done.stderr)
            self.assertFalse([name for name in saved if ".final.md" in name])


if __name__ == "__main__":
    unittest.main()
