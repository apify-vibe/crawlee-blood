"""Offline tests for actors/browser-pages: real JS execution, JS link discovery,
Chromium sandbox & env isolation, robots.txt, private-network blocking, and timeouts."""
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class SecretServer(ThreadingHTTPServer):
    """Second loopback server NOT in startUrls, representing an internal/private service."""
    def __init__(self):
        super().__init__(("127.0.0.1", 0), SecretHandler)
        self.connections = 0
        self.hits = []

    def get_request(self):
        client = super().get_request()
        self.connections += 1
        return client


class SecretHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.hits.append(self.path)
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"TOP-SECRET-INTERNAL-DATA")


class FixtureServer(ThreadingHTTPServer):
    def __init__(self, secret_port: int):
        super().__init__(("127.0.0.1", 0), Shop)
        self.secret_port = secret_port
        self.hits = []
        self.hit_times = []
        self.connections = 0
        self.release_stall = threading.Event()
        self.robots_delay = 0.0
        self.robots_429_remaining = 0
        self.robots_retry_after = "2"

    def get_request(self):
        client = super().get_request()
        self.connections += 1
        return client


class Shop(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_body(self, status: int, content_type: str, body: bytes, extra_headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        for k, v in (extra_headers or []):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.server.hits.append(self.path)
        self.server.hit_times.append((self.path, time.monotonic()))
        secret_origin = f"http://127.0.0.1:{self.server.secret_port}"
        if self.path == "/robots.txt":
            if self.server.robots_delay > 0:
                time.sleep(self.server.robots_delay)
            if self.server.robots_429_remaining > 0:
                self.server.robots_429_remaining -= 1
                self.send_body(429, "text/plain", b"slow down", [("Retry-After", self.server.robots_retry_after)])
                return
            self.send_body(200, "text/plain", b"User-agent: *\nDisallow: /hidden\n")
        elif self.path == "/app.js":
            self.send_body(200, "application/javascript", b"window.__extLoaded = 'ext-ok';")
        elif self.path == "/data.json":
            self.send_body(200, "application/json", b'{"msg":"fetched-ok"}')
        elif self.path == "/page":
            html = """<!doctype html><title>Title</title>
                <body>
                <h1>One     &amp; two</h1>
                <div hidden>secret</div><div style="display:none">invisible</div>
                <div id="out">before</div>
                <div id="fetched">pending</div>
                <div>Český text &lt;script&gt;</div>
                <pre>a   b</pre>
                <script src="/app.js"></script>
                <script>
                    document.getElementById('out').textContent = 'js-' + (window.__extLoaded || 'missing');
                    window.JSON = { stringify: () => 'tampered' };
                    fetch('/data.json').then(r => r.text()).then(t => {
                        document.getElementById('fetched').textContent = t.includes('fetched-ok') ? 'fetch-ok' : 'bad';
                    });
                </script>
                </body>""".encode()
            self.send_body(200, "text/html; charset=utf-8", html)
        elif self.path == "/js-links":
            html = f"""<!doctype html><body><div id="root">JS Links Page</div>
                <script>
                    for (const [href, label] of [
                        ['/js-links#dup', 'Dup'],
                        ['/js-next', 'Next'],
                        ['/js-third', 'Third'],
                        ['https://other.example/offsite', 'Offsite'],
                        ['{secret_origin}/leak', 'Private']
                    ]) {{
                        const a = document.createElement('a');
                        a.href = href;
                        a.textContent = label;
                        document.body.append(a);
                    }}
                </script></body>""".encode()
            self.send_body(200, "text/html; charset=utf-8", html)
        elif self.path == "/js-next":
            self.send_body(200, "text/html; charset=utf-8", b"<article><p>JS-discovered</p><p>target</p></article>")
        elif self.path == "/inspect":
            time.sleep(0.9)
            self.send_body(200, "text/html; charset=utf-8", b"<body><script>document.body.textContent='sandbox-ok'</script></body>")
        elif self.path == "/ssrf":
            html = f"""<!doctype html><body>
                <div id="status">ssrf-checked</div>
                <img src="{secret_origin}/img">
                <img src="/sub-redir-private">
                <script src="{secret_origin}/script.js"></script>
                <iframe src="{secret_origin}/frame"></iframe>
                <script>
                    fetch('{secret_origin}/fetch').catch(() => {{}});
                    fetch('/sub-redir-private').catch(() => {{}});
                    fetch('http://169.254.169.254/latest/meta-data/').catch(() => {{}});
                    fetch('http://[::1]:{self.server.secret_port}/v6').catch(() => {{}});
                    fetch('http://0.0.0.0:{self.server.secret_port}/zero').catch(() => {{}});
                    fetch('http://2130706433:{self.server.secret_port}/dec').catch(() => {{}});
                    fetch('file:///etc/passwd').catch(() => {{}});
                    try {{ new WebSocket('ws://127.0.0.1:{self.server.secret_port}/ws'); }} catch (e) {{}}
                </script></body>""".encode()
            self.send_body(200, "text/html; charset=utf-8", html)
        elif self.path == "/sub-redir-private":
            self.send_body(302, "text/plain", b"moved", [("Location", f"{secret_origin}/redir-leak")])
        elif self.path == "/robots-subresources":
            html = b"""<!doctype html><body>
                <div id="status">sub-robots-ok</div>
                <img src="/hidden/pic.png">
                <script src="/hidden/sub.js"></script>
                <script src="/sub-redir-hidden"></script>
                <iframe src="/hidden/frame"></iframe>
                <script>
                    fetch('/hidden/api.json').catch(() => {});
                    fetch('/sub-redir-hidden').catch(() => {});
                </script></body>"""
            self.send_body(200, "text/html; charset=utf-8", html)
        elif self.path == "/sub-redir-hidden":
            self.send_body(302, "text/plain", b"moved", [("Location", "/hidden/redir.js")])
        elif self.path == "/redirect-ok":
            self.send_body(302, "text/plain", b"moved", [("Location", "/next")])
        elif self.path == "/js-redirect-ok":
            self.send_body(200, "text/html", b"<body><script>location.replace('/next')</script></body>")
        elif self.path == "/redirect-hidden":
            self.send_body(302, "text/plain", b"moved", [("Location", "/hidden")])
        elif self.path == "/redirect-private":
            self.send_body(302, "text/plain", b"moved", [("Location", f"{secret_origin}/secret")])
        elif self.path == "/js-redirect-hidden":
            self.send_body(200, "text/html", b"<body><script>location.replace('/hidden')</script></body>")
        elif self.path == "/js-redirect-private":
            self.send_body(200, "text/html", f"<body><script>location.replace('{secret_origin}/secret')</script></body>".encode())
        elif self.path == "/meta-redirect-ok":
            self.send_body(200, "text/html", b'<!doctype html><meta http-equiv="refresh" content="0;url=/next"><body>meta</body>')
        elif self.path == "/meta-redirect-hidden":
            self.send_body(200, "text/html", b'<!doctype html><meta http-equiv="refresh" content="0;url=/hidden"><body>meta</body>')
        elif self.path == "/meta-redirect-private":
            self.send_body(200, "text/html", f'<!doctype html><meta http-equiv="refresh" content="0;url={secret_origin}/meta"><body>meta</body>'.encode())
        elif self.path == "/busy":
            self.send_body(429, "text/plain", b"rate limited", [("Retry-After", "2")])
        elif self.path == "/busy-long":
            self.send_body(429, "text/plain", b"rate limited long", [("Retry-After", "60")])
        elif self.path == "/stall-page":
            self.server.release_stall.wait(timeout=15)
        elif self.path == "/stall-subresource":
            self.send_body(200, "text/html", b"<body><script src='/hang-js'></script></body>")
        elif self.path == "/hang-js":
            self.server.release_stall.wait(timeout=15)
        elif self.path == "/infinite-js":
            self.send_body(200, "text/html", b"<body><script>while (true) {}</script></body>")
        elif self.path == "/huge-text":
            self.send_body(200, "text/html", b"<body><script>document.body.textContent = 'x'.repeat(1048577)</script></body>")
        elif self.path.startswith("/exact-"):
            n = int(self.path.split("-")[1].split("?")[0])
            self.send_body(200, "text/html", f"<body><script>document.body.textContent = 'a'.repeat({n})</script></body>".encode())
        elif self.path.startswith("/quotes-"):
            self.send_body(200, "text/html", b"""<body><script>document.body.textContent = '"'.repeat(900000)</script></body>""")
        elif self.path.startswith("/long-query"):
            self.send_body(200, "text/html", b"<body><script>document.body.textContent = 'long-query-ok'</script></body>")
        elif self.path == "/cookie-set":
            html = b"""<!doctype html><body><script>
                document.cookie = 'leak=1; path=/';
                localStorage.setItem('k', 'secret-ls');
                const a = document.createElement('a');
                a.href = '/cookie-read';
                a.textContent = 'Read';
                document.body.append(a);
            </script></body>"""
            self.send_body(200, "text/html", html)
        elif self.path == "/cookie-read":
            html = b"""<!doctype html><body><script>
                document.body.textContent = 'cookie=' + document.cookie + '|ls=' + String(localStorage.getItem('k'));
            </script></body>"""
            self.send_body(200, "text/html", html)
        else:
            self.send_body(200, "text/html; charset=utf-8", b"<article><p>Another</p><p>page</p></article>")


class BrowserPagesTests(unittest.TestCase):
    def setUp(self):
        self.secret = SecretServer()
        self.secret_worker = threading.Thread(target=self.secret.serve_forever, args=(0.02,), daemon=True)
        self.secret_worker.start()

        self.server = FixtureServer(self.secret.server_port)
        self.origin = f"http://127.0.0.1:{self.server.server_port}"
        self.worker = threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True)
        self.worker.start()

    def tearDown(self):
        self.server.release_stall.set()
        self.server.shutdown()
        self.worker.join()
        self.server.server_close()
        self.secret.shutdown()
        self.secret_worker.join()
        self.secret.server_close()

    def crawl(self, urls, maximum=1, *, fixture=True, expected=0, extra_env=None, timeout=30, return_stderr=False):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "key_value_stores/default/INPUT.json"
            source.parent.mkdir(parents=True)
            data = {"startUrls": [{"url": url} for url in urls], "maxRequests": maximum}
            source.write_text(json.dumps(data))
            env = {"HOME": root, "APIFY_LOCAL_STORAGE_DIR": root}
            if fixture:
                env["APIFY_TEST_LOOPBACK"] = "1"
            if extra_env:
                env.update(extra_env)
            result = subprocess.run(["/usr/local/bin/actor"], capture_output=True, timeout=timeout, env=env)
            self.assertEqual(result.returncode, expected, (result.stderr, result.stdout))
            files = sorted((Path(root) / "datasets/default").glob("[0-9]*.json"))
            rows = [json.loads(path.read_text()) for path in files]
            if return_stderr:
                return rows, result.stderr.decode("utf-8", "replace")
            return rows

    def test_real_javascript_external_script_fetch_and_isolated_extraction(self):
        page = self.origin + "/page"
        rows = self.crawl([page, page + "#duplicate", self.origin + "/next", self.origin + "/third"], 2)
        self.assertEqual([row["url"] for row in rows], [page, self.origin + "/next"])
        self.assertEqual(
            rows[0]["text"].splitlines(),
            ["One & two", "js-ext-ok", "fetch-ok", "Český text <script>", "a   b"],
        )
        self.assertEqual(rows[1]["text"], "Another\n\npage")
        self.assertIn("/robots.txt", self.server.hits)
        self.assertIn("/app.js", self.server.hits)
        self.assertIn("/data.json", self.server.hits)
        self.assertNotIn("/third", self.server.hits)

    def test_javascript_created_links_discovered_and_share_limit(self):
        rows = self.crawl([self.origin + "/js-links"], 2)
        self.assertEqual([row["url"] for row in rows], [self.origin + "/js-links", self.origin + "/js-next"])
        self.assertIn("JS-discovered", rows[1]["text"])
        self.assertNotIn("/js-third", self.server.hits)
        self.assertEqual(self.secret.connections, 0)

    def test_sandbox_and_credential_environment_isolation(self):
        # Verify the test container itself runs with zero capabilities, NoNewPrivs, and seccomp.
        self_status = Path("/proc/self/status").read_text()
        for cap_field in ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb"):
            self.assertIn(f"{cap_field}:\t0000000000000000", self_status)
        self.assertIn("NoNewPrivs:\t1", self_status)
        self.assertIn("Seccomp:\t2", self_status)
        self_filters = 0
        for line in self_status.splitlines():
            if line.startswith("Seccomp_filters:\t"):
                self_filters = int(line.split("\t", 1)[1])
        self.assertGreaterEqual(self_filters, 1)
        with self.assertRaises(PermissionError):
            os.chroot("/tmp")

        require_chromium_sandbox = os.environ.get("REQUIRE_CHROMIUM_SANDBOX") == "1"
        observed = {"launchers": {}, "crawlers": {}, "browsers": {}, "renderers": {}, "tmp_leak": False}
        stop_watch = threading.Event()
        own_user = os.readlink("/proc/self/ns/user")
        own_pid = os.readlink("/proc/self/ns/pid")
        own_net = os.readlink("/proc/self/ns/net")
        own_uid = os.getuid()
        self.assertNotEqual(own_uid, 0)

        def watch_proc():
            while not stop_watch.is_set():
                for entry in Path("/proc").iterdir():
                    if not entry.name.isdigit():
                        continue
                    try:
                        cmdline = (entry / "cmdline").read_bytes().decode("utf-8", "replace")
                    except OSError:
                        continue
                    if "/usr/local/bin/actor\x00" == cmdline or cmdline == "/usr/local/bin/actor":
                        try:
                            (entry / "environ").read_bytes()
                            readable = True
                        except PermissionError:
                            readable = False
                        except OSError:
                            continue
                        observed["launchers"][entry.name] = {"pid": entry.name, "environ_readable": readable}
                        continue
                    if "--run-bounded-stderr" in cmdline:
                        continue
                    if "/usr/local/bin/actor-bin" in cmdline and "--crawl" in cmdline:
                        try:
                            env_bytes = (entry / "environ").read_bytes()
                            status = (entry / "status").read_text()
                        except OSError:
                            continue
                        observed["crawlers"][entry.name] = {
                            "cmdline": cmdline,
                            "environ": env_bytes.decode("utf-8", "replace"),
                            "status": status,
                        }
                        continue
                    if "chromium" not in cmdline:
                        continue
                    try:
                        env_bytes = (entry / "environ").read_bytes()
                        status = (entry / "status").read_text()
                        ns_user = os.readlink(entry / "ns/user")
                        ns_pid = os.readlink(entry / "ns/pid")
                        ns_net = os.readlink(entry / "ns/net")
                    except OSError:
                        continue
                    info = {
                        "cmdline": cmdline,
                        "environ": env_bytes.decode("utf-8", "replace"),
                        "status": status,
                        "ns_user": ns_user,
                        "ns_pid": ns_pid,
                        "ns_net": ns_net,
                    }
                    if "--type=renderer" in cmdline:
                        observed["renderers"][entry.name] = info
                    elif "--type=" not in cmdline:
                        observed["browsers"][entry.name] = info
                # Ensure no readable file under /tmp holds the secret token while Chromium runs.
                for tmp_file in Path("/tmp").glob("crawlee-chromium-*/*"):
                    try:
                        if tmp_file.is_file() and b"apify_api_SuperSecretTokenXYZ" in tmp_file.read_bytes():
                            observed["tmp_leak"] = True
                    except OSError:
                        pass
                time.sleep(0.05)

        watcher = threading.Thread(target=watch_proc, daemon=True)
        watcher.start()
        try:
            rows, stderr_text = self.crawl(
                [self.origin + "/inspect"],
                1,
                extra_env={
                    "APIFY_TOKEN": "apify_api_SuperSecretTokenXYZ",
                    "APIFY_API_BASE_URL": f"http://127.0.0.1:{self.secret.server_port}",
                    "MY_SECRET_KEY": "do-not-leak",
                },
                return_stderr=True,
            )
        finally:
            stop_watch.set()
            watcher.join()

        launchers = list(observed["launchers"].values())
        crawlers = list(observed["crawlers"].values())
        browsers = list(observed["browsers"].values())
        renderers = list(observed["renderers"].values())

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["text"], "sandbox-ok")
        self.assertFalse(observed["tmp_leak"], "Secret token leaked into a temporary file")
        self.assertNotIn("apify_api_SuperSecretTokenXYZ", stderr_text)
        self.assertTrue(launchers, "Expected to observe non-dumpable launcher process")
        for launcher in launchers:
            self.assertFalse(
                launcher["environ_readable"],
                "Launcher /proc/<pid>/environ must be unreadable (EACCES) to same-UID children",
            )
        self.assertTrue(crawlers, "Expected to observe scrubbed --crawl phase")
        self.assertTrue(browsers, "Expected to observe Chromium browser process")
        self.assertTrue(renderers, "Expected to observe Chromium renderer process")
        for proc in crawlers + browsers + renderers:
            self.assertIn(f"Uid:\t{own_uid}\t{own_uid}\t{own_uid}\t{own_uid}", proc["status"])
            self.assertIn("CapEff:\t0000000000000000", proc["status"])
            self.assertIn("NoNewPrivs:\t1", proc["status"])
            self.assertIn("Seccomp:\t2", proc["status"])
            self.assertNotIn("APIFY_TOKEN", proc["environ"])
            self.assertNotIn("apify_api_SuperSecretTokenXYZ", proc["environ"])
            self.assertNotIn("APIFY_API_BASE_URL", proc["environ"])
            self.assertNotIn("MY_SECRET_KEY", proc["environ"])
        if require_chromium_sandbox:
            for proc in browsers + renderers:
                self.assertNotIn("--no-sandbox", proc["cmdline"])
            for renderer in renderers:
                self.assertNotEqual(renderer["ns_user"], own_user)
                self.assertNotEqual(renderer["ns_pid"], own_pid)
                self.assertNotEqual(renderer["ns_net"], own_net)
                r_filters = 0
                for line in renderer["status"].splitlines():
                    if line.startswith("Seccomp_filters:\t"):
                        r_filters = int(line.split("\t", 1)[1])
                self.assertGreater(r_filters, self_filters, "Expected Chromium renderer to install its own seccomp-BPF filter")
        else:
            # Under default container seccomp, Attempt 1 logs a bounded stderr summary
            # preserving the explicit sandbox failure cause (sys_chroot) and falls back non-root.
            self.assertIn("Chromium nested sandbox unavailable", stderr_text)
            self.assertIn("sys_chroot", stderr_text)
            self.assertLess(len(stderr_text), 1024)
            self.assertTrue(any("--no-sandbox" in b["cmdline"] for b in browsers))

    def test_private_network_blocked_for_subresources_and_redirects(self):
        # Subresources (img, script, iframe, fetch, WebSocket, metadata IP, file://) are blocked.
        rows = self.crawl([self.origin + "/ssrf"], 1)
        self.assertEqual(len(rows), 1)
        self.assertIn("ssrf-checked", rows[0]["text"])
        self.assertEqual(self.secret.connections, 0)

        # HTTP 302 redirect to a disallowed local port is blocked.
        self.assertFalse(self.crawl([self.origin + "/redirect-private"], 1, expected=1))
        self.assertEqual(self.secret.connections, 0)

        # JS redirect to a disallowed local port is blocked.
        self.assertFalse(self.crawl([self.origin + "/js-redirect-private"], 1, expected=1))
        self.assertEqual(self.secret.connections, 0)

        # Meta refresh redirect to a disallowed local port is blocked deterministically.
        for _ in range(5):
            self.assertFalse(self.crawl([self.origin + "/meta-redirect-private"], 1, expected=1))
            self.assertEqual(self.secret.connections, 0)

    def test_validation_and_private_address_block_in_prod_mode(self):
        for url in [
            self.origin,
            self.origin.replace("http:", "https:"),
            "https://localhost/",
            "https://169.254.169.254/latest/meta-data/",
            "file:///etc/passwd",
            "https://a@example.com/",
        ]:
            self.assertFalse(self.crawl([url], fixture=False, expected=1))
        for limit in [0, 11, "1"]:
            self.assertFalse(self.crawl([self.origin + "/next"], limit, expected=1))
        self.assertFalse(self.crawl([], expected=1))
        self.assertFalse(self.crawl([self.origin + "/next"] * 11, expected=1))
        self.assertEqual(self.server.connections, 0)
        self.assertEqual(self.secret.connections, 0)

    def test_robots_txt_enforced_for_navigation_http_redirect_and_js_redirect(self):
        # Direct robots-disallowed URL is never fetched.
        self.assertFalse(self.crawl([self.origin + "/hidden"], 1, expected=1))
        self.assertNotIn("/hidden", self.server.hits)

        # HTTP redirect to robots-disallowed target is blocked.
        self.assertFalse(self.crawl([self.origin + "/redirect-hidden"], 1, expected=1))
        self.assertNotIn("/hidden", self.server.hits)

        # JS redirect to robots-disallowed target is blocked.
        self.assertFalse(self.crawl([self.origin + "/js-redirect-hidden"], 1, expected=1))
        self.assertNotIn("/hidden", self.server.hits)

        # Meta refresh redirect to robots-disallowed target is blocked deterministically.
        for _ in range(5):
            self.assertFalse(self.crawl([self.origin + "/meta-redirect-hidden"], 1, expected=1))
            self.assertNotIn("/hidden", self.server.hits)

        # Subresources and subresource redirects pointing to robots-disallowed paths are blocked.
        rows = self.crawl([self.origin + "/robots-subresources"], 1)
        self.assertEqual(len(rows), 1)
        self.assertIn("sub-robots-ok", rows[0]["text"])
        self.assertFalse([p for p in self.server.hits if p.startswith("/hidden")])

        # Allowed HTTP, JS, and meta-refresh redirects succeed and save the final page.
        rows = self.crawl([self.origin + "/redirect-ok"], 1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["url"], self.origin + "/next")

        rows = self.crawl([self.origin + "/js-redirect-ok"], 1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["url"], self.origin + "/next")

        for _ in range(5):
            rows = self.crawl([self.origin + "/meta-redirect-ok"], 1)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["url"], self.origin + "/next")
            self.assertEqual(rows[0]["text"], "Another\n\npage")

    def test_timeouts_for_stalled_page_subresource_and_infinite_js(self):
        fast = {"APIFY_TEST_PAGE_TIMEOUT_MS": "2000"}
        for path in ["/stall-page", "/stall-subresource", "/infinite-js"]:
            started = time.monotonic()
            self.assertFalse(self.crawl([self.origin + path], 1, expected=1, extra_env=fast, timeout=15))
            elapsed = time.monotonic() - started
            self.assertLess(elapsed, 10.0, f"{path} took too long: {elapsed:.2f}s")

        # Per-page timeout covers robots.txt lookup too: a 2.2s robots.txt exceeds a 1s page timeout.
        self.server.robots_delay = 2.2
        try:
            self.server.hits.clear()
            started = time.monotonic()
            self.assertFalse(
                self.crawl([self.origin + "/next"], 1, expected=1, extra_env={"APIFY_TEST_PAGE_TIMEOUT_MS": "1000"}, timeout=15)
            )
            elapsed = time.monotonic() - started
            self.assertLess(elapsed, 5.0)
            self.assertNotIn("/next", self.server.hits)
        finally:
            self.server.robots_delay = 0.0

    def test_rate_limit_pauses_host_and_defers_over_budget(self):
        # 429 with Retry-After: 2 pauses the host before the second URL on that host runs.
        self.server.hit_times.clear()
        rows = self.crawl([self.origin + "/busy", self.origin + "/next"], 2, expected=1)
        self.assertEqual([row["url"] for row in rows], [self.origin + "/next"])
        busy_t = [t for p, t in self.server.hit_times if p == "/busy"][0]
        next_t = [t for p, t in self.server.hit_times if p == "/next"][0]
        self.assertGreaterEqual(next_t - busy_t, 1.8)

        # 429 with Retry-After: 60 exceeds the 30s rate-limit budget and defers remaining work for that host.
        self.server.hits.clear()
        started = time.monotonic()
        rows = self.crawl([self.origin + "/busy-long", self.origin + "/next"], 2, expected=1, timeout=15)
        self.assertEqual(rows, [])
        self.assertLess(time.monotonic() - started, 10.0)
        self.assertNotIn("/next", self.server.hits)

        # robots.txt 429 with Retry-After: 2 pauses the host before retrying robots.txt for the second URL.
        self.server.hit_times.clear()
        self.server.robots_429_remaining = 1
        self.server.robots_retry_after = "2"
        rows = self.crawl([self.origin + "/next", self.origin + "/other"], 2, expected=1)
        self.assertEqual([row["url"] for row in rows], [self.origin + "/other"])
        robots_times = [t for p, t in self.server.hit_times if p == "/robots.txt"]
        self.assertEqual(len(robots_times), 2)
        self.assertGreaterEqual(robots_times[1] - robots_times[0], 1.8)

        # robots.txt 429 with Retry-After: 60 exceeds the 30s budget and defers remaining work for that host.
        self.server.hits.clear()
        self.server.robots_429_remaining = 5
        self.server.robots_retry_after = "60"
        try:
            started = time.monotonic()
            rows = self.crawl([self.origin + "/next", self.origin + "/other"], 2, expected=1, timeout=15)
            self.assertEqual(rows, [])
            self.assertLess(time.monotonic() - started, 10.0)
            self.assertEqual(self.server.hits, ["/robots.txt"])
        finally:
            self.server.robots_429_remaining = 0

    def test_oversize_rendered_text_rejected(self):
        self.assertFalse(self.crawl([self.origin + "/huge-text"], 1, expected=1))

    def test_pipe_reads_eof_long_urls_and_large_escaped_batches(self):
        # Derive text length so the first NDJSON line (`{"url":"...","text":"..."}\n`) is
        # exactly 4096 bytes regardless of the ephemeral loopback port width.
        overhead = len(json.dumps({"url": self.origin + "/exact-0000", "text": ""}, separators=(",", ":"))) + 1
        exact_n = 4096 - overhead
        u1 = f"{self.origin}/exact-{exact_n}"
        encoded_line = json.dumps({"url": u1, "text": "a" * exact_n}, separators=(",", ":")) + "\n"
        self.assertEqual(len(encoded_line.encode("utf-8")), 4096)
        u2 = self.origin + "/exact-77"
        rows = self.crawl([u1, u2], 2)
        self.assertEqual([r["url"] for r in rows], [u1, u2])
        self.assertEqual(len(rows[0]["text"]), exact_n)
        self.assertEqual(len(rows[1]["text"]), 77)

        # Single 4096-char rendered page (>4096 encoded bytes) must not truncate.
        u3 = self.origin + "/exact-4096"
        rows = self.crawl([u3], 1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(rows[0]["text"]), 4096)

        # 4500-char start URL query (>4096-byte crawl envelope) must read to EOF cleanly.
        long_url = self.origin + "/long-query?" + ("q" * 4500)
        rows = self.crawl([long_url], 1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["url"], long_url)
        self.assertEqual(rows[0]["text"], "long-query-ok")

        # Ten pages each rendering 900,000 double quotes (~18 MiB JSON-escaped) must all save.
        quote_urls = [f"{self.origin}/quotes-{i}" for i in range(10)]
        rows = self.crawl(quote_urls, 10, timeout=60)
        self.assertEqual(len(rows), 10)
        for idx, row in enumerate(rows):
            self.assertEqual(row["url"], quote_urls[idx])
            self.assertEqual(len(row["text"]), 900000)

    def test_sigterm_cleans_up_chromium_and_profile(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "key_value_stores/default/INPUT.json"
            source.parent.mkdir(parents=True)
            data = {"startUrls": [{"url": self.origin + "/stall-page"}], "maxRequests": 1}
            source.write_text(json.dumps(data))
            env = {"HOME": root, "APIFY_LOCAL_STORAGE_DIR": root, "APIFY_TEST_LOOPBACK": "1"}
            proc = subprocess.Popen(["/usr/local/bin/actor"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
            try:
                # Wait until Chromium is running and has hit /stall-page.
                deadline = time.monotonic() + 10.0
                saw_chromium = False
                while time.monotonic() < deadline:
                    if "/stall-page" in self.server.hits:
                        for entry in Path("/proc").iterdir():
                            if not entry.name.isdigit():
                                continue
                            try:
                                cmd = (entry / "cmdline").read_bytes().decode("utf-8", "replace")
                            except OSError:
                                continue
                            if "chromium" in cmd:
                                saw_chromium = True
                                break
                        if saw_chromium:
                            break
                    time.sleep(0.05)
                self.assertTrue(saw_chromium, "Expected Chromium process on /stall-page before SIGTERM")
                proc.terminate()
                rc = proc.wait(timeout=10)
                self.assertIn(rc, (143, -15))
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)
                proc.stdout.close()
                proc.stderr.close()

            # Allow brief kernel reap window, then verify zero Chromium processes and zero temp profiles remain.
            time.sleep(0.3)
            lingering = []
            for entry in Path("/proc").iterdir():
                if not entry.name.isdigit():
                    continue
                try:
                    cmd = (entry / "cmdline").read_bytes().decode("utf-8", "replace")
                except OSError:
                    continue
                if "chromium" in cmd:
                    lingering.append(entry.name)
            self.assertEqual(lingering, [], f"Lingering Chromium PIDs after SIGTERM: {lingering}")
            self.assertEqual(list(Path("/tmp").glob("crawlee-chromium-*")), [])

    def test_disposable_browser_contexts_isolate_cookies_and_storage(self):
        rows = self.crawl([self.origin + "/cookie-set"], 2)
        self.assertEqual([row["url"] for row in rows], [self.origin + "/cookie-set", self.origin + "/cookie-read"])
        self.assertEqual(rows[1]["text"], "cookie=|ls=null")


if __name__ == "__main__":
    unittest.main()
