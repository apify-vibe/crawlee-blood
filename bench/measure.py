"""Run one client at a time in a fresh process and verify all output."""
import hashlib
import json
import os
import platform
import signal
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from fixture import SEED, SERVER_WORKERS, Site, serve

CLIENTS = {
    "CheerioCrawler": ["node", "/bench/js/crawl.mjs"],
    "BeautifulSoupCrawler": ["/venv/bin/python", "/bench/python/crawl.py"],
    "BLOOD HttpCrawler": ["/tmp/blood/client"],
}
METRICS = ("pages_per_s", "wall_s", "peak_rss_mib", "cpu_s", "install_mib")


def fixture_sha256(pages):
    """Hash the sorted paths and bodies, prefixing each byte string with its length."""
    digest = hashlib.sha256()
    for path, body in sorted(pages.items()):
        for field in (path.encode("utf-8"), body):
            digest.update(len(field).to_bytes(8, "big"))
            digest.update(field)
    return digest.hexdigest()


def size_mib(path):
    return sum(f.stat().st_size for f in Path(path).rglob("*")
               if f.is_file() and not f.is_symlink() and f.suffix != ".pyc") / 2**20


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
        wall, cpu, rss = metrics.read_text().split()
        return dict(started_utc=started_utc, ended_utc=ended_utc,
                    wall_s=float(wall), cpu_s=float(cpu), peak_rss_mib=int(rss) / 1024)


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


def run_client(command, origin, site, install):
    site.reset()
    with tempfile.TemporaryFile(mode="w+t") as output:
        # The parent runs the shop and waits for the meter. Child CPU is separate.
        started = time.process_time()
        sample = measure([*command, origin + "/p/0", str(site.concurrency)], output)
        sample["harness_cpu_s"] = time.process_time() - started
        output.seek(0)
        site.validate(origin, output)
    return dict(pages_per_s=len(site.pages) / sample["wall_s"], install_mib=install,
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
    sizes, repeats = ([1000], 5) if delayed else ([1000, 10000], 5)
    if smoke:
        sizes, repeats = [31], 1
    response_delay_ms = 2 if delayed else 0
    check_meter()
    machine = metadata()
    installs = {
        "CheerioCrawler": size_mib("/bench/js/node_modules"),
        "BeautifulSoupCrawler": size_mib("/venv/lib/python3.13/site-packages"),
        "BLOOD HttpCrawler": machine["blood_binary_bytes"] / 2**20,
    }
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
                    print(f"{size} pages, run {i + 1}/{repeats}, {name}", file=sys.stderr)
                    result = run_client(CLIENTS[name], origin, site, installs[name])
                    samples[name].append(result)
                    print(f"verified {size} rows, {result['pages_per_s']:.2f} pages/s, "
                          f"peak {result['peak_requests']} requests", file=sys.stderr)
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
            print("Threaded loopback shop. The server waited for all four requests for the first "
                  "group of related products before replying.\n")
        else:
            print("Threaded loopback shop. Each client requested one page at a time.\n")
        for size in sorted({row["pages"] for row in report["results"]}):
            rows = [row for row in report["results"] if row["pages"] == size]
            lengths = rows[0]["html_bytes"]
            peaks = {run["peak_requests"] for row in rows for run in row["runs"]}
            if peaks != {report["concurrency"]}:
                raise ValueError(f"unexpected request peaks: {peaks}")
            peak = ("Every run peaked at one request in flight." if report["concurrency"] == 1
                    else f"Every run reached {report['concurrency']} simultaneous requests.")
            print(f"- {size:,} pages, {lengths['min']:,}–{lengths['max']:,} bytes each. {peak}")
            if "fixture_sha256" in rows[0]:
                print(f"  Fixture SHA-256 `{rows[0]['fixture_sha256']}`")
        print()
    print("| Pages | Client | Pages/s | Wall s | Peak RSS MiB | CPU s | Install MiB |")
    print("|---:|:---|---:|---:|---:|---:|---:|")
    for row in report["results"]:
        cells = []
        for key in METRICS:
            s = row["summary"][key]
            cells.append(f"{s['median']:.2f} ({s['min']:.2f}–{s['max']:.2f})")
        print("|", row["pages"], "|", row["client"], "|", " | ".join(cells), "|")
    print("\nMachine and runtimes\n")
    for key, value in report["machine"].items():
        print(f"- {key.replace('_', ' ')} `{value}`")


if __name__ == "__main__":
    if sys.argv[1] == "--markdown":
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
