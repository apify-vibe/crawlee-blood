"""Run one client at a time in a fresh process and verify all output."""
import hashlib
import json
import math
import os
import platform
import re
import signal
import statistics
import subprocess
import sys
import sysconfig
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from fixture import SEED, SERVER_WORKERS, Site, serve

CLIENTS = {
    "CheerioCrawler": ["node", "/bench/js/crawl.mjs"],
    "BeautifulSoupCrawler": ["/venv/bin/python", "/bench/python/crawl.py"],
    "BLOOD HttpCrawler": ["/tmp/blood/client"],
    "Rust HtmlCrawler": ["/bench/rust/crawl"],
}
# What a full report and `compare` both expect.
REPEATS = 5
DELAY_MS = 2
SIZES = {0: (1, 10, 100, 1000, 10000), DELAY_MS: (1000,)}
GATED_SIZES = (1000, 10000)
# The exit status of a valid comparison that BLOOD fails.
SLOWER = 3
METRICS = ("pages_per_s", "wall_s", "peak_rss_mib", "cpu_s", "install_mib", "total_mib", "first_page_ms")


def fixture_sha256(pages):
    """Hash the sorted paths and bodies, prefixing each byte string with its length."""
    digest = hashlib.sha256()
    for path, body in sorted(pages.items()):
        for field in (path.encode("utf-8"), body):
            digest.update(len(field).to_bytes(8, "big"))
            digest.update(field)
    return digest.hexdigest()


def size_mib(path, exclude=None):
    root = Path(path)
    if root.is_file():
        return root.stat().st_size / 2**20
    if not root.is_dir():
        raise FileNotFoundError(root)
    return sum(f.stat().st_size for f in root.rglob("*")
               if exclude not in f.parents and not f.is_symlink() and f.is_file() and f.suffix != ".pyc") / 2**20


def client_sizes():
    """Package or native binary alone, then the whole client including its runtime."""
    js = size_mib("/bench/js/node_modules")
    py = size_mib("/venv/lib/python3.13/site-packages")
    blood = size_mib("/tmp/blood/client")
    rust = size_mib("/bench/rust/crawl")
    libpython = Path(sysconfig.get_config_var("LIBDIR")) / sysconfig.get_config_var("LDLIBRARY")
    stdlib = size_mib(sysconfig.get_path("stdlib"), exclude=Path(sysconfig.get_path("purelib")))
    return {
        "CheerioCrawler": (js, js + size_mib("/usr/local/bin/node") + size_mib("/bench/js/crawl.mjs")),
        "BeautifulSoupCrawler": (py, py + size_mib("/venv/bin/python") + size_mib(libpython)
                                  + stdlib + size_mib("/bench/python/crawl.py")),
        "BLOOD HttpCrawler": (blood, blood),
        "Rust HtmlCrawler": (rust, rust),
    }


def invoke(*args):
    return subprocess.check_output(args, text=True).strip()


def metadata():
    return {
        "platform": platform.platform(),
        "arch": platform.machine(),
        "logical_cpus": os.cpu_count(),
        "cpu_max": Path("/sys/fs/cgroup/cpu.max").read_text().strip(),
        "memory_max": Path("/sys/fs/cgroup/memory.max").read_text().strip(),
        "node": invoke("node", "--version"),
        "python": platform.python_version(),
        "blood": Path("/tmp/blood/compiler.txt").read_text().strip(),
        "blood_binary_bytes": Path("/tmp/blood/client").stat().st_size,
        "rustc": Path("/bench/rust/compiler").read_text().strip(),
        "rust_binary_bytes": Path("/bench/rust/crawl").stat().st_size,
        "crawlee_rs": Path("/bench/rust/revision").read_text().strip(),
        "crawlee_js": json.loads(Path("/bench/js/node_modules/@crawlee/cheerio/package.json").read_text())["version"],
        "crawlee_python": invoke("/venv/bin/python", "-c", "from importlib.metadata import version;print(version('crawlee'))"),
    }


def measure(command, output):
    with tempfile.TemporaryDirectory() as work:
        metrics = Path(work) / "metrics"
        # UTC bounds help detect competing jobs. Only the meter times the client.
        started_utc = datetime.now(timezone.utc).isoformat()
        with subprocess.Popen(["/tmp/blood/meter", metrics, *command], cwd=work, stdout=output,
                              env={**os.environ, "HOME": work}, start_new_session=True) as child:
            try:
                status = child.wait(timeout=900)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                raise TimeoutError(f"{command[0]} exceeded 900 seconds") from None
            if status:
                raise RuntimeError(f"{command[0]} exited {status}")
        ended_utc = datetime.now(timezone.utc).isoformat()
        wall, cpu, rss, start_ns = metrics.read_text().split()
        return dict(started_utc=started_utc, ended_utc=ended_utc,
                    start_ns=int(start_ns), wall_s=float(wall), cpu_s=float(cpu), peak_rss_mib=int(rss) / 1024)


def check_meter():
    # A tiny process should not inherit the size of the in-memory fixture.
    padding = bytearray(32 * 2**20)
    sample = measure(["true"], subprocess.DEVNULL)
    if sample["peak_rss_mib"] >= len(padding) / 2**20:
        raise RuntimeError("client peak RSS includes fixture memory")
    try:
        measure(["false"], subprocess.DEVNULL)
    except RuntimeError as error:
        if str(error) == "false exited 1":
            return
        raise
    raise RuntimeError("meter ignored a failed client")


def run_client(command, origin, site, sizes):
    site.reset()
    with tempfile.TemporaryFile(mode="w+t") as output:
        # The parent runs the shop and waits for the meter. Child CPU is separate.
        started = time.process_time()
        sample = measure([*command, origin + "/p/0", str(site.concurrency)], output)
        sample["harness_cpu_s"] = time.process_time() - started
        output.seek(0)
        site.validate(origin, output)
    # Both clocks are Linux CLOCK_MONOTONIC. Some clients buffer all output until exit.
    start_ns = sample.pop("start_ns")
    if site.first_page_ns is None or not 0 < site.first_page_ns - start_ns <= sample["wall_s"] * 1e9:
        raise ValueError("first page missing or outside the measured crawl")
    return dict(pages_per_s=len(site.pages) / sample["wall_s"], install_mib=sizes[0], total_mib=sizes[1],
                first_page_ms=(site.first_page_ns - start_ns) / 1e6,
                peak_requests=site.peak, **sample)


def http_example():
    """Show a small crawl and verify that the example followed the links."""
    site = Site(5)
    with serve(site) as origin:
        output = subprocess.check_output(
            [*CLIENTS["BLOOD HttpCrawler"], origin + "/p/0", "1"],
            text=True, timeout=60,
        )
        site.validate(origin, output.splitlines())
    print(output, end="")
    print("HTTP example passed (5 products, one GET per page)", flush=True)


def summarize(runs):
    summary = {}
    for key in METRICS:
        values = [r[key] for r in runs]
        summary[key] = dict(median=statistics.median(values), min=min(values), max=max(values))
    return summary


def benchmark(revision, concurrency, smoke, delayed=False):
    response_delay_ms = DELAY_MS if delayed else 0
    sizes, repeats = SIZES[response_delay_ms], REPEATS
    if smoke:
        sizes, repeats = [31], 1
    check_meter()
    machine = metadata()
    installs = client_sizes()
    report = dict(revision=revision, started_utc=datetime.now(timezone.utc).isoformat(),
                  machine=machine, seed=SEED, concurrency=concurrency,
                  fixture="daypack-v2", threaded=True, server_workers=SERVER_WORKERS,
                  response_delay_ms=response_delay_ms, repetitions=repeats, results=[])
    for size in sizes:
        site = Site(size, concurrency=concurrency, response_delay_ms=response_delay_ms)
        digest = fixture_sha256(site.pages)
        lengths = [len(body) for body in site.pages.values()]
        html_bytes = dict(min=min(lengths), max=max(lengths), total=sum(lengths))
        samples = {name: [] for name in CLIENTS}
        with serve(site) as origin:
            for i in range(repeats):
                order = list(CLIENTS)
                for name in order[i % len(order):] + order[:i % len(order)]:
                    print(f"{size} page{'s' if size != 1 else ''}, run {i + 1}/{repeats}, {name}", file=sys.stderr)
                    result = run_client(CLIENTS[name], origin, site, installs[name])
                    samples[name].append(result)
                    print(f"verified {size} row{'s' if size != 1 else ''}, {result['pages_per_s']:.2f} pages/s, "
                          f"peak {result['peak_requests']} request{'s' if result['peak_requests'] != 1 else ''}",
                          file=sys.stderr)
        for name, runs in samples.items():
            report["results"].append(dict(client=name, pages=size, html_bytes=html_bytes,
                                          fixture_sha256=digest, runs=runs, summary=summarize(runs)))
    return report


def markdown(report):
    print(f"# Crawlee benchmark at `{report['revision']}`\n")
    print(f"{report['repetitions']} run(s) per cell at concurrency {report['concurrency']}. "
          "Values show the median followed by the minimum and maximum.\n")
    if report.get("threaded"):
        if report.get("response_delay_ms"):
            print(f"The shop waited {report['response_delay_ms']} ms before sending headers "
                  "for each product page. Concurrent requests could wait in parallel.\n")
        if "server_workers" in report:
            print(f"The shop reused a pool of up to {report['server_workers']} threads. "
                  "CPU in the table covers the client only.\n")
        if "fixture" in report:
            print(f"Fixture `{report['fixture']}` uses nested HTML, scripts, comments, "
                  "character references, and malformed tags.\n")
        if report["concurrency"] == 4:
            print("Threaded loopback shop. On multi-page crawls the server waited for all four "
                  "requests for the first group of related products before replying.\n")
        else:
            print("Threaded loopback shop. Each client requested one page at a time.\n")
        for size in sorted({row["pages"] for row in report["results"]}):
            rows = [row for row in report["results"] if row["pages"] == size]
            lengths = rows[0]["html_bytes"]
            peaks = {run["peak_requests"] for row in rows for run in row["runs"]}
            expected_peak = min(size, report["concurrency"])
            if peaks != {expected_peak}:
                raise ValueError(f"unexpected request peaks: {peaks}")
            peak = ("Every run peaked at one request in flight." if expected_peak == 1
                    else f"Every run reached {report['concurrency']} simultaneous requests.")
            unit = "page" if size == 1 else "pages"
            print(f"- {size:,} {unit}, {lengths['min']:,}–{lengths['max']:,} bytes each. {peak}")
            if "fixture_sha256" in rows[0]:
                print(f"  Fixture SHA-256 `{rows[0]['fixture_sha256']}`")
        print()
    print("| Pages | Client | Pages/s | Wall s | Peak RSS MiB | CPU s | Install MiB | Total MiB | First page ms |")
    print("|---:|:---|---:|---:|---:|---:|---:|---:|---:|")
    for row in report["results"]:
        cells = []
        for key in METRICS:
            if key not in row["summary"]:  # Reports saved before total size and first page timing.
                cells.append("n/a")
                continue
            s = row["summary"][key]
            digits = 5 if row["pages"] < 1000 and key in ("wall_s", "cpu_s") else 2
            cells.append(f"{s['median']:.{digits}f} ({s['min']:.{digits}f}–{s['max']:.{digits}f})")
        print("|", row["pages"], "|", row["client"], "|", " | ".join(cells), "|")
    print("\nMachine and runtimes\n")
    for key, value in report["machine"].items():
        print(f"- {key.replace('_', ' ')} `{value}`")


def read_reports(text):
    """The JSON documents in a text, one after the other."""
    reports, at = [], 0
    while text := text[at:].lstrip():
        report, at = json.JSONDecoder().raw_decode(text)
        reports.append(report)
    return reports


def compare(revision, reports):
    """Median times at one and at four requests, for each workload and client.

    Takes the four reports of `bench/run.sh --final` and refuses any that don't belong together
    or aren't from the given commit.
    """
    found = {(report["response_delay_ms"], report["concurrency"]): report for report in reports}
    expected = {(delay, concurrency) for delay in SIZES for concurrency in (1, 4)}
    if len(reports) != len(expected) or set(found) != expected:
        raise ValueError("expected one report at one and one at four requests, both with and without the delay")
    if any(report["revision"] != revision for report in reports):
        raise ValueError(f"expected only reports of {revision}")
    for key in ("seed", "fixture", "server_workers"):
        if len({report[key] for report in reports}) != 1:
            raise ValueError(f"the reports differ in {key}")
    # Only BLOOD's program isn't the same at both limits.
    machines = [{**report["machine"], "blood_binary_bytes": None} for report in reports]
    if any(machine != machines[0] for machine in machines):
        raise ValueError("the reports come from different machines or versions")
    machine = machines[0]
    if not (re.fullmatch(r"[0-9a-f]{40}", machine.get("crawlee_rs", ""))
            and machine.get("rustc", "").startswith("rustc ") and machine.get("rust_binary_bytes", 0) > 0):
        raise ValueError("expected the Crawlee Rust commit, compiler and binary size")
    rows = []
    for delay, sizes in SIZES.items():
        workload = {(pages, client) for pages in sizes for client in CLIENTS}
        cells = []
        for concurrency in (1, 4):
            results = found[delay, concurrency]["results"]
            cell = {(row["pages"], row["client"]): row for row in results}
            # The count finds a second row for the same workload, which would replace the first.
            if len(results) != len(workload) or set(cell) != workload:
                raise ValueError("expected exactly one row per page count and client")
            cells.append(cell)
        for pages in sizes:
            for client in CLIENTS:
                pair = [cell[pages, client] for cell in cells]
                if any(len(row["runs"]) != REPEATS for row in pair):
                    raise ValueError(f"expected {REPEATS} runs per client and workload")
                # No comparison with NaN is true, so a loss would pass.
                if any(not (math.isfinite(run[key]) and run[key] > 0)
                       for row in pair for run in row["runs"] for key in ("wall_s", "cpu_s")):
                    raise ValueError("expected only positive, finite times")
                if pair[0]["fixture_sha256"] != pair[1]["fixture_sha256"]:
                    raise ValueError("the pages differ between the two limits")
                # From the samples, not from the summary in the file.
                wall, cpu = ([statistics.median(run[key] for run in row["runs"]) for row in pair]
                             for key in ("wall_s", "cpu_s"))
                rows.append(dict(pages=pages, delay=delay, client=client, wall=wall, cpu=cpu))
    return rows


def slower_workloads(rows):
    return [f"{row['pages']:,} pages{' with the delay' if row['delay'] else ''}" for row in rows
            if row["pages"] in GATED_SIZES and row["client"] == "BLOOD HttpCrawler"
            and row["wall"][1] > row["wall"][0]]


def final_summary(revision, reports, image_bytes):
    """Only export complete comparisons. Recalculate each median from the five samples."""
    rows = compare(revision, reports)
    if image_bytes <= 0:
        raise ValueError("expected a positive runner image size")
    results = []
    for report in reports:
        for row in report["results"]:
            runs = row["runs"]
            if any(not all(math.isfinite(run[k]) and run[k] > 0 for k in METRICS)
                   or run["first_page_ms"] > 1000 * run["wall_s"] or run["total_mib"] < run["install_mib"]
                   for run in runs):
                raise ValueError("invalid client metrics")
            medians = {k: v["median"] for k, v in summarize(runs).items()}
            results.append(dict(client=row["client"], pages=row["pages"], concurrency=report["concurrency"],
                                response_delay_ms=report["response_delay_ms"], fixture_sha256=row["fixture_sha256"],
                                **medians))
    # BLOOD builds a different binary at each limit. Its sizes are already in the rows.
    machine = reports[0]["machine"].copy()
    del machine["blood_binary_bytes"]
    return dict(revision=revision, fixture=reports[0]["fixture"], repetitions=REPEATS, machine=machine,
                runner_image_bytes=image_bytes, blood_timing_passed=not slower_workloads(rows), medians=results)


def compare_markdown(revision, rows):
    """Report all sizes. Only the two large sizes can fail the BLOOD timing check."""
    slower = slower_workloads(rows)
    print(f"# One and four requests at `{revision}`\n")
    if slower:
        print(f"**FAILED. Four requests took BLOOD longer than one** on {', '.join(slower)}.\n")
    else:
        print("Passed. Four requests took BLOOD no longer than one on the checked workloads.\n")
    print("The BLOOD timing check covers 1,000 and 10,000 pages, including the delayed "
          "1,000-page crawl. Smaller sizes are for reference only.\n")
    print(f"Medians of {REPEATS} verified runs, in seconds. CPU time covers the client only.\n")
    print("| Pages | Delay (ms) | Client | Wall at one | Wall at four | Change | CPU at one | CPU at four |")
    print("|---:|---:|:---|---:|---:|---:|---:|---:|")
    for row in rows:
        (one, four), cpu = row["wall"], row["cpu"]
        digits = 5 if row["pages"] < 1000 else 3
        print(f"| {row['pages']} | {row['delay']} | {row['client']} | {one:.{digits}f} | {four:.{digits}f} "
              f"| {(four / one - 1) * 100:+.1f}% | {cpu[0]:.{digits}f} | {cpu[1]:.{digits}f} |")
    return SLOWER if slower else 0


if __name__ == "__main__":
    if sys.argv[1] == "--compare":
        sys.exit(compare_markdown(sys.argv[2], compare(sys.argv[2], read_reports(sys.stdin.read()))))
    elif sys.argv[1] == "--summary":
        print(json.dumps(final_summary(sys.argv[2], read_reports(sys.stdin.read()), int(sys.argv[3])),
                         indent=2, allow_nan=False))
    elif sys.argv[1] == "--markdown":
        markdown(json.load(sys.stdin))
    elif "--example" in sys.argv:
        http_example()
    else:
        concurrency = int(sys.argv[2])
        if "--smoke" in sys.argv and concurrency == 1:
            http_example()
        results = benchmark(sys.argv[1], concurrency, "--smoke" in sys.argv, delayed="--delayed" in sys.argv)
        if "--smoke" in sys.argv:
            markdown(results)
        else:
            print(json.dumps(results, indent=2, allow_nan=False))
