"""Crawl the same pages with BLOOD, Crawlee for Python and Crawlee for JavaScript and compare.

  parity.py            run all scenarios and compare them with parity.json and docs/parity.md
  parity.py --record   print the new parity.json, with the explanations of the old one

What each client does is recorded in parity.json, so a change in any of them fails the test.
"""
import json
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import parity_doc
from faults import PROXY, REFUSING_PROXY, FaultSite, serve
from scenarios import OTHER_HOST, Ask, main_site, separate_runs

HERE = Path(__file__).parent
VERSIONS = {"python": "1.11.9", "js": "4.0.2"}
CLIENTS = {
    "blood": ["/tmp/fault_probe"],
    "python": ["/venv/bin/python", str(HERE / "crawl.py")],
    "js": ["node", "/tmp/js/crawl.mjs"],
}
TIMEOUT_MS = 2000
DEADLINE_S = 90


def prepare():
    """Node looks for packages next to the script, and the source folder is read-only."""
    Path("/tmp/js").mkdir(exist_ok=True)
    shutil.copy(HERE / "crawl.mjs", "/tmp/js/crawl.mjs")
    if not Path("/tmp/js/node_modules").exists():
        Path("/tmp/js/node_modules").symlink_to("/bench/js/node_modules")
    js = json.loads(Path("/bench/js/node_modules/@crawlee/cheerio/package.json").read_text())["version"]
    python = subprocess.check_output(
        [CLIENTS["python"][0], "-c", "from importlib.metadata import version; print(version('crawlee'))"],
        text=True).strip()
    if {"python": python, "js": js} != VERSIONS:
        raise SystemExit(f"expected {VERSIONS}, the image has Python {python} and JS {js}")


def run(client, pages, starts, job):
    """One crawl in a fresh process. Returns its rows and the requests that the server got."""
    site = FaultSite(pages, stall_s=TIMEOUT_MS / 1000 * 2)
    with serve(site, "0.0.0.0") as origin:
        origin = origin.replace("0.0.0.0", "127.0.0.1")
        port = int(origin.rsplit(":", 1)[1])
        if callable(pages):
            site.pages = pages = pages(port)
        job = {"concurrency": 4, "maxRetries": 1, "timeoutMs": TIMEOUT_MS, "runs": 1, **job,
               "urls": [origin + start for start in starts if isinstance(start, str)],
               "proxies": [f"http://{address}:{port}" for address in job.get("proxies", ())],
               "requests": [start.encode(origin) for start in starts if isinstance(start, Ask)]}
        try:
            done = subprocess.run([*CLIENTS[client], json.dumps(job)], capture_output=True, text=True,
                                  timeout=DEADLINE_S, cwd="/tmp")
        except subprocess.TimeoutExpired:
            return [{"event": "stuck"}], site.hits, port
        if done.returncode:
            raise SystemExit(f"{client} exited with {done.returncode}: {done.stderr[-3000:]}")
        return [json.loads(line) for line in done.stdout.splitlines()], site.hits, port


def short(url, port, folder):
    """A URL as the scenario writes it: relative to its folder, other hosts by name."""
    url = re.sub("^HTTP:", "http:", url).replace(f"http://127.0.0.1:{port}", "").replace(f"http://{OTHER_HOST}:{port}", "other:")
    return url.replace(folder, "", 1) or "/"


def asked_for(hit, folder):
    """The path, and in front and behind it whatever makes the request more than a plain GET."""
    sent = {None: [], PROXY: ["through the proxy"], REFUSING_PROXY: ["refused by the proxy"]}[hit.proxy]
    sent += [f"{name}: {hit.headers[name]}" for name in ("Content-Type", "Cookie", "X-Test") if name in hit.headers]
    if hit.body:
        text = hit.body.decode(errors="replace")
        sent.append(json.dumps(text, ensure_ascii=False) if text.isprintable() and "\ufffd" not in text
                    else f"bytes {hit.body.hex(' ')}")
    return ("" if hit.method == "GET" else f"{hit.method} ") + hit.path.replace(folder, "", 1) + (
        f" ({', '.join(sent)})" if sent else "")


def outcome(rows, hits, port, folder):
    """What a crawl did with one scenario, in one line that can be compared."""
    parts = []
    for row in rows:
        if row["event"] == "page":
            at = short(row["url"], port, folder)
            loaded = short(row["loadedUrl"] or "", port, folder)
            text = f"{at} {row['status']}" if loaded == at else f"{at} -> {loaded} {row['status']}"
            parts.append(f"{text} {json.dumps(row['title'], ensure_ascii=False)}"
                         + ("" if row["end"] == "END" or row["end"] == "END 1" else f" end={row['end']!r}"))
        elif row["event"] == "extra":
            parts.append(f"extra {short(row['url'], port, folder)} {row['status']}")
        elif row["event"] == "failed":
            parts.append(f"{short(row['url'], port, folder)} failed")
    asked = Counter(asked_for(hit, folder) for hit in hits)
    gets = ", ".join(path if n == 1 else f"{path} x{n}" for path, n in sorted(asked.items()))
    return {"result": sorted(parts), "gets": gets}


def folder_of(name):
    return "/s/" + re.sub(r"[^a-z0-9]", "-", name.lower()) + "/"


def measure():
    """Scenario -> client -> outcome."""
    found = {}

    def site_pages(port):
        return {folder_of(name) + path: page for name, (pages, _) in main_site(port).items()
                for path, page in pages.items()}

    names = {name: starts for name, (_, starts) in main_site(0).items()}
    if len({folder_of(name) for name in names}) != len(names):
        raise SystemExit("two scenarios share a folder")
    apart = list(separate_runs(0))

    def all_together(client):
        starts = [start.below(folder_of(name)) if isinstance(start, Ask) else folder_of(name) + start
                  for name, paths in names.items() for start in paths]
        rows, hits, port = run(client, site_pages, starts, {})
        if rows[0]["event"] == "stuck":
            raise SystemExit(f"{client} didn't finish")
        for name in names:
            folder = folder_of(name)
            mine = [row for row in rows if folder in row.get("url", "")]
            yield name, outcome(mine, [hit for hit in hits if hit.path.startswith(folder)], port, folder)

    def alone(client, name):
        _, starts, job = separate_runs(0)[name]
        rows, hits, port = run(client, lambda p: separate_runs(p)[name][0], starts, job)
        if rows[0]["event"] == "stuck":
            return name, {"result": [f"still running after {DEADLINE_S} s"], "gets": ""}
        seen = outcome(rows, hits, port, "/s/")
        if job.get("concurrency") == 1:
            # One at a time, so the order means something too.
            asked = [asked_for(hit, "/s/") for hit in hits]
            seen["gets"] = (", " if any(" " in one for one in asked) else " ").join(asked)
        return name, seen

    with ThreadPoolExecutor(3) as pool:
        together = {client: pool.submit(lambda c=client: list(all_together(c))) for client in CLIENTS}
        singles = {(client, name): pool.submit(alone, client, name) for name in apart for client in CLIENTS}
        for client, future in together.items():
            for name, seen in future.result():
                found.setdefault(name, {})[client] = seen
        for (client, name), future in singles.items():
            found.setdefault(name, {})[client] = future.result()[1]
    return found


def differs(seen):
    return any(seen[client] != seen["blood"] for client in CLIENTS)


def compare(found, recorded):
    """What to fix before the recorded differences are right again."""
    wrong = [f"{name}: in parity.json only" for name in recorded.keys() - found.keys()]
    for name, seen in found.items():
        known = recorded.get(name, {})
        for client in CLIENTS:
            if seen[client] != known.get(client):
                wrong.append(f"{name}: {client} now does {json.dumps(seen[client], ensure_ascii=False)}, "
                             f"recorded is {json.dumps(known.get(client), ensure_ascii=False)}")
        explained = "why" in known and known.get("verdict") in parity_doc.VERDICTS
        if differs(seen) != explained:
            wrong.append(f"{name}: " + ("no longer differs, drop the reason" if explained else "needs a verdict and a reason"))
    return wrong


def main(arguments):
    prepare()
    started = time.monotonic()
    found = measure()
    print(f"{len(found)} scenarios, three clients, {time.monotonic() - started:.0f} s", flush=True)
    recorded = json.loads((HERE / "parity.json").read_text())
    if arguments == ["--record"]:
        for name, seen in found.items():
            if differs(seen):
                seen.update({key: recorded[name][key] for key in ("verdict", "why") if key in recorded.get(name, {})})
        print(json.dumps(found, indent=1, ensure_ascii=False))
        return 0
    wrong = compare(found, recorded)
    if Path("/parity.md").read_text() != parity_doc.render(recorded):
        wrong.append("docs/parity.md is out of date, run python3 reliability/parity_doc.py > docs/parity.md")
    for line in wrong:
        print(f"  PROBLEM {line}")
    if wrong:
        print("FAILED parity. If the change is wanted, see reliability/README.md for how to record it.")
        return 1
    print(f"OK parity: {sum('why' in seen for seen in recorded.values())} known differences, nothing new")
    return 0
