"""Shared preflight, manifests and measurements for bench/catalog.sh. No discovery by individual clients."""
import hashlib
import http.client
import ipaddress
import json
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree

from fixture import Site
from public import rows_of, versions

HERE = Path(__file__).resolve().parent
CLIENTS = {
    "CheerioCrawler": ["node", HERE / "js/catalog.mjs"],
    "BeautifulSoupCrawler": ["/venv/bin/python", HERE / "python/catalog.py"],
    "BLOOD HttpCrawler": [HERE.parent / "catalog"],
    "Rust HtmlCrawler": ["/bench/rust/catalog"],
}
AGENT = "CrawleeBlood/1.0 (+https://github.com/apify-vibe/crawlee-blood)"
TEST_SITE = "https://testingurl.dev"
SITEMAP = "/scraping/large-catalog/sitemap.xml"
AMAZON = "https://www.amazon.com"
HOSTED = "controlled hosted store"
SIZES = (1, 10, 100, 1000)


def target(args):
    if args == ["testingurl"]:
        return TEST_SITE, SIZES, 4, 250, []
    if len(args) == 2 and args[0] == "hosted" and re.fullmatch(
            r"https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.runs\.apify\.net", args[1]):
        return args[1], (10000,), 4, 0, [f"/p/{i}" for i in range(10000)]
    if (args[:2] == ["amazon", "--permitted"] and len(args) == 12 and len(set(args[2:])) == 10
            and all(re.fullmatch(r"[A-Z0-9]{10}", code) for code in args[2:])):
        return AMAZON, (10,), 1, 5000, ["/dp/" + code for code in args[2:]]
    raise ValueError("use testingurl, hosted https://RUN.runs.apify.net or amazon --permitted with ten distinct ASINs")


def public_address(origin):
    host = origin.removeprefix("https://")
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    for record in addresses:
        ip = ipaddress.ip_address(record[4][0])
        if not ip.is_global or ip.is_multicast:
            raise ValueError("site did not resolve exclusively to public addresses")


def get(origin, path, types):
    """Metadata only. No cookie jar, redirect, retries, automatic decompression or environment proxies."""
    connection = http.client.HTTPSConnection(origin.removeprefix("https://"), timeout=15)
    try:
        connection.request("GET", path, headers={"User-Agent": AGENT, "Accept-Encoding": "identity"})
        response = connection.getresponse()
        if (response.status != 200 or len(response.headers.get_all("Content-Type", [])) != 1
                or response.headers.get_content_type() not in types or response.headers.get("Content-Encoding")
                or response.headers.get_content_charset("utf-8") != "utf-8"):
            raise ValueError(f"{path} failed preflight (HTTP {response.status} or unexpected content type)")
        data = response.read(1_048_577)
        if len(data) > 1_048_576 or not data or b"\0" in data:
            raise ValueError(f"invalid or oversized {path}")
        return data.decode("utf-8-sig")
    finally:
        connection.close()


def allowed(rules, paths, delay):
    if not re.search(r"(?im)^\s*user-agent\s*:\s*[^#\s]", rules) or "\ufffd" in rules:
        raise ValueError("no usable robots.txt")
    with tempfile.NamedTemporaryFile("w", encoding="utf-8") as policy:
        policy.write(rules)
        policy.flush()
        result = subprocess.run([HERE.parent / "policy", policy.name, str(delay), *paths],
                                capture_output=True, timeout=30)
        if result.returncode or result.stdout != b"allowed\n":
            raise ValueError("robots.txt disallows a path, requires more delay, or could not be checked")


class Guidance(HTMLParser):
    def __init__(self):
        super().__init__()
        self.words = []

    def handle_data(self, data):
        self.words.append(data)


def products(xml):
    if "<!DOCTYPE" in xml.upper():
        raise ValueError("unexpected sitemap declaration")
    root = ElementTree.fromstring(xml)
    paths = []
    for entry in root.findall("{*}url"):
        url = entry.findtext("{*}loc", "").strip()
        if not url.startswith(TEST_SITE + "/scraping/large-catalog/"):
            continue
        path = url[len(TEST_SITE):]
        if (not re.fullmatch(r"/scraping/large-catalog/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]*[0-9][A-Za-z0-9_-]*/?", path)
                or re.search(r"/pages?/", path)):
            continue
        paths.append(path)
    if len(paths) != 2000 or len(set(paths)) != 2000:
        raise ValueError("expected 2,000 distinct product paths in the large catalog sitemap")
    return sorted(paths)[:1000]


def preflight(origin, paths, delay, fetch=get):
    rules = fetch(origin, "/robots.txt", {"text/plain"})
    if origin == TEST_SITE:
        allowed(rules, ["/", SITEMAP], delay)
        time.sleep(delay / 1000)
        guidance = Guidance()
        guidance.feed(fetch(origin, "/", {"text/html"}))
        text = " ".join(" ".join(guidance.words).lower().split())
        if not all(term in text for term in ("go ahead and scrape this site", "no rate limiting except", "large catalog")):
            raise ValueError("check the site's current scraping guidance before continuing")
        time.sleep(delay / 1000)
        paths = products(fetch(origin, SITEMAP, {"application/xml", "text/xml"}))
    allowed(rules, paths, delay)
    return paths, hashlib.sha256(rules.encode()).hexdigest()


def digest(values):
    return hashlib.sha256(json.dumps(values, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def metered(command, timeout):
    """Use the local benchmark's wait4 meter so the harness and store don't count toward client RSS."""
    with tempfile.TemporaryDirectory() as work:
        metrics = Path(work) / "metrics"
        start = time.monotonic()
        with subprocess.Popen([HERE.parent / "meter", metrics, *command], stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, start_new_session=True) as child:
            try:
                raw, _ = child.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                # The meter and the client share this process group. Stop both before moving on.
                os.killpg(child.pid, signal.SIGKILL)
                raw, _ = child.communicate()
                return raw, "timeout", time.monotonic() - start, None, None
            if child.returncode:
                return raw, f"exit {child.returncode}", time.monotonic() - start, None, None
        wall, cpu, rss = metrics.read_text().split()[:3]
        return raw, None, float(wall), float(cpu), int(rss) / 1024


def measure(name, origin, paths, limit, delay, expected=None):
    """Measure a fresh process, including its startup and all pacing. Never copy page contents into the report."""
    command = [*CLIENTS[name], origin, str(limit), str(delay), *paths]
    raw, reason, wall, cpu, rss = metered(command, 60 + len(paths) * (10 + delay / 1000))
    pending = {origin + path for path in paths}
    extracted = {}
    blocked = False
    errors = []
    for row in rows_of(raw):
        if row == {"blocked": True}:
            blocked = True
            continue
        url = row.get("url")
        if not isinstance(url, str) or url not in pending:
            errors.append("duplicate, unexpected or unreadable row")
            continue
        pending.remove(url)
        path = url[len(origin):]
        if "error" in row or row.get("loaded") != url or row.get("status") != 200:
            errors.append(f"{path} failed or changed URL/status")
            continue
        pair = tuple(" ".join(row[k].split()) if isinstance(row.get(k), str) else "" for k in ("title", "heading"))
        if not all(pair) or (expected is not None and pair != expected[path]):
            errors.append(f"{path} missing or wrong title or heading")
            continue
        extracted[path] = pair
    if origin == AMAZON:
        # A corrupt stream or abnormal exit cannot establish a clean ten-page result.
        if reason or (errors and len(extracted) == len(paths)):
            raise ValueError(f"{name} returned an invalid availability result")
        return dict(client=name, successes=len(extracted), blocked=blocked)
    if reason:
        errors.append(reason)
    if pending:
        errors.append(f"{len(pending)} missing")
    if len(set(extracted.values())) != len(extracted):
        errors.append("repeated product text")
    return dict(client=name, successes=len(extracted), blocked=blocked, errors=errors,
                wall_s=round(wall, 6), cpu_s=cpu, peak_rss_mib=rss, pages_per_s=round(len(extracted) / wall, 3),
                fields_sha256=digest(extracted))


def compare(origin, sizes, limit, delay, paths, revision, rules_hash):
    amazon = origin == AMAZON
    hosted = not amazon and origin != TEST_SITE
    names = list(CLIENTS)
    report = dict(revision=revision, started_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  site=HOSTED if hosted else origin, robots_sha256=rules_hash, versions=versions(),
                  concurrency=limit, delay_ms=delay, complete=True, runs=[])
    expected = None
    if hosted:
        expected = {path: (title + " | Daypacks", title) for path, (title, _) in Site(len(paths)).products.items()}
    stopped = set()
    for i, size in enumerate(sizes):
        subset = paths[:size]
        if len(subset) != size or len(set(subset)) != size:
            raise ValueError("missing or duplicate URLs")
        run = dict(pages=size, manifest_sha256=digest(subset), results=[], skipped=[])
        report["runs"].append(run)
        for name in names[i:] + names[:i]:
            if name in stopped:
                run["skipped"].append(name)
                continue
            time.sleep(delay / 1000)
            result = measure(name, origin, subset, limit, delay, expected)
            run["results"].append(result)
            if result["blocked"] or result["successes"] == 0:
                stopped.add(name)
        run["correct"] = (len(run["results"]) == len(names)
                          and all(r["successes"] == size and not r["blocked"] and not r.get("errors") for r in run["results"])
                          and (amazon or len({r["fields_sha256"] for r in run["results"]}) == 1))
        report["complete"] &= run["correct"]
    return report


def main(args):
    revision, *rest = args
    if not re.fullmatch("[a-f0-9]{40}", revision):
        raise ValueError("need a full commit")
    origin, sizes, limit, delay, paths = target(rest)
    if any(os.getenv(name) for name in os.environ if name.lower() in ("http_proxy", "https_proxy", "all_proxy")):
        raise ValueError("proxies are not allowed")
    public_address(origin)
    paths, rules_hash = preflight(origin, paths, delay)
    report = compare(origin, sizes, limit, delay, paths, revision, rules_hash)
    print(json.dumps(report, indent=2))
    return 0 if report["complete"] else 1


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (ValueError, OSError, ElementTree.ParseError, http.client.HTTPException, subprocess.TimeoutExpired) as error:
        sys.exit(f"catalog stopped: {error}")
