"""Run one client at a time in a fresh process and verify all output."""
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

from fixture import SEED, Site, serve

CLIENTS = {
    "CheerioCrawler": ["node", "/bench/js/crawl.mjs"],
    "BeautifulSoupCrawler": ["/venv/bin/python", "/bench/python/crawl.py"],
    "BLOOD HttpCrawler": ["/tmp/blood/client"],
}
CONCURRENCY = 1
METRICS = ("pages_per_s", "wall_s", "peak_rss_mib", "cpu_s", "install_mib")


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


def run_client(command, origin, site, install):
    site.hits.clear()
    with tempfile.TemporaryDirectory() as work, tempfile.TemporaryFile(mode="w+t") as output:
        start = time.perf_counter()
        with subprocess.Popen([*command, origin + "/p/0", str(CONCURRENCY)],
                              cwd=work, stdout=output, env={**os.environ, "HOME": work}) as child:
            # wait4 returns resource use for this child only, excluding the fixture.
            timed_out = False

            def expire(*_):
                nonlocal timed_out
                timed_out = True
                child.kill()

            signal.signal(signal.SIGALRM, expire)
            signal.alarm(900)
            try:
                _, status, usage = os.wait4(child.pid, 0)
                wall = time.perf_counter() - start
                child.returncode = os.waitstatus_to_exitcode(status)
            finally:
                signal.alarm(0)
            if timed_out:
                raise TimeoutError(f"{command[0]} exceeded 900 seconds")
            if child.returncode:
                raise RuntimeError(f"{command[0]} exited {child.returncode}")
        output.seek(0)
        site.validate(origin, output)
    return dict(pages_per_s=len(site.pages) / wall, wall_s=wall,
                peak_rss_mib=usage.ru_maxrss / 1024, cpu_s=usage.ru_utime + usage.ru_stime,
                install_mib=install)


def summarize(runs):
    summary = {}
    for key in METRICS:
        values = [r[key] for r in runs]
        summary[key] = dict(median=statistics.median(values), min=min(values), max=max(values))
    return summary


def benchmark(revision, smoke):
    sizes, repeats = ([31], 1) if smoke else ([1000, 10000], 5)
    machine = metadata()
    installs = {
        "CheerioCrawler": size_mib("/bench/js/node_modules"),
        "BeautifulSoupCrawler": size_mib("/venv/lib/python3.13/site-packages"),
        "BLOOD HttpCrawler": machine["blood_binary_bytes"] / 2**20,
    }
    report = dict(revision=revision, started_utc=datetime.now(timezone.utc).isoformat(),
                  machine=machine, seed=SEED, concurrency=CONCURRENCY,
                  repetitions=repeats, results=[])
    for size in sizes:
        site = Site(size)
        samples = {name: [] for name in CLIENTS}
        with serve(site) as origin:
            for i in range(repeats):
                order = list(CLIENTS)
                for name in order[i % len(order):] + order[:i % len(order)]:
                    print(f"{size} pages, run {i + 1}/{repeats}, {name}", file=sys.stderr)
                    result = run_client(CLIENTS[name], origin, site, installs[name])
                    samples[name].append(result)
                    print(f"verified {size} rows, {result['pages_per_s']:.2f} pages/s", file=sys.stderr)
        for name, runs in samples.items():
            report["results"].append(dict(client=name, pages=size, runs=runs, summary=summarize(runs)))
    return report


def markdown(report):
    print(f"# Crawlee benchmark at `{report['revision']}`\n")
    print(f"{report['repetitions']} run(s) per cell at concurrency {report['concurrency']}. "
          "Values show the median followed by the minimum and maximum.\n")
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
    else:
        results = benchmark(sys.argv[1], "--smoke" in sys.argv)
        if "--smoke" in sys.argv:
            markdown(results)
        else:
            print(json.dumps(results, indent=2, allow_nan=False))
