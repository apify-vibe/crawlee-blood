"""Renders parity.json as docs/parity.md: python3 reliability/parity_doc.py > docs/parity.md"""
import json
import re
import sys
from pathlib import Path

# In the order of the document.
VERDICTS = {
    "fix": ("BLOOD should change", "Both Crawlees agree here and BLOOD's behavior can hurt a crawl."),
    "missing": ("Not built yet", "BLOOD lacks the feature."),
    "choice": ("Different on purpose", "BLOOD differs from at least one Crawlee, and there is a reason for it."),
    "compat": ("Safe by default, Crawlee compat mode matches",
               "BLOOD keeps safer default behavior; enabling `crawlee_compat` matches upstream."),
    "split": ("The two Crawlees disagree", "BLOOD does the same as one of them."),
}
MATCHES = {"js": "JavaScript", "python": "Python"}
INTRO = """# Where BLOOD differs from Crawlee

The same pages on loopback, crawled by BLOOD's `HttpCrawler`, Crawlee for Python 1.11.9 (`BeautifulSoupCrawler`)
and Crawlee for JavaScript 4.0.2 (`CheerioCrawler`). In {same} of {total} scenarios all three did the same.
The other {different} are below.

The runner sets one retry per request and a 2-second navigation timeout. Scenarios that share a crawl use
a concurrency of four. Those that run alone use one. The two handler timeout scenarios set a separate
1-second handler limit. By default both Crawlees use a session pool and BLOOD doesn't. In the scenarios about
cookies and extra requests all three have a pool of one session.
BLOOD's loopback probe sets `max_rate_limit_retries` to the job retry count, `cap_retry_after` to `true` and
`max_delay_ms` to 1000. For 429 responses we compare outcomes and request order, not elapsed waits.
These settings apply only to the probe.
The request handler saves the title and calls `enqueue_links` for the same hostname.

All three crawlers drop one trailing slash from the default request key. For example,
`https://crawlee.dev/` and `https://crawlee.dev` share the key `https://crawlee.dev`.
In the trailing slash scenario, each crawler fetched `b` once for the links `b` and `b/`.

Read `a -> b 200 "T"` as: the request for `a` ended at `b` with status 200, and a row with the title T was saved.
`GET` lists what the server was asked for. `x2` means twice. Without `x`, in the crawls that run alone, it is in order.
It says `Requests` if there are other methods, and those are named. The parentheses hold the body and the headers
`Content-Type`, `Cookie` and `X-Test`. `extra b 200` is a request that the handler for another page sent itself, with
`send_request` or `sendRequest`.

This file is generated from [parity.json](../reliability/parity.json). `scripts/test.sh reliability parity` runs the
[scenarios](../reliability/scenarios.py) again and fails if any of the three behaves differently from what is written here.
It covers HTTP crawls only, not `BrowserCrawler`. The reason for every difference from JavaScript is in
[allowed-differences.md](allowed-differences.md). Features that BLOOD lacks altogether are in [gaps.md](gaps.md).
"""


def cell(seen):
    done = "<br>".join(f"`{line}`" for line in seen["result"]) or "no row, no failure"
    asked = "Requests" if re.search(r"\b(POST|PUT) ", seen["gets"]) else "GET"
    requests = f"{asked} `{seen['gets']}`" if seen["gets"] else "no request recorded"
    return f"{done}<br>{requests}".replace("|", "\\|")


def render(recorded):
    different = {name: seen for name, seen in recorded.items() if "why" in seen}
    parts = [INTRO.format(total=len(recorded), different=len(different), same=len(recorded) - len(different))]
    for verdict, (title, text) in VERDICTS.items():
        rows = {name: seen for name, seen in different.items() if seen["verdict"] == verdict}
        if not rows:
            continue
        count = f"{len(rows)} scenario{'s' if len(rows) != 1 else ''}"
        if verdict == "split":
            for name, seen in rows.items():
                if seen.get("matches") not in MATCHES:
                    raise ValueError(f"{name}: split row requires matches in {tuple(MATCHES)}")
            js_count = sum(1 for seen in rows.values() if seen["matches"] == "js")
            py_count = sum(1 for seen in rows.values() if seen["matches"] == "python")
            # No number in the heading, because gaps.md links to it.
            parts.append(f"## {title}\n\n{text} {count} ({js_count} JavaScript, {py_count} Python).\n")
            parts.append("| Scenario | Matches | BLOOD | Python | JavaScript | Why |\n|---|---|---|---|---|---|")
            for name, seen in rows.items():
                matched = MATCHES[seen["matches"]]
                parts.append(
                    f"| {name} | {matched} | {cell(seen['blood'])} | {cell(seen['python'])} | {cell(seen['js'])} | {seen['why']} |"
                )
        elif verdict == "compat":
            parts.append(f"## {title}\n\n{text} {count}.\n")
            parts.append("| Scenario | Compat matches | BLOOD (default) | BLOOD (compat) | Python | JavaScript | Why |\n|---|---|---|---|---|---|---|")
            for name, seen in rows.items():
                if "bloodCompat" not in seen:
                    raise ValueError(f"{name}: compat row requires bloodCompat")
                if seen["python"] == seen["js"]:
                    if "matches" in seen:
                        raise ValueError(f"{name}: compat row with agreeing upstreams must not carry matches")
                    matched = "Both"
                else:
                    if seen.get("matches") not in MATCHES:
                        raise ValueError(f"{name}: compat row with split upstreams requires matches in {tuple(MATCHES)}")
                    matched = MATCHES[seen["matches"]]
                parts.append(
                    f"| {name} | {matched} | {cell(seen['blood'])} | {cell(seen['bloodCompat'])} | "
                    f"{cell(seen['python'])} | {cell(seen['js'])} | {seen['why']} |"
                )
        else:
            # No number in the heading, because gaps.md links to it.
            parts.append(f"## {title}\n\n{text} {count}.\n")
            parts.append("| Scenario | BLOOD | Python | JavaScript | Why |\n|---|---|---|---|---|")
            for name, seen in rows.items():
                parts.append(f"| {name} | {cell(seen['blood'])} | {cell(seen['python'])} | {cell(seen['js'])} | {seen['why']} |")
        parts.append("")
    return "\n".join(parts)


if __name__ == "__main__":
    sys.stdout.write(render(json.loads(Path(__file__).with_name("parity.json").read_text())))
