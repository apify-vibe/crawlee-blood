"""Run the actual BLOOD probe against literal loopback in a networkless container."""

import contextlib
import datetime
import gzip
import http.server
import json
import subprocess
import threading
import time
import unittest

PROBE = "/tmp/probe"
ALLOW = b"User-agent: *\nAllow: /\n"
HTML = b"<title>Fixture title</title><a href='/next'>unexpected</a>"


@contextlib.contextmanager
def site(log, robots=(200, ALLOW), page=(200, HTML), robots_type="text/plain", robots_encoding=None):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            log.append((time.monotonic(), self.server.server_port, self.path, self.headers))
            status, body = robots if self.path == "/robots.txt" else page
            if status is None:  # EOF before any response headers. No transport retry allowed.
                return
            self.send_response(status)
            self.send_header("Content-Type", robots_type if self.path == "/robots.txt" else "text/html")
            if self.path == "/robots.txt" and robots_encoding is not None:
                self.send_header("Content-Encoding", robots_encoding)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Set-Cookie", "fixture=discard; Path=/")
            if status == 302:
                self.send_header("Location", "/unexpected")
            if status == 429:
                self.send_header("Retry-After", "1")
            self.end_headers()
            self.wfile.write(body)

    with http.server.HTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, args=(0.02,))
        worker.start()
        try:
            yield str(server.server_port)
        finally:
            server.shutdown()
            worker.join()


def invoke(*ports):
    return subprocess.run([PROBE, "--loopback", *ports], capture_output=True, text=True, timeout=30)


class PublicCheck(unittest.TestCase):
    def test_only_literal_ports(self):
        for ports in [(), ("0",), ("65536",), ("1/other",), ("1", "2", "3")]:
            self.assertEqual(invoke(*ports).returncode, 2)

    def test_two_sites(self):
        log = []
        with site(log, robots=(200, b"")) as first, site(
            log, robots=(200, gzip.compress(ALLOW)), robots_encoding="gzip", robots_type='text/plain; charset="UTF-8"'
        ) as second:
            run = invoke(first, second)
        self.assertEqual(run.returncode, 0, (run.stdout, run.stderr))
        self.assertEqual([(str(port), path) for _, port, path, _ in log],
                         [(port, path) for port in (first, second) for path in ("/robots.txt", "/")])
        for before, after in zip(log, log[1:]):
            self.assertGreaterEqual(after[0] - before[0], 5)
        for _, _, _, headers in log:
            self.assertEqual(headers["User-Agent"], "CrawleeBlood")
            for name in ("Cookie", "Authorization", "Proxy-Authorization"):
                self.assertNotIn(name, headers)
        rows = [json.loads(line) for line in run.stdout.splitlines()]
        self.assertEqual(len(rows), 4)
        for row, (_, port, path, _) in zip(rows, log):
            self.assertEqual(row["url"], f"http://127.0.0.1:{port}{path}")
            self.assertEqual(row["status"], 200)
            policy = b"" if str(port) == first else ALLOW
            self.assertEqual(row["decoded_bytes"], len(HTML if path == "/" else policy))
            self.assertGreaterEqual(row["elapsed_ms"], 0)
            self.assertEqual(datetime.datetime.fromisoformat(row["utc"]).tzinfo, datetime.UTC)
            self.assertEqual(row["result"], "ok" if path == "/" else "allowed")
            self.assertIs(row["title_ok"], True if path == "/" else None)
        self.assertNotIn("Fixture title", run.stdout)

    def test_skip_on_robot_errors_or_disallow(self):
        for policy in [dict(robots=(code, b"")) for code in (None, 302, 400, 401, 403, 429, 500, 503)] + [
            dict(robots=(200, b""), robots_encoding="gzip"),
            dict(robots=(200, b"User-agent: CrawleeBlood\nDisallow: /\n")),
            dict(robots=(200, b"User-agent: *\nCrawl-delay: 6\n")),
            dict(robots=(200, b"User-agent: *\nDisallow: /\n"), robots_type="text/plain; charset=utf-16le"),
            dict(robots=(200, b"\xff\xfe" + ALLOW.decode().encode("utf-16le"))),
            dict(robots=(200, b"\xfe\xff" + ALLOW.decode().encode("utf-16be"))),
            dict(robots=(200, ALLOW.decode().encode("utf-16le"))),
            dict(robots=(200, b"\xff" + ALLOW)),
            dict(robots_type="text/plain; charset=UTF-8; charset=UTF-16"),
            dict(robots_type="text/plain; charset=unknown"),
            dict(robots_type="text/html"),
        ]:
            with self.subTest(policy=policy):
                log = []
                with site(log, **policy) as port:
                    run = invoke(port)
                self.assertEqual(run.returncode, 1, (run.stdout, run.stderr))
                self.assertEqual([entry[2] for entry in log], ["/robots.txt"])
                self.assertIn(json.loads(run.stdout)["result"], ("skip", "error"))

    def test_missing_robots_means_no_rules(self):
        # The body of an error page holds no rules, even if it looks like them.
        for policy in [dict(robots=(404, b"")), dict(robots=(410, b"")),
                       dict(robots=(404, b"<h1>Not Found</h1>"), robots_type="text/html"),
                       dict(robots=(404, b"User-agent: *\nDisallow: /\n"))]:
            with self.subTest(policy=policy):
                log = []
                with site(log, **policy) as port:
                    run = invoke(port)
                self.assertEqual(run.returncode, 0, (run.stdout, run.stderr))
                self.assertEqual([entry[2] for entry in log], ["/robots.txt", "/"])
                self.assertGreaterEqual(log[1][0] - log[0][0], 5)
                rules, page = (json.loads(line) for line in run.stdout.splitlines())
                self.assertEqual((rules["status"], rules["result"]), (policy["robots"][0], "allowed"))
                self.assertIsNone(rules["decoded_bytes"])
                self.assertEqual((page["status"], page["result"]), (200, "ok"))

    def test_closed_page_is_not_replayed(self):
        log = []
        with site(log, page=(None, b"")) as port:
            run = invoke(port)
        self.assertEqual(run.returncode, 1, (run.stdout, run.stderr))
        self.assertEqual([entry[2] for entry in log], ["/robots.txt", "/"])
        self.assertEqual(json.loads(run.stdout.splitlines()[-1])["result"], "error")


if __name__ == "__main__":
    unittest.main()
