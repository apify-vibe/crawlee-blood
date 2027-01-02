"""Crawl a few pages of a real site with BLOOD and Crawlee for JS, Python and Rust, one after the other.

public.py --live REVISION    the only mode that leaves the container
public.py --loopback ORIGIN DELAY_MS PAGES    the same on a local site, for the tests
public.py --markdown         a report on stdin as Markdown

One lookup of robots.txt decides for all clients. Then each client gets every page once, one at a time, without
retries. None of them follows redirects, so at most 1 + 4 * PAGES requests go out. The JSON report goes to stdout. The exit status is 1 if any page is missing.
"""
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROBE = HERE.parent / "probe"
SITE = "https://books.toscrape.com"
PAGES = 12
PRODUCTS = 20
DELAY_MS = 2000
# Between two clients, so that no client starts on the heels of another one.
PAUSE_MS = 5000
CLIENTS = {
    "CheerioCrawler": ["node", HERE / "js/public.mjs"],
    "BeautifulSoupCrawler": ["/venv/bin/python", HERE / "python/public_crawl.py"],
    "BLOOD HttpCrawler": [PROBE, "crawl"],
    "Rust HtmlCrawler": ["/bench/rust/public"],
}


def paths(pages):
    return [f"/catalogue/page-{number}.html" for number in range(1, pages + 1)]


def rows_of(raw):
    """The JSON lines of a client. A client that was killed can leave half a line."""
    rows = []
    for line in (raw or b"").decode(errors="replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            row = None
        rows.append(row if isinstance(row, dict) else {"error": f"unreadable line: {line[:200]}"})
    return rows


def look_up_rules(origin, delay_ms, pages):
    done = subprocess.run([PROBE, "robots", origin, str(delay_ms), *paths(pages)], capture_output=True, timeout=60)
    rows = rows_of(done.stdout)
    if done.returncode or len(rows) != 1 or "allowed" not in rows[0]:
        return dict(status=None, allowed=False, reason=f"the lookup ended with {done.returncode}: {done.stderr.decode(errors='replace')[-300:]}")
    return rows[0]


def crawl(name, origin, delay_ms, pages):
    """One client in a fresh process. The wall time has its start, the delays and its end in it."""
    wanted = [origin + path for path in paths(pages)]
    started = time.monotonic()
    try:
        done = subprocess.run([*CLIENTS[name], origin, str(delay_ms), *paths(pages)], capture_output=True,
                              timeout=60 + pages * (delay_ms / 1000 + 10))
        raw, problem = done.stdout, f"exit status {done.returncode}: {done.stderr.decode(errors='replace')[-300:]}" if done.returncode else ""
    except subprocess.TimeoutExpired as late:
        raw, problem = late.stdout, "timed out"
    wall_s = time.monotonic() - started
    rows = rows_of(raw)
    good = [row["url"] for row in rows if row.get("url") in wanted and row.get("loaded") == row["url"]
            and row.get("status") == 200 and row.get("products") == PRODUCTS]
    errors = [row for row in rows if "error" in row or ("url" in row and row["url"] not in good)]
    stopped = next((row["stopped"] for row in rows if "stopped" in row), "no result")
    missing = [url for url in wanted if url not in good and url not in [row.get("url") for row in errors]]
    return dict(
        client=name, wall_s=round(wall_s, 3), pages_ok=len(set(good)), pages=pages,
        pages_ms=next((row["pages_ms"] for row in rows if "pages_ms" in row), None),
        errors=[*errors, *(dict(url=url, error=stopped) for url in missing), *([dict(error=problem)] if problem else [])])


def versions():
    package = json.loads(Path("/bench/js/node_modules/@crawlee/cheerio/package.json").read_text())
    [wheel] = Path("/venv/lib").glob("python3.*/site-packages/crawlee-*.dist-info")
    return dict(crawlee_js=package["version"], crawlee_python=wheel.name.removeprefix("crawlee-").removesuffix(".dist-info"),
                crawlee_rs=Path("/bench/rust/revision").read_text().strip())


def compare(origin, revision, delay_ms, pause_ms, pages):
    report = dict(revision=revision, site=origin, started_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"), pages=pages,
                  delay_ms=delay_ms, versions=versions(), robots=look_up_rules(origin, delay_ms, pages), results=[], not_run=[])
    for name in CLIENTS:
        # Nothing more for a site that doesn't want the crawler or has trouble.
        last = report["results"][-1] if report["results"] else None
        if not report["robots"]["allowed"] or (last and last["pages_ok"] * 2 < pages):
            report["not_run"].append(name)
            continue
        time.sleep((pause_ms if last else delay_ms) / 1000)
        report["results"].append(crawl(name, origin, delay_ms, pages))
    return report


def is_complete(report):
    return not report["not_run"] and all(row["pages_ok"] == row["pages"] and not row["errors"] for row in report["results"])


def markdown(report):
    print(f"# Small crawl of {report['site']} at `{report['revision']}`\n")
    print(f"**One run on a real site, so the times are noisy.** {report['pages']} fixed pages per client, one at a time, "
          f"{report['delay_ms'] / 1000:g} s between two starts, no retries or redirects. Network, server and cache can change more from "
          "one minute to the next than the clients differ, and the later clients can get pages that the earlier ones warmed up. "
          "Use the local benchmark to compare speed. This run shows that the clients work on a real site.\n")
    robots = report["robots"]
    if not robots["allowed"]:
        print(f"Nothing was crawled, because of robots.txt (status {robots['status']}): {robots['reason']}\n")
    print("| Client, in this order | Pages with all products | Wall time (s) | Of that on pages (s) |\n|:---|---:|---:|---:|")
    for row in report["results"]:
        on_pages = "unknown" if row["pages_ms"] is None else f"{row['pages_ms'] / 1000:.2f}"
        print(f"| {row['client']} | {row['pages_ok']} of {row['pages']} | {row['wall_s']:.2f} | {on_pages} |")
    for name in report["not_run"]:
        print(f"| {name} | not run | | |")
    print("\nThe rest of the wall time is the start of the process and the delay.")
    for row in report["results"]:
        for error in row["errors"]:
            print(f"\n- {row['client']}: {json.dumps(error)}", end="")
    print(f"\n\nStarted {report['started_utc']}. robots.txt answered with status {robots['status']}. "
          f"Crawlee JS {report['versions']['crawlee_js']}, Crawlee for Python {report['versions']['crawlee_python']}, "
          f"Crawlee Rust at `{report['versions']['crawlee_rs'][:12]}`.")


def main(arguments):
    if arguments == ["--markdown"]:
        markdown(json.load(sys.stdin))
        return 0
    if len(arguments) == 2 and arguments[0] == "--live":
        report = compare(SITE, arguments[1], DELAY_MS, PAUSE_MS, PAGES)
    elif len(arguments) == 4 and arguments[0] == "--loopback" and arguments[1].startswith(("http://127.0.0.1:", "https://127.0.0.1:")):
        report = compare(arguments[1], "test", int(arguments[2]), int(arguments[2]), int(arguments[3]))
    else:
        print(__doc__, file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return 0 if is_complete(report) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
