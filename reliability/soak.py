"""Crawl random broken sites with BLOOD and check that no request is lost, doubled or stuck.

  soak.py [--seconds 20] [--seed N] [--pages 250]

Every round has its own seed, which decides the site, the faults and the crawler options. A failure
prints the seed. To repeat that one round, run `scripts/test.sh reliability soak --seed N --seconds 0`.
"""
import argparse
import json
import random
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from faults import FaultSite, Page, STALLS, random_site, serve

PROBE = "/tmp/fault_probe"
TIMEOUT_MS = 1000
MAX_FAULTS = 3
# Two more than the worst page needs, so that a busy machine doesn't fail the round.
MAX_RETRIES = MAX_FAULTS + 2
DEADLINE_S = 120
# After the crawler has exited, its connections close at once.
GRACE_S = 3
# The HTTP package repeats a GET once by itself if the connection ends before the answer begins.
REPEATED = ("close", "reset")


def options_for(seed):
    """The same seed always gives the same crawl."""
    rng = random.Random(f"options {seed}")
    job = {"concurrency": rng.choice((1, 2, 4, 16, 64)), "maxRetries": MAX_RETRIES, "timeoutMs": TIMEOUT_MS}
    if rng.random() < 0.3:
        job["respectRobots"] = True
    if rng.random() < 0.4:
        job["maxRequests"] = rng.randint(5, 60)
    # Drawn last, so that older seeds keep the rest of their options.
    if rng.random() < 0.4:
        job["autoscaled"] = True
    return job


def crawl(job, deadline=DEADLINE_S):
    """Run the probe and return its rows. A crawl that doesn't end counts as stuck."""
    try:
        done = subprocess.run([PROBE, json.dumps(job)], capture_output=True, text=True, timeout=deadline)
    except subprocess.TimeoutExpired:
        raise AssertionError(f"stuck: the crawl didn't end within {deadline} s") from None
    if done.returncode:
        raise AssertionError(f"the crawler exited with {done.returncode}: {done.stderr[-2000:]}")
    return [json.loads(line) for line in done.stdout.splitlines()]


def problems(rows, site, origin, alive, failed, job):
    """Everything that differs from a correct crawl, in words."""
    found = []
    # A request keeps the URL of the first link to it, fragment included.
    rows = [{**row, "url": row["url"].split("#")[0]} if "url" in row else row for row in rows]
    saved = Counter(row["url"] for row in rows if row["event"] == "page")
    given_up = Counter(row["url"] for row in rows if row["event"] == "failed")
    url = {i: f"{origin}/p/{i}" for i in alive | failed}
    expect_saved = Counter(url[i] for i in alive)
    expect_failed = Counter(url[i] for i in failed)
    for name, have, want in (("saved", saved, expect_saved), ("failed", given_up, expect_failed)):
        if lost := want - have:
            found.append(f"{name}: missing {dict(lost)}")
        if extra := have - want:
            found.append(f"{name}: not expected {dict(extra)}")

    for row in rows:
        if row["event"] != "page" or not row["url"].startswith(f"{origin}/p/"):
            continue
        number = row["url"].rsplit("/", 1)[1]
        if (row["status"], row["title"], row["end"]) != (200, f"Page {number}", f"END {number}"):
            found.append(f"wrong content: {row}")
    for row in rows:
        if row["event"] == "failed" and row["retries"] != MAX_RETRIES:
            found.append(f"rows: {row['url']} was given up after {row['retries']} retries, expected {MAX_RETRIES}")

    stats = [row for row in rows if row["event"] == "stats"]
    retries = sum(row["retries"] for row in rows if row["event"] in ("page", "failed"))
    for name, want in (("finished", len(alive)), ("failed", len(failed)), ("skipped", 0), ("postponed", 0),
                       ("retries", retries)):
        have = sum(run[name] for run in stats)
        if have != want:
            found.append(f"stats: {name} is {have}, expected {want}")
    if "maxRequests" in job:
        for run in stats:
            if run["finished"] + run["failed"] > job["maxRequests"]:
                found.append(f"stats: more than {job['maxRequests']} requests in {run}")

    for hit in site.settle(GRACE_S):
        found.append(f"server: a request for {hit.path} is still open after the crawl")
    hits = site.by_path()
    for path in set(hits) - {f"/p/{i}" for i in alive | failed} - {"/robots.txt"}:
        found.append(f"server: {path} was asked for, which no page links to")
    for row in rows:
        if row["event"] == "page":
            # Each retry asks the page again, or robots.txt if that lookup failed.
            asked = len(hits[row["url"].removeprefix(origin)]) + len(hits.get("/robots.txt", ()))
            if row["retries"] >= asked:
                found.append(f"rows: {row['url']} says {row['retries']} retries, the server was asked {asked} times")
            # Without this a probe that ignores the mark would pass, because the extra request is only allowed.
            page = site.pages.get(row["url"].removeprefix(origin))
            if page and page.handler_fails and row["retries"] == 0:
                found.append(f"rows: {row['url']} was saved at the first attempt, but its handler has to fail there")
    for i in alive:
        path = f"/p/{i}"
        if not any(hit.complete for hit in hits[path]):
            found.append(f"server: {path} was never sent completely")
        # A handler that fails after saving needs the page once more, unless an earlier try failed.
        allowed = 1 if site.pages[path].handler_fails else 0
        # An answer that took half the timeout may have come too late for the client.
        for first in hits[path]:
            if first.complete and first.ended is not None and first.ended - first.started < TIMEOUT_MS / 2000:
                later = [hit for hit in hits[path] if hit is not first and hit.started >= first.started]
                if len(later) > allowed:
                    found.append(f"server: {path} was fetched {len(later)} times after it worked, expected {allowed}")
                break
    for i in failed:
        path = f"/p/{i}"
        fewest = MAX_RETRIES + 1
        most = fewest * 2 if site.pages[path].always in REPEATED else fewest
        if not fewest <= len(hits[path]) <= most:
            found.append(f"server: {path} was asked for {len(hits[path])} times, expected {fewest} to {most}")
    for path, asked in hits.items():
        for hit in asked:
            held = (time.monotonic() if hit.ended is None else hit.ended) - hit.started
            if hit.fault in STALLS and held > TIMEOUT_MS / 1000 + 3:
                found.append(f"server: {path} was held for {held:.1f} s, past the timeout")
    return found


def play(seed, pages):
    job = options_for(seed)
    site_pages, alive, failed = random_site(seed, pages, MAX_FAULTS)
    if job.get("respectRobots"):
        rules = Page(b"User-agent: *\nDisallow: /trap\n", headers={"Content-Type": "text/plain"})
        rules.faults = (random.Random(f"robots {seed}").choice(("reset", "stall", "short_body")),)
        site_pages["/robots.txt"] = rules
    site = FaultSite(site_pages, stall_s=TIMEOUT_MS / 1000 + 5)
    started = time.monotonic()
    with serve(site) as origin:
        rows = crawl({**job, "urls": [f"{origin}/p/0"]})
        found = problems(rows, site, origin, alive, failed, job)
    return job, found, {
        "pages": len(alive) + len(failed), "failed": len(failed), "requests": len(site.hits), "peak": site.peak,
        "faults": Counter(hit.fault for hit in site.hits if hit.fault), "seconds": time.monotonic() - started,
    }


def attempt(seed, pages):
    """One round: its seed, options, problems and numbers."""
    try:
        return seed, *play(seed, pages)
    except AssertionError as error:
        return seed, options_for(seed), [str(error)], None


def main(arguments):
    parser = argparse.ArgumentParser(prog="soak")
    parser.add_argument("--seconds", type=float, default=20, help="start new rounds for this long")
    parser.add_argument("--seed", type=int, default=1, help="of the first round")
    parser.add_argument("--pages", type=int, default=250)
    parser.add_argument("--parallel", type=int, default=6, help="rounds at the same time, they mostly wait")
    options = parser.parse_args(arguments)
    end = time.monotonic() + options.seconds
    seed, rounds, broken, faults = options.seed, 0, [], Counter()
    pages = requests = 0
    with ThreadPoolExecutor(options.parallel) as pool:
        running = set()
        while True:
            while len(running) < options.parallel and (seed == options.seed or time.monotonic() < end):
                running.add(pool.submit(attempt, seed, options.pages))
                seed += 1
            if not running:
                break
            done, running = wait(running, return_when=FIRST_COMPLETED)
            for played, job, found, seen in sorted((future.result() for future in done), key=lambda r: r[0]):
                rounds += 1
                line = "no result"
                if seen:
                    pages += seen["pages"]
                    requests += seen["requests"]
                    faults += seen["faults"]
                    line = (f"{seen['pages']} pages, {seen['failed']} dead, {seen['requests']} requests, "
                            f"up to {seen['peak']} at once, "
                            f"{seen['seconds']:.1f} s")
                print(f"seed {played}: {line}, {json.dumps(job)}", flush=True)
                for problem in found[:10]:
                    print(f"  PROBLEM {problem[:600]}", flush=True)
                if found:
                    broken.append(played)
    print(f"faults: {dict(faults.most_common())}")
    if broken:
        print(f"FAILED soak: seeds {sorted(broken)} of {rounds} rounds")
        return 1
    print(f"OK soak: {rounds} rounds, {pages} pages, {requests} requests, none lost, doubled or stuck")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
