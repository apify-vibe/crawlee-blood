"""bench/public.py and its four clients on a local site, in the container of the live run but without a network."""
import contextlib
import gzip
import http.server
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import public

ALLOW = b"User-agent: *\nAllow: /\n"
PAGE = b"<title>Books</title>" + b"<article class='product_pod'><h3>Book</h3></article>" * public.PRODUCTS + b"<a href='/next'>next</a>"
DELAY_MS = 400


@contextlib.contextmanager
def site(robots=(200, ALLOW), robots_headers=(("Content-Type", "text/plain"),), pages=None, tls=False):
    """Serves the pages and notes each request. `pages` maps a number to another answer, and None closes the connection."""
    log = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            at = time.monotonic()
            if self.path == "/robots.txt":
                status, body, headers = *robots, robots_headers
            else:
                number = int(self.path.split("-")[-1].split(".")[0]) if "page-" in self.path else 0
                status, body, *headers = (pages or {}).get(number, (200, PAGE))
                headers = [("Content-Type", "text/html"), ("Set-Cookie", "fixture=discard; Path=/"), *headers]
            log.append(dict(at=at, path=self.path, headers=dict(self.headers)))
            if status is None:
                self.close_connection = True
                return
            self.send_response(status)
            for name, value in headers:
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            log[-1]["end"] = time.monotonic()

    with tempfile.TemporaryDirectory() as folder, http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        if tls:
            subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "2",
                            "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1", "-addext", "basicConstraints=critical,CA:FALSE",
                            "-keyout", f"{folder}/key", "-out", f"{folder}/cert"], check=True, capture_output=True)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(f"{folder}/cert", f"{folder}/key")
            server.socket = context.wrap_socket(server.socket, server_side=True)
            server.handle_error = lambda *_: None
        threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        try:
            yield f"{'https' if tls else 'http'}://127.0.0.1:{server.server_port}", log
        finally:
            server.shutdown()


def robots(origin, delay_ms=DELAY_MS, pages=2):
    return public.look_up_rules(origin, delay_ms, pages)


class RobotsTests(unittest.TestCase):
    def test_rules_that_allow_the_pages(self):
        for answer in (
            dict(), dict(robots=(200, b"")), dict(robots=(404, b"<h1>Not Found</h1>"), robots_headers=[("Content-Type", "text/html")]),
            # The body of an error page holds no rules, even if it looks like them.
            dict(robots=(410, b"User-agent: *\nDisallow: /\n")),
            dict(robots=(200, gzip.compress(ALLOW)), robots_headers=[("Content-Type", 'text/plain; charset="UTF-8"'), ("Content-Encoding", "gzip")]),
            dict(robots=(200, b"User-agent: *\nCrawl-delay: 0.2\n")),
        ):
            with self.subTest(answer=answer), site(**answer) as (origin, log):
                found = robots(origin)
                self.assertEqual(found, dict(status=answer.get("robots", (200,))[0], allowed=True, reason=""))
                self.assertEqual([entry["path"] for entry in log], ["/robots.txt"])
                self.assertEqual(log[0]["headers"]["User-Agent"], "CrawleeBlood")

    def test_everything_else_skips_the_site_and_says_why(self):
        plain = ("Content-Type", "text/plain")
        for answer, reason in (
            *((dict(robots=(code, b"")), f"status {code}") for code in (302, 400, 401, 403, 429, 500, 503)),
            (dict(robots=(None, b"")), "ended early"),
            (dict(robots=(200, b"User-agent: CrawleeBlood\nDisallow: /\n")), "disallows /catalogue/page-1.html"),
            (dict(robots=(200, b"User-agent: *\nDisallow: /catalogue/page-2.html\n")), "disallows /catalogue/page-2.html"),
            (dict(robots=(200, b"User-agent: *\nCrawl-delay: 1\n")), "asks for a longer delay"),
            (dict(robots=(200, b""), robots_headers=[plain, ("Content-Encoding", "gzip")]), "empty compressed body"),
            (dict(robots=(200, ALLOW), robots_headers=[("Content-Type", "text/html")]), "not plain text"),
            (dict(robots=(200, ALLOW), robots_headers=[("Content-Type", "text/plain; charset=utf-16le")]), "not declared as UTF-8"),
            (dict(robots=(200, ALLOW), robots_headers=[("Content-Type", "text/plain; charset=UTF-8; charset=UTF-16")]), "not plain text"),
            (dict(robots=(200, b"\xff" + ALLOW)), "not UTF-8"), (dict(robots=(200, ALLOW.decode().encode("utf-16le"))), "not UTF-8"),
        ):
            with self.subTest(answer=answer), site(**answer) as (origin, log):
                found = robots(origin)
                self.assertFalse(found["allowed"])
                self.assertIn(reason, found["reason"])
                self.assertEqual(len(log), 1)

    def test_a_request_without_an_answer_says_what_went_wrong(self):
        with site() as (origin, _):
            pass
        self.assertRegex(robots(origin)["reason"], "(?i)can't connect to 127.0.0.1: .*refused")
        # The certificate roots of this container are there, and they don't know this certificate.
        with site(tls=True) as (origin, log):
            reason = robots(origin)["reason"]
            self.assertRegex(reason, "(?i)cert|issuer|trust|self")
            self.assertEqual(log, [])
        # bench/public.sh gives the site a private address here, as some VPNs and proxies do. BLOOD refuses that.
        self.assertIn("private address 198.18.0.7 for books.toscrape.com is not allowed", robots(public.SITE)["reason"])

    def test_a_connection_that_takes_a_second(self):
        """Local ones are there at once, so a full queue makes this one wait, as a distant server would."""
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(0)
            fillers = [socket.socket() for _ in range(4)]
            for filler in fillers:
                filler.setblocking(False)
                with contextlib.suppress(BlockingIOError):
                    filler.connect(listener.getsockname())

            def serve():
                time.sleep(0.5)
                for filler in fillers:
                    filler.close()
                while True:
                    try:
                        peer, _ = listener.accept()
                    except OSError:
                        return
                    with peer, contextlib.suppress(OSError):
                        if peer.recv(4096):
                            peer.sendall(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")

            waiter = threading.Thread(target=serve, daemon=True)
            waiter.start()
            started = time.monotonic()
            self.assertEqual(robots(f"http://127.0.0.1:{listener.getsockname()[1]}"), dict(status=404, allowed=True, reason=""))
            self.assertGreater(time.monotonic() - started, 0.5)
            # Closing alone doesn't wake the thread. It could take a connection of the next test, whose socket can get the same number.
            listener.shutdown(socket.SHUT_RDWR)
            waiter.join()


class CompareTests(unittest.TestCase):
    maxDiff = None

    def compare(self, origin, pages=3):
        done = subprocess.run([sys.executable, public.__file__, "--loopback", origin, str(DELAY_MS), str(pages)], capture_output=True, text=True, timeout=120)
        self.assertEqual(done.stderr, "")
        return done.returncode, json.loads(done.stdout)

    def test_each_client_gets_each_page_once_and_politely(self):
        with site() as (origin, log):
            status, report = self.compare(origin)
        self.assertEqual((status, [row["errors"] for row in report["results"]]), (0, [[]] * len(public.CLIENTS)))
        self.assertEqual([row["client"] for row in report["results"]], list(public.CLIENTS))
        self.assertEqual([(row["pages_ok"], row["pages"]) for row in report["results"]], [(3, 3)] * len(public.CLIENTS))
        self.assertEqual([entry["path"] for entry in log], ["/robots.txt", *public.paths(3) * len(public.CLIENTS)])
        for before, after in zip(log, log[1:]):
            # One at a time. On a busy machine a request can arrive late, and the next one then seems to come early.
            self.assertGreaterEqual(after["at"], before["end"])
            self.assertGreaterEqual(after["at"] - before["at"], DELAY_MS / 1000 / 2)
        for entry in log:
            self.assertEqual({name.lower(): value for name, value in entry["headers"].items()}["user-agent"], "CrawleeBlood")
            self.assertFalse({"cookie", "authorization", "proxy-authorization"} & {name.lower() for name in entry["headers"]})
        for row in report["results"]:
            # Two delays are in the wall time. The time on pages has none, but pages can take a part of a delay.
            self.assertGreaterEqual(row["wall_s"], 2 * DELAY_MS / 1000)
            self.assertTrue(0 <= row["pages_ms"] < row["wall_s"] * 1000 - DELAY_MS, row)
        self.assertRegex(report["versions"]["crawlee_js"] + " " + report["versions"]["crawlee_python"], r"^\d+\.\d+\.\d+ \d+\.\d+\.\d+$")
        self.assertRegex(report["versions"]["crawlee_rs"], "^[0-9a-f]{40}$")

    def test_failed_pages_are_counted_and_not_tried_again(self):
        bad = {2: (500, b"trouble"), 4: (None, b""), 5: (200, b"<title>no products</title>"), 6: (302, b"", ("Location", "/catalogue/page-1.html"))}
        with site(pages=bad) as (origin, log):
            status, report = self.compare(origin, pages=8)
        self.assertEqual(status, 1)
        for row in report["results"]:
            self.assertEqual((row["pages_ok"], len(row["errors"])), (4, 4), row)
        # The redirect leads to a page that each client gets anyway, so a count would show a second visit.
        self.assertEqual([entry["path"] for entry in log], ["/robots.txt", *public.paths(8) * len(public.CLIENTS)])

    def test_no_client_follows_a_redirect(self):
        """Not to another site, not to a page that robots.txt forbids, and not even to an allowed page."""
        with site() as (other, other_log):
            pages = {1: (302, b"", ("Location", f"{other}/catalogue/page-1.html")), 2: (301, b"", ("Location", "/secret")),
                     3: (307, PAGE, ("Location", "/catalogue/page-4.html"))}
            with site(robots=(200, b"User-agent: *\nDisallow: /secret\n"), pages=pages) as (origin, log):
                status, report = self.compare(origin, pages=6)
        self.assertEqual((status, other_log), (1, []))
        self.assertEqual([entry["path"] for entry in log], ["/robots.txt", *public.paths(6) * len(public.CLIENTS)])
        for row in report["results"]:
            self.assertEqual((row["pages_ok"], [error["url"] for error in row["errors"]]), (3, [origin + path for path in public.paths(3)]), row)

    def test_a_page_counts_only_for_its_own_address(self):
        wanted = [f"http://127.0.0.1:1{path}" for path in public.paths(2)]
        good = dict(status=200, products=public.PRODUCTS)
        rows = [dict(url=wanted[0], error="lost"), dict(url=wanted[1], loaded=wanted[0], **good)]
        script = "import sys; sys.stdout.write(%r)" % "".join(json.dumps(row) + "\n" for row in rows)
        with mock.patch.dict(public.CLIENTS, {"Fake": [sys.executable, "-c", script]}):
            row = public.crawl("Fake", "http://127.0.0.1:1", 0, 2)
        self.assertEqual((row["pages_ok"], len(row["errors"])), (0, 2))

    def test_every_client_stops_after_a_429_and_says_so(self):
        for name in public.CLIENTS:
            with self.subTest(name), site(pages={2: (429, b"", ("Retry-After", "1"))}) as (origin, log):
                row = public.crawl(name, origin, DELAY_MS, 4)
                self.assertEqual([entry["path"] for entry in log], public.paths(2))
                self.assertEqual((row["pages_ok"], len(row["errors"])), (1, 3), row)
                for error in row["errors"]:
                    self.assertIn("429", error["error"])

    def test_a_site_in_trouble_is_left_alone(self):
        for answer, asked in (((429, b"", ("Retry-After", "1")), 1), ((503, b""), 3)):
            with site(pages={number: answer for number in range(1, 4)}) as (origin, log):
                status, report = self.compare(origin)
            self.assertEqual((status, report["results"][0]["pages_ok"], len(report["results"])), (1, 0, 1))
            self.assertEqual(report["not_run"], list(public.CLIENTS)[1:])
            self.assertEqual(len(log), 1 + asked)

    def test_rules_that_forbid_a_page_stop_everything(self):
        with site(robots=(200, b"User-agent: *\nDisallow: /catalogue/page-3.html\n")) as (origin, log):
            status, report = self.compare(origin)
        self.assertEqual((status, report["results"], report["not_run"]), (1, [], list(public.CLIENTS)))
        self.assertEqual(len(log), 1)

    def test_no_client_accepts_a_wrong_certificate(self):
        with site(tls=True) as (origin, log):
            for name in public.CLIENTS:
                row = public.crawl(name, origin, 0, 1)
                self.assertEqual((row["pages_ok"], len(row["errors"])), (0, 1), row)
                self.assertRegex(row["errors"][0]["error"], "(?i)cert|issuer|trust|self")
                if name == "Rust HtmlCrawler":
                    # It reads the roots of the container. Without any it would fail too, but not because of the issuer.
                    self.assertIn("UnknownIssuer", row["errors"][0]["error"])
        self.assertEqual(log, [])

    def test_the_live_mode_reports_a_lookup_that_failed(self):
        """The same command as the live run, which failed like this once without a word about the cause."""
        done = subprocess.run([sys.executable, public.__file__, "--live", "a" * 40], capture_output=True, text=True, timeout=60)
        report = json.loads(done.stdout)
        self.assertEqual((done.returncode, done.stderr, report["results"]), (1, "", []))
        self.assertIn("private address 198.18.0.7", report["robots"]["reason"])
        text = subprocess.run([sys.executable, public.__file__, "--markdown"], input=done.stdout, capture_output=True, text=True, check=True).stdout
        self.assertIn(report["robots"]["reason"], text)
        self.assertEqual(text.count("| not run |"), len(public.CLIENTS))

    def test_the_live_run_is_small(self):
        self.assertEqual(public.SITE, "https://books.toscrape.com")
        self.assertLessEqual(1 + public.PAGES * len(public.CLIENTS), 49)
        self.assertGreaterEqual(public.DELAY_MS, 2000)

    def test_the_report_says_what_it_is_worth(self):
        report = dict(revision="a" * 40, site=public.SITE, started_utc="2027-01-02T00:00:00+00:00", pages=2, delay_ms=2000,
                      versions=dict(crawlee_js="4.0.2", crawlee_python="1.11.9", crawlee_rs="c" * 40), robots=dict(status=404, allowed=True, reason=""), not_run=[],
                      results=[dict(client="BLOOD HttpCrawler", wall_s=3.5, pages_ok=1, pages=2, pages_ms=812, errors=[dict(url="u", error="e")])])
        text = subprocess.run([sys.executable, public.__file__, "--markdown"], input=json.dumps(report), capture_output=True, text=True, check=True).stdout
        for part in ("the times are noisy", "| BLOOD HttpCrawler | 1 of 2 | 3.50 | 0.81 |", '{"url": "u", "error": "e"}', "2 s between two starts", "Rust at `cccccccccccc`"):
            self.assertIn(part, text)

    def test_only_the_site_and_loopback(self):
        for origin in ("https://example.com", "http://books.toscrape.com", "https://books.toscrape.com.example.com", "http://127.0.0.1:1@example.com",
                       "http://127.0.0.1:0", "http://127.0.0.1:65536", "http://127.0.0.1:080", "http://127.0.0.1:+80", "http://127.0.0.1:", "8080",
                       "http://127.0.0.1:80http://127.0.0.1:80", "https:127.0.0.1:80", "ftp://127.0.0.1:80", ""):
            for mode in ("robots", "crawl"):
                done = subprocess.run([public.PROBE, mode, origin, "0", "/"], capture_output=True, timeout=20)
                self.assertEqual((done.returncode, done.stdout), (2, b""), origin)


# Both note their arguments. Git has a clean commit, and the engine's run answers like the step that it is asked for.
GIT = """#!/bin/sh
echo "git $*" >> "$STATE/calls"
case "$1" in
    rev-parse) echo "$HEAD" ;;
    status) printf '%s' "$CHANGES" ;;
    archive) echo commit ;;
esac
"""
ENGINE = """#!/bin/sh
echo "engine $*" | tr -s '\\n ' ' ' >> "$STATE/calls"
echo >> "$STATE/calls"
case "$*" in
    build*) echo image ;;
    *--markdown*) exec python /tmp/web/bench/public.py --markdown ;;
    *--live*) cat > "$STATE/live-input"; printf '%s' "$REPORT"; exit "$LIVE_STATUS" ;;
    *test_public.py) printf '%s' "$TEST_SAYS"; exit "$TEST_STATUS" ;;
    *) cat ;;
esac
"""


class LauncherTests(unittest.TestCase):
    head = "a" * 40

    def launch(self, *arguments, changes="", report=None, live_status=0, test_status=0, test_says="passed\n"):
        report = report if report is not None else json.dumps(dict(
            revision=self.head, site=public.SITE, started_utc="now", pages=1, delay_ms=2000, versions=dict(crawlee_js="4", crawlee_python="1", crawlee_rs="c" * 40),
            robots=dict(status=404, allowed=True, reason=""), not_run=[], results=[]))
        with tempfile.TemporaryDirectory() as work:
            root, tools = Path(work, "checkout"), Path(work, "tools")
            (root / "bench").mkdir(parents=True)
            tools.mkdir()
            shutil.copy(public.HERE / "public.sh", root / "bench")
            for name, text in (("git", GIT), ("engine", ENGINE)):
                (tools / name).write_text(text)
                (tools / name).chmod(0o755)
            Path(work, "calls").touch()
            done = subprocess.run(
                ["bash", root / "bench/public.sh", *arguments], capture_output=True, text=True, timeout=30,
                env={"PATH": f"{tools}:{os.environ['PATH']}", "STATE": work, "CONTAINER_ENGINE": "engine", "HEAD": self.head, "TMPDIR": work,
                     "CHANGES": changes, "REPORT": report, "LIVE_STATUS": str(live_status), "TEST_STATUS": str(test_status), "TEST_SAYS": test_says})
            results = root / "bench/results"
            saved = {path.name: path.read_text() for path in results.iterdir()} if results.exists() else {}
            sent = Path(work, "live-input")
            return done, Path(work, "calls").read_text().splitlines(), saved, sent.read_text() if sent.exists() else ""

    def test_the_live_run_follows_the_tests_and_is_saved(self):
        for status in (0, 1):
            done, calls, saved, sent = self.launch("--live", self.head, "35.211.122.109", live_status=status)
            self.assertEqual(done.returncode, status, done.stderr)
            self.assertEqual("FAILED" in done.stderr, bool(status))
            online = [call for call in calls if "--network bridge" in call]
            self.assertEqual(len(online), 1)
            self.assertIn("--add-host books.toscrape.com:35.211.122.109 ", online[0])
            self.assertTrue(online[0].strip().endswith(f"bench/public.py --live {self.head}"), online[0])
            tests = next(call for call in calls if call.strip().endswith("bench/test_public.py"))
            self.assertLess(calls.index(tests), calls.index(online[0]))
            self.assertIn("--network none --add-host books.toscrape.com:198.18.0.7 ", tests)
            # Apart from the network and the command, both containers are the same.
            common = [call.split(" --network ")[0] for call in (tests, online[0])]
            self.assertEqual(common[0], common[1])
            # The commit goes in, and not the folder.
            self.assertTrue([call for call in calls if call.startswith(f"git archive {self.head} -- workspace.blood ")])
            self.assertEqual(sent, "commit\n")
            self.assertEqual(sorted(name.split(".", 1)[1] for name in saved), ["public.json", "public.md"])
            self.assertTrue(all(self.head[:12] in name for name in saved))
            self.assertIn("the times are noisy", done.stdout)

    def test_nothing_goes_online_without_a_commit_and_green_tests(self):
        for arguments, options, status in (
            ((), {}, 2), (("--live",), {}, 2), (("--live", "b" * 40), {}, 2), (("--live", self.head, "example.com"), {}, 2),
            (("--live", self.head, "1.2.3.4 --network host"), {}, 2), (("--live", self.head), dict(changes="?? new\n"), 2),
            (("--live", self.head), dict(test_status=1, test_says=""), 1), (("--live", self.head), dict(test_status=1), 1),
            (("--live", self.head), dict(test_says=""), 1),
        ):
            done, calls, saved, _ = self.launch(*arguments, **options)
            self.assertEqual((done.returncode, saved), (status, {}), arguments)
            self.assertFalse([call for call in calls if "bridge" in call or "--live" in call])

    def test_a_run_without_a_report_leaves_no_half_files(self):
        for report in ("", '{"revision": "'):
            done, _, saved, _ = self.launch("--live", self.head, report=report, live_status=137)
            self.assertEqual((done.returncode, saved), (1, {}))
            self.assertIn("ended with status 137 and without a report", done.stderr)


if __name__ == "__main__":
    # bench/public.sh waits for this word.
    passed = unittest.main(exit=False).result.wasSuccessful()
    if passed:
        print("passed")
    sys.exit(not passed)
