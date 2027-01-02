"""Crawl the same pages with BLOOD, Crawlee for Python and Crawlee for JavaScript and compare.

  parity.py                      run all scenarios and compare with parity.json, docs/parity.md and
                                 docs/allowed-differences.md
  parity.py --strict             also fail if any open choice, fix or missing row remains
  parity.py --scenario SUBSTR    run only scenarios whose name contains SUBSTR (repeatable)
  parity.py --record             print observed JSON, preserving explanations from parity.json
  parity.py --compat-scenario S  also run BLOOD with {"compat": true} for matching scenarios

What each client does is recorded in parity.json, so a change in any of them fails the test.
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import allowed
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


def select_scenarios(names, patterns):
    """Return scenario names matching any case-insensitive substring in patterns."""
    if not patterns:
        return list(names)
    lowered = [pattern.lower() for pattern in patterns]
    return [name for name in names if any(pattern in name.lower() for pattern in lowered)]


def measure(patterns=None, compat_names=()):
    """Scenario -> client -> outcome (plus bloodCompat for scenarios in compat_names)."""
    found = {}
    all_main = main_site(0)
    all_apart = separate_runs(0)
    chosen_main = set(select_scenarios(all_main, patterns))
    names = {name: starts for name, (_, starts) in all_main.items() if name in chosen_main}
    apart = select_scenarios(all_apart, patterns)
    if patterns and not names and not apart:
        raise SystemExit(f"no scenarios matched: {', '.join(patterns)}")

    compat_set = set(compat_names)
    compat_main = {name: starts for name, starts in names.items() if name in compat_set}
    compat_apart = [name for name in apart if name in compat_set]

    def site_pages(selected):
        def build(port):
            return {folder_of(name) + path: page for name, (pages, _) in main_site(port).items()
                    if name in selected for path, page in pages.items()}
        return build

    if len({folder_of(name) for name in names}) != len(names):
        raise SystemExit("two scenarios share a folder")

    def all_together(client, selected, extra_job=None):
        starts = [start.below(folder_of(name)) if isinstance(start, Ask) else folder_of(name) + start
                  for name, paths in selected.items() for start in paths]
        rows, hits, port = run(client, site_pages(selected), starts, extra_job or {})
        if rows[0]["event"] == "stuck":
            raise SystemExit(f"{client} didn't finish")
        for name in selected:
            folder = folder_of(name)
            mine = [row for row in rows if folder in row.get("url", "")]
            yield name, outcome(mine, [hit for hit in hits if hit.path.startswith(folder)], port, folder)

    def alone(client, name, extra_job=None):
        _, starts, job = separate_runs(0)[name]
        merged = {**job, **(extra_job or {})}
        rows, hits, port = run(client, lambda p: separate_runs(p)[name][0], starts, merged)
        if rows[0]["event"] == "stuck":
            return name, {"result": [f"still running after {DEADLINE_S} s"], "gets": ""}
        seen = outcome(rows, hits, port, "/s/")
        if merged.get("concurrency") == 1:
            # One at a time, so the order means something too.
            asked = [asked_for(hit, "/s/") for hit in hits]
            seen["gets"] = (", " if any(" " in one for one in asked) else " ").join(asked)
        return name, seen

    with ThreadPoolExecutor(3) as pool:
        together = {client: pool.submit(lambda c=client: list(all_together(c, names))) for client in CLIENTS} if names else {}
        singles = {(client, name): pool.submit(alone, client, name) for name in apart for client in CLIENTS}
        compat_together = pool.submit(lambda: list(all_together("blood", compat_main, {"compat": True}))) if compat_main else None
        compat_singles = {name: pool.submit(alone, "blood", name, {"compat": True}) for name in compat_apart}
        for client, future in together.items():
            for name, seen in future.result():
                found.setdefault(name, {})[client] = seen
        for (client, name), future in singles.items():
            found.setdefault(name, {})[client] = future.result()[1]
        if compat_together is not None:
            for name, seen in compat_together.result():
                found.setdefault(name, {})["bloodCompat"] = seen
        for name, future in compat_singles.items():
            found.setdefault(name, {})["bloodCompat"] = future.result()[1]
    return found


def differs(seen):
    return any(seen[client] != seen["blood"] for client in CLIENTS)


def expected_for_scenarios(recorded, patterns):
    """Filter recorded entries by scenario patterns independently of what was observed."""
    if not patterns:
        return recorded
    return {name: recorded[name] for name in select_scenarios(recorded, patterns)}


def compare(found, recorded, strict=False):
    """What to fix before the recorded differences are right again."""
    wrong = [f"{name}: in parity.json only" for name in recorded.keys() - found.keys()]
    for name, seen in found.items():
        known = recorded.get(name, {})
        for client in CLIENTS:
            if seen[client] != known.get(client):
                wrong.append(f"{name}: {client} now does {json.dumps(seen[client], ensure_ascii=False)}, "
                             f"recorded is {json.dumps(known.get(client), ensure_ascii=False)}")
        verdict = known.get("verdict")
        why = known.get("why")
        explained = isinstance(why, str) and bool(why.strip()) and verdict in parity_doc.VERDICTS
        is_diff = differs(seen)
        if is_diff != explained:
            wrong.append(f"{name}: " + ("no longer differs, drop the reason" if explained else "needs a verdict and a reason"))
        elif not is_diff and any(key in known for key in ("verdict", "matches", "bloodCompat", "why")):
            wrong.append(f"{name}: identical scenario must not carry verdict, matches, bloodCompat, or why")
        elif is_diff and explained:
            if verdict == "split":
                if "bloodCompat" in known:
                    wrong.append(f"{name}: bloodCompat is only allowed for compat verdicts")
                matched = known.get("matches")
                if seen["python"] == seen["js"]:
                    wrong.append(f"{name}: split verdict requires python and js to differ")
                if matched not in parity_doc.MATCHES:
                    wrong.append(f"{name}: split verdict requires matches in ('python', 'js')")
                elif seen["blood"] != seen[matched]:
                    wrong.append(f"{name}: blood does not match {matched}")
            elif verdict == "compat":
                compat_seen = seen.get("bloodCompat")
                compat_known = known.get("bloodCompat")
                if compat_seen is None or compat_known is None:
                    wrong.append(f"{name}: compat verdict requires bloodCompat observation and recording")
                else:
                    if compat_seen != compat_known:
                        wrong.append(f"{name}: bloodCompat now does {json.dumps(compat_seen, ensure_ascii=False)}, "
                                     f"recorded is {json.dumps(compat_known, ensure_ascii=False)}")
                    if compat_seen == seen["blood"]:
                        wrong.append(f"{name}: compat verdict requires bloodCompat to differ from default blood")
                    if seen["python"] == seen["js"]:
                        if "matches" in known:
                            wrong.append(f"{name}: compat verdict with agreeing upstreams must not carry matches")
                        if compat_seen != seen["python"]:
                            wrong.append(f"{name}: bloodCompat does not match python and js")
                    else:
                        matched = known.get("matches")
                        if matched not in parity_doc.MATCHES:
                            wrong.append(f"{name}: compat verdict with split upstreams requires matches in ('python', 'js')")
                        elif compat_seen != seen[matched]:
                            wrong.append(f"{name}: bloodCompat does not match {matched}")
            else:
                if "matches" in known:
                    wrong.append(f"{name}: matches is only allowed for split or compat verdicts")
                if "bloodCompat" in known:
                    wrong.append(f"{name}: bloodCompat is only allowed for compat verdicts")
                if strict:
                    wrong.append(f"{name}: open {verdict} difference under --strict")
    return wrong


def summary_line(recorded):
    """Concise summary of identical, split (JS/Python), compat, and open rows."""
    different = [seen for seen in recorded.values() if "why" in seen]
    identical = len(recorded) - len(different)
    split_js = sum(1 for seen in different if seen.get("verdict") == "split" and seen.get("matches") == "js")
    split_py = sum(1 for seen in different if seen.get("verdict") == "split" and seen.get("matches") == "python")
    compat = sum(1 for seen in different if seen.get("verdict") == "compat")
    open_choice = sum(1 for seen in different if seen.get("verdict") == "choice")
    open_fix = sum(1 for seen in different if seen.get("verdict") == "fix")
    open_missing = sum(1 for seen in different if seen.get("verdict") == "missing")
    parts = [
        f"{identical} identical",
        f"{split_js + split_py} split [{split_js} JS, {split_py} Python]",
    ]
    if compat:
        parts.append(f"{compat} compat")
    parts.append(f"{open_choice} open choice")
    if open_fix:
        parts.append(f"{open_fix} open fix")
    if open_missing:
        parts.append(f"{open_missing} open missing")
    return f"OK parity: {len(different)} known differences ({', '.join(parts)}), nothing new"


def parse_args(arguments):
    parser = argparse.ArgumentParser(prog="parity.py", add_help=True)
    parser.add_argument("--record", action="store_true",
                        help="print observed JSON to stdout, preserving verdict, matches and why")
    parser.add_argument("--strict", action="store_true",
                        help="fail if any choice, fix or missing row remains")
    parser.add_argument("--scenario", action="append", default=[], metavar="SUBSTR",
                        help="run only scenarios whose name contains SUBSTR (case-insensitive, repeatable)")
    parser.add_argument("--compat-scenario", action="append", default=[], metavar="SUBSTR",
                        help="also run BLOOD in compat mode for scenarios matching SUBSTR (repeatable)")
    args = parser.parse_args(arguments)
    if args.record and args.strict:
        parser.error("--strict cannot be combined with --record")
    return args


def main(arguments):
    args = parse_args(arguments)
    prepare()
    recorded = json.loads((HERE / "parity.json").read_text())
    expected = expected_for_scenarios(recorded, args.scenario)
    compat_names = {name for name, seen in expected.items() if seen.get("verdict") == "compat"}
    if args.compat_scenario:
        all_names = list(main_site(0)) + list(separate_runs(0))
        compat_names.update(select_scenarios(all_names, args.compat_scenario))
    started = time.monotonic()
    found = measure(args.scenario, compat_names=compat_names)
    print(f"{len(found)} scenarios, three clients, {time.monotonic() - started:.0f} s", flush=True)
    if args.record:
        for name, seen in found.items():
            if differs(seen):
                seen.update({key: recorded[name][key] for key in ("verdict", "matches", "why")
                             if key in recorded.get(name, {})})
        print(json.dumps(found, indent=1, ensure_ascii=False))
        return 0
    wrong = compare(found, expected, strict=args.strict)
    if Path("/parity.md").read_text() != parity_doc.render(recorded):
        wrong.append("docs/parity.md is out of date, run python3 reliability/parity_doc.py > docs/parity.md")
    wrong += allowed.check(Path("/allowed-differences.md").read_text(), found, recorded if args.scenario else None)
    for line in wrong:
        print(f"  PROBLEM {line}")
    if wrong:
        print("FAILED parity. If the change is wanted, see reliability/README.md for how to record it.")
        return 1
    print(summary_line(expected))
    return 0
