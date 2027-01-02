"""scripts/platform-browser-pages.sh without the platform. Runs offline, see scripts/test.sh platform."""
import copy
import io
import json
import os
import re
import shutil
import signal
import ssl
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import platform_browser_pages as check

SCRIPTS = Path(__file__).resolve().parent
ACTOR = Path("/actors/browser-pages")
TOKEN = "apify_api_SECRET"
USER = "some.user"
NAME = r"blood-browser-pages-check-[0-9a-f]{16}"
HOME = "https://quotes.toscrape.com/"
QUOTE = "“The world as we have created it is a process of our thinking. It cannot be changed without changing our thinking.”"
RENDERED = f"Quotes to Scrape\nLogin\n\n{QUOTE}by Albert Einstein\nTags: change deep-thoughts thinking world\nNext →"
# What the server sends. All the words are there, but only a script puts them together.
HTML = f"""<h1>Quotes to Scrape</h1><script>
    var data = [{{"tags": ["change"], "author": {{"name": "Albert Einstein"}}, "text": "{QUOTE}"}}];
    for (var i in data) {{
        var d = data[i];
        document.write("<span class='text'>" + d['text'] + "</span><span>by <small>" + d['author']['name'] + "</small>");
    }}
</script>"""
GOOD = [{"url": check.START_URL, "text": RENDERED}, {"url": HOME, "text": RENDERED}]
START = ["PASS source", "PASS token"]
WORK = ["PASS create-private-actor", "PASS build", "PASS start-run", "PASS run", "PASS javascript-text"]
CLEANUP = ["PASS stop-build", "PASS delete-run-data", "PASS delete-actor"]
RUN_DATA = ("actor-runs", "datasets", "key-value-stores", "request-queues")
DONE = ["OK: the Actor ran the JavaScript of the page, and nothing is left behind"]


def archive(files):
    made = io.BytesIO()
    with tarfile.open(fileobj=made, mode="w") as tar:
        for name, text in files.items():
            entry = tarfile.TarInfo(f"actors/browser-pages/{name}")
            entry.size = len(text.encode())
            tar.addfile(entry, io.BytesIO(text.encode()))
    return made.getvalue()


def actor_files():
    return {str(path.relative_to(ACTOR)): path.read_text() for path in sorted(ACTOR.rglob("*")) if path.is_file()}


class Platform:
    """Just enough of the Apify API. `faults` maps a method and a path pattern to the statuses of its next answers.

    The work still happens for the status 0, and only its answer gets lost. It also happens for a dict, which is then
    the answer. None stands for an answer as usual. `taken` is an Actor of somebody else with the same name.
    `edit` gets each call and can change its answer. `others` are objects that were there before.
    """
    def __init__(self, rows=GOOD, run="SUCCEEDED", build="SUCCEEDED", log="", public=False, faults=None, late_rows=0, taken=None, hide_runs=False,
                 stuck=False, edit=None, others=()):
        self.rows, self.run, self.build, self.log, self.public = rows, run, build, log, public
        self.faults, self.late_rows = {key: list(value) for key, value in (faults or {}).items()}, late_rows
        self.taken, self.hide_runs, self.stuck = taken, hide_runs, stuck
        self.objects, self.calls, self.bodies, self.tokens, self.polls = {}, [], {}, set(), 0
        self.edit = edit
        for kind, fields in others:
            self.add(kind, **{"name": "other", "isPublic": False, "status": "SUCCEEDED", "actId": "other", "actRunId": "other", **fields})
        platform = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def handle_any(self):
                platform.tokens.add(self.headers.get("Authorization"))
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                path = self.path.removeprefix("/v2/")
                call = f"{self.command} {path.split('?')[0]}"
                platform.calls.append(f"{self.command} {path}")
                fault = next((codes.pop(0) for key, codes in platform.faults.items() if codes and re.fullmatch(key, call)), None)
                if fault and isinstance(fault, int):
                    return self.answer(fault, {"error": {"message": TOKEN}})
                status, found = platform.handle(self.command, path.split("?")[0], json.loads(body) if body else None)
                if fault == 0:
                    self.close_connection = True
                    return None
                if platform.edit:
                    found = platform.edit(call, copy.deepcopy(found))
                return self.answer(status, found) if fault is None else self.answer(201, fault)

            def answer(self, status, found):
                raw = found.encode() if isinstance(found, str) else json.dumps(found).encode()
                self.send_response(status)
                if status == 302:
                    self.send_header("Location", "/v2/redirected")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            do_GET = do_POST = do_DELETE = do_PUT = handle_any

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def add(self, kind, **fields):
        found = {"id": f"{kind.replace('-', '')}{len(self.calls)}x{len(self.objects)}", **fields}
        self.objects[kind, found["id"]] = found
        return found

    def handle(self, method, path, body):
        missing = (404, {"error": {"type": "record-not-found"}})
        kind, *rest = path.split("/")
        if path == "users/me":
            return 200, {"data": {"username": USER, "email": "SECRET@example.com"}}
        if (method, path) == ("POST", "actors"):
            self.bodies["actor"] = body
            if self.taken:
                self.add("actors", name=body["name"], **self.taken)
                return 409, {"error": {"type": "actor-name-not-unique"}}
            return 201, {"data": self.add("actors", name=body["name"], description=body["description"],
                                          isPublic=self.public or body["isPublic"])}
        found = self.objects.get((kind, rest[0]))
        if kind == "actors" and "~" in rest[0]:
            user, name = rest[0].split("~")
            found = next((one for (key, _), one in self.objects.items() if key == kind and one["name"] == name), None)
        if not found:
            return missing
        if rest[1:] in (["runs"], ["builds"]):
            children = f"actor-{rest[1]}"
            if method == "GET":
                hidden = self.hide_runs and rest[1] == "runs"
                return 200, {"data": {"items": [
                    one for (key, _), one in self.objects.items() if key == children and one["actId"] == found["id"] and not hidden]}}
            self.bodies[rest[1]] = body
            storages = {key: self.add(kind) for kind, key in check.STORAGES} if rest[1] == "runs" else {}
            made = self.add(children, status="READY", actId=found["id"], **{key: one["id"] for key, one in storages.items()})
            for storage in storages.values():
                storage.update(actRunId=made["id"], actId=found["id"])
            return 201, {"data": made}
        if rest[1:] == ["abort"]:
            found["status"] = found["status"] if self.stuck else "ABORTED"
        elif rest[1:] and rest[1] in check.RUN_PARTS.values():
            # The run knows its storages, whatever its other answers say.
            [(part, key)] = [pair for pair in check.STORAGES if check.RUN_PARTS[pair[0]] == rest[1]]
            return (200, {"data": self.objects[part, found[key]]}) if (part, found[key]) in self.objects else missing
        elif rest[1:] == ["log"]:
            return 200, self.log
        elif rest[1:] == ["items"]:
            self.polls += 1
            return 200, self.rows if self.polls > self.late_rows else []
        elif method == "DELETE" and found.get("status") in ("READY", "RUNNING"):
            return 400, {"error": {"type": "cannot-delete-running-run"}}
        elif method == "DELETE":
            del self.objects[kind, found["id"]]
            if kind == "actors":
                # Builds go with their Actor. Runs are left, so that the check has to delete them itself.
                self.objects = {key: one for key, one in self.objects.items()
                                if key[0] != "actor-builds" or one["actId"] != found["id"]}
            return 204, ""
        elif found.get("status") in ("READY", "RUNNING"):
            ending = self.run if kind == "actor-runs" else self.build
            found["status"] = ending if found["status"] == "RUNNING" else "RUNNING"
        return 200, {"data": found}


class CheckTests(unittest.TestCase):
    maxDiff = None

    def start(self, platform, files=None, token=TOKEN, api=None):
        self.addCleanup(platform.close)
        process = subprocess.Popen(
            [sys.executable, "-I", "-B", str(SCRIPTS / "platform_browser_pages.py")],
            env={"APIFY_TOKEN": token, "CHECK_OFFLINE_API": api or f"http://127.0.0.1:{platform.server.server_port}"},
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        process.stdin.write(archive(files or actor_files()))
        process.stdin.close()
        process.stdin = None
        return process

    def finish(self, platform, process, left=()):
        """The lines of the check. Nothing may stay behind, and nothing secret may be printed."""
        out, errors = (text.decode() for text in process.communicate(timeout=60))
        self.assertEqual(errors, "")
        self.assertNotIn("SECRET", out)
        self.assertNotIn(USER, out)
        self.assertEqual(sorted(kind for kind, _ in platform.objects), sorted(left))
        self.assertLessEqual(platform.tokens, {f"Bearer {TOKEN}"})
        self.assertLessEqual(sum(bool(re.match(r"POST actors/\w+/runs", call)) for call in platform.calls), 1)
        self.assertFalse([call for call in platform.calls if call.startswith("PUT") or "redirected" in call])
        lines = out.splitlines()
        self.assertEqual(process.returncode, 0 if lines[-1:] == DONE else 1)
        return lines

    def verify(self, left=(), files=None, token=TOKEN, api=None, **options):
        platform = Platform(**options)
        return self.finish(platform, self.start(platform, files, token, api), left), platform

    def test_a_private_actor_runs_once_and_everything_is_deleted(self):
        lines, platform = self.verify()
        self.assertEqual(lines, [*START, *WORK, *CLEANUP, *DONE])
        actor, files = platform.bodies["actor"], actor_files()
        self.assertRegex(actor["name"], f"^{NAME}$")
        self.assertIs(actor["isPublic"], False)
        self.assertEqual(actor["actorPermissionLevel"], "LIMITED_PERMISSIONS")
        self.assertRegex(actor["description"], "^Temporary check [0-9a-f]{32}$")
        self.assertEqual(set(actor) - {"name", "description", "isPublic", "actorPermissionLevel", "versions"}, set())
        del files[".actorignore"]
        [version] = actor["versions"]
        self.assertEqual({one["name"]: one["content"] for one in version["sourceFiles"]}, files)
        self.assertEqual(platform.bodies["runs"], {"startUrls": [{"url": "https://quotes.toscrape.com/js/"}], "maxRequests": 2})

    def test_the_input_has_to_match_the_schema_of_the_actor(self):
        self.assertTrue(check.check_source(actor_files()))
        name = ".actor/input_schema.json"

        def changed(change):
            files = actor_files()
            schema = json.loads(files[name])
            change(schema)
            return {**files, name: json.dumps(schema)}

        for change in (
            lambda schema: schema["required"].append("proxy"),
            lambda schema: schema["properties"].update(maxPages=schema["properties"].pop("maxRequests")),
            lambda schema: schema["properties"]["maxRequests"].update(maximum=1),
            lambda schema: schema["properties"]["startUrls"]["items"]["properties"]["url"].update(pattern="^http://"),
            lambda schema: schema["properties"]["startUrls"].update(type="string"),
        ):
            lines, platform = self.verify(files=changed(change))
            self.assertRegex(lines[0], "^FAIL source: ")
            self.assertEqual((lines[1:], platform.calls), (["FAILED"], []))
        files = actor_files()
        files[".actor/dataset_schema.json"] = files[".actor/dataset_schema.json"].replace('"text": {', '"body": {')
        self.assertEqual(self.verify(files=files)[0][1:], ["FAILED"])

    def test_only_text_that_javascript_wrote_on_the_start_page_passes(self):
        def rows(text, url=check.START_URL):
            return [{"url": url, "text": text}]

        for bad, reason in (
            ([], "the dataset is empty"),
            (rows(HTML), "the text is the source of the page"),
            # The same data without a word of the code around it, and the page before the script ran.
            (rows(f"author Albert Einstein text {QUOTE}"), "the quotes that JavaScript writes are missing"),
            (rows("Quotes to Scrape\nLogin\nNext →"), "the quotes that JavaScript writes are missing"),
            # The home page has the same quotes in its HTML.
            (rows(RENDERED, HOME), "expected the start page once"),
            ([*rows("Quotes to Scrape"), *rows(RENDERED, HOME)], "the quotes that JavaScript writes are missing"),
            (rows(RENDERED) * 2, "expected the start page once"),
            ([*GOOD, *rows(RENDERED, HOME + "login")], "more pages than allowed"),
            ([*rows(RENDERED), *rows("", "https://example.com/")], "a page of another site"),
            ([{"url": check.START_URL}], "unexpected answer"),
            ({"error": TOKEN}, "the dataset is empty"),
        ):
            with self.subTest(reason=reason, bad=bad):
                lines, _ = self.verify(rows=bad)
                self.assertEqual(lines, [*START, *WORK[:-1], f"FAIL javascript-text: {reason}", *CLEANUP, "FAILED"])

    def test_rows_that_show_up_late_are_read_again(self):
        self.assertEqual(self.verify(late_rows=2)[0][-1:], DONE)

    def test_a_failed_run_says_why_in_words_of_the_actor(self):
        files = {**actor_files(), ".actor/words.blood": 'fail Error { message: "Words of the test" }'}
        log = f"2027-01-02T00:00:00Z {TOKEN}\n2027-01-02T00:00:01Z Words of the test\nsomething else"
        for ending in ("FAILED", "TIMED-OUT", "ABORTED"):
            lines, _ = self.verify(files=files, run=ending, rows=[], log=log)
            self.assertEqual(lines, [*START, *WORK[:3], f"FAIL run: the run ended as {ending}", "NOTE the Actor said: Words of the test",
                                     "FAIL javascript-text: the dataset is empty", *CLEANUP, "FAILED"])

    def test_a_run_that_failed_is_no_pass_even_with_the_text(self):
        lines, _ = self.verify(run="FAILED")
        self.assertIn("PASS javascript-text", lines)
        self.assertEqual(lines[-1], "FAILED")

    def test_nothing_runs_without_a_private_actor_and_a_build(self):
        lines, platform = self.verify(public=True)
        self.assertEqual(lines, [*START, "FAIL create-private-actor: the Actor is not private", "PASS delete-actor", "FAILED"])
        self.assertFalse([call for call in platform.calls if call.startswith("POST actors/")])
        lines, platform = self.verify(build="FAILED")
        self.assertEqual(lines, [*START, WORK[0], "FAIL build: the build ended as FAILED", "PASS stop-build", "PASS delete-actor", "FAILED"])
        self.assertNotIn("runs", platform.bodies)

    def test_a_refused_actor_ends_the_check_at_once(self):
        """An Actor that has the name already isn't touched, and not even looked at."""
        for options, status in ((dict(taken=dict(isPublic=False)), 409), (dict(taken=dict(isPublic=True)), 409),
                                (dict(faults={"POST actors": [403]}), 403), (dict(faults={"POST actors": [302]}), 302)):
            lines, platform = self.verify(**options, left=("actors",) if "taken" in options else ())
            self.assertEqual(lines, [*START, f"FAIL create-private-actor: HTTP {status}", "FAILED"])
            self.assertEqual(platform.calls, ["GET users/me", "POST actors"])

    def test_an_actor_of_somebody_else_is_never_adopted(self):
        for answer in (0, 500, {"data": {}}):
            for description in ({}, dict(description="Temporary check"), dict(description=None)):
                faults = {"POST actors": [answer]}
                platform = Platform(faults=faults, taken=dict(isPublic=False, **description))
                if answer == 500:
                    # Somebody else made it before, and the answer hides that.
                    handle, platform.taken = platform.handle, None
                    platform.handle = lambda method, path, body: (200, {"data": {"id": "foreign", "name": "x", **description}}) \
                        if "~" in path else handle(method, path, body)
                lines = self.finish(platform, self.start(platform), left=() if answer == 500 else ("actors",))
                self.assertEqual(lines[2], "FAIL create-private-actor: another Actor has this name")
                self.assertRegex(lines[3], rf"^FAIL find-actor: another Actor has this name \({NAME}\)$")
                self.assertEqual(lines[4:], ["FAILED"])
                self.assertFalse([call for call in platform.calls if call.startswith("DELETE") or call.startswith("POST actors/")])

    def test_lost_answers_leave_nothing_behind(self):
        for answer in (0, {"data": {}}, {"data": {"id": "../users/me"}}, {"data": None}, []):
            reason = "no answer" if answer == 0 else "unexpected answer"
            for fault, line in (("POST actors", "PASS create-private-actor"), (r"POST actors/\w+/builds", f"FAIL build: {reason}"),
                                (r"POST actors/\w+/runs", f"FAIL start-run: {reason}")):
                with self.subTest(fault=fault, answer=answer):
                    active = {name: "RUNNING" for name in ("build", "run") if fault.endswith(f"{name}s")}
                    lines, platform = self.verify(faults={fault: [answer]}, **active)
                    self.assertIn(line, lines)
                    self.assertEqual(lines[-1:], DONE if fault == "POST actors" else ["FAILED"])
                    for kind in ("build", "run"):
                        if fault.endswith(f"{kind}s"):
                            # Nobody waited for it, so it is still active.
                            self.assertTrue([call for call in platform.calls if re.match(rf"POST actor-{kind}s/\w+/abort", call)])
        for fault in (r"DELETE actor-runs/\w+", r"DELETE datasets/\w+", r"DELETE actors/\w+"):
            self.assertEqual(self.verify(faults={fault: [0]})[0][-1:], DONE)

    def test_a_run_without_its_storages_is_no_pass(self):
        def edit(call, found):
            if "runs" in call and isinstance(found, dict):
                for _, key in check.STORAGES:
                    found["data"].pop(key, None)
            return found

        lines, _ = self.verify(edit=edit, left=RUN_DATA)
        self.assertEqual(lines[:-3], [*START, *WORK[:-1], "FAIL javascript-text: a storage is unknown", CLEANUP[0]])
        self.assertRegex(lines[-3], r"^FAIL delete-run-data: a storage is unknown \(run actorruns\w+\)$")

    def swapped(self, kind, key, when, left=None, faults=None, **fields):
        """A run whose answers name a storage of somebody else. `when` gets the number of the answer, from 0."""
        answers = []

        def edit(call, found):
            if re.fullmatch(r"POST actors/\w+/runs|GET actor-runs/\w+", call) and isinstance(found, dict) and "data" in found:
                if when(len(answers)):
                    found["data"][key] = "foreign"
                answers.append(call)
            return found

        platform = Platform(edit=edit, others=[(kind, {"id": "foreign", **fields})], faults=faults)
        lines = self.finish(platform, self.start(platform), left=left or [kind, "actor-runs", kind])
        self.assertIn((kind, "foreign"), platform.objects)
        self.assertFalse([call for call in platform.calls if re.match(rf"DELETE {kind}/foreign|GET {kind}/foreign/items", call)])
        self.assertEqual(lines[-2:], ["PASS delete-actor", "FAILED"])
        self.assertRegex(lines[-3], r"^FAIL delete-run-data: .* \(run actorruns\w+\)$")
        return lines[-3].split(": ")[1].split(" (")[0]

    def test_a_storage_that_only_some_answers_name_is_never_deleted(self):
        for kind, key in check.STORAGES:
            # The start, the first look at the run, the wait for it, and the two looks of the cleanup.
            for number in range(5):
                for fields in ({}, dict(actRunId=None, actId=None)):
                    with self.subTest(kind=kind, number=number, fields=fields):
                        # At the last look the real storages are gone already.
                        left = [kind, "actor-runs"] if number == 4 else None
                        reason = self.swapped(kind, key, lambda count, number=number: count == number, left, **fields)
                        self.assertEqual(reason, "the API named different storages for the run")

    def test_a_storage_that_all_answers_name_has_to_prove_itself(self):
        for kind, key in check.STORAGES:
            for fields, reason in (
                ({}, "the answer is about something else"),
                (dict(actRunId=None), "the answer is about something else"),
                (dict(actId=None), "the answer is about something else"),
                (dict(actRunId=None, actId=None), "the run doesn't confirm this storage"),
            ):
                # Wrong 404s delay the answer, and they prove nothing.
                for hidden in (0, 1, 3):
                    with self.subTest(kind=kind, fields=fields, hidden=hidden):
                        faults = {rf"GET {kind}/foreign": [404] * hidden}
                        self.assertEqual(self.swapped(kind, key, lambda count: True, faults=faults, **fields), reason)
            faults = {rf"GET {kind}/foreign": [404] * 20}
            self.assertEqual(self.swapped(kind, key, lambda count: True, faults=faults), "can't tell whose storage it is")

    def test_the_run_confirms_a_storage_without_a_link(self):
        def edit(call, found):
            if re.fullmatch(r"GET (datasets|key-value-stores|request-queues)/\w+", call) and "data" in found:
                found["data"].update(actRunId=None, actId=None)
            return found

        lines, platform = self.verify(edit=edit)
        self.assertEqual(lines[-1:], DONE)
        for part in check.RUN_PARTS.values():
            self.assertTrue([call for call in platform.calls if re.fullmatch(rf"GET actor-runs/\w+/{part}", call)])
        # Without that confirmation nothing is deleted.
        lines, platform = self.verify(edit=edit, faults={r"GET actor-runs/\w+/key-value-store": [404] * 9}, left=("actor-runs", "key-value-stores"))
        self.assertRegex(lines[-3], r"^FAIL delete-run-data: the run doesn't confirm this storage \(run \w+\)$")

    def test_a_start_that_could_not_be_checked_still_counts(self):
        """Its answer names other storages than the run does later."""
        platform = Platform(others=[("datasets", {"id": "foreign"})], faults={r"GET actor-runs/\w+": [500] * 4}, edit=lambda call, found: (
            {"data": {**found["data"], "defaultDatasetId": "foreign"}} if re.fullmatch(r"POST actors/\w+/runs", call) else found))
        lines = self.finish(platform, self.start(platform), left=["datasets", "datasets", "actor-runs"])
        self.assertIn("FAIL start-run: HTTP 500", lines)
        self.assertRegex(lines[-3], r"^FAIL delete-run-data: the API named different storages for the run \(run \w+\)$")

    def test_an_answer_that_names_something_of_somebody_else(self):
        """The ID in an answer is only a hint. What the check really made is found and deleted."""
        for kind, fault in (("actors", "POST actors"), ("actor-builds", r"POST actors/\w+/builds"), ("actor-runs", r"POST actors/\w+/runs")):
            platform = Platform(others=[(kind, {"id": "foreign"})], faults={fault: [{"data": {"id": "foreign"}}]})
            lines = self.finish(platform, self.start(platform), left=[kind])
            self.assertEqual(list(platform.objects), [(kind, "foreign")])
            self.assertFalse([call for call in platform.calls if re.match(r"(DELETE|POST) .*foreign", call)])
            # The Actor is found by its name and marker, and then the check can go on.
            self.assertEqual(lines[-1:], DONE if kind == "actors" else ["FAILED"])
        # The same with the name of this check, but not its marker.
        platform = Platform(taken=dict(id="foreign", isPublic=False), faults={"POST actors": [{"data": {"id": "foreign"}}]})
        lines = self.finish(platform, self.start(platform), left=["actors"])
        self.assertRegex(lines[3], rf"^FAIL find-actor: another Actor has this name \({NAME}\)$")
        self.assertFalse([call for call in platform.calls if re.match("(DELETE|POST) .*foreign", call)])

    def test_a_list_that_names_something_of_somebody_else(self):
        def edit(call, found):
            return {"data": {"items": [{"id": "foreign"}]}} if re.fullmatch(r"GET actors/\w+/runs", call) else found

        platform = Platform(others=[("actor-runs", {"id": "foreign"})], faults={r"POST actors/\w+/runs": [{"data": {"id": "foreign"}}]}, edit=edit)
        lines = self.finish(platform, self.start(platform), left=["actors", "actor-builds", "actor-runs", *RUN_DATA])
        self.assertRegex(lines[-2], rf"^FAIL find-run: the answer is about something else \({NAME}, maybe run foreign\)$")
        self.assertFalse([call for call in platform.calls if re.match("(DELETE|POST) .*foreign", call)])

    def test_only_a_404_means_gone(self):
        for kind, left in (("datasets", ["datasets", "actor-runs"]), ("key-value-stores", ["key-value-stores", "actor-runs"]),
                           ("request-queues", ["request-queues", "actor-runs"]), ("actor-runs", ["actor-runs"]), ("actors", ["actors", "actor-builds"])):
            for answer in ({"data": None}, {"data": []}, {}, [], None, {"data": {}}, {"data": {"id": "foreign"}}):
                deleting = []

                def edit(call, found):
                    if re.fullmatch(rf"DELETE {kind}/\w+", call):
                        deleting.append(call)
                    return answer if deleting and re.fullmatch(rf"GET {kind}/\w+", call) else found

                with self.subTest(kind=kind, answer=answer):
                    platform = Platform(edit=edit)
                    handle = platform.handle
                    # The deletion says 404 and does nothing.
                    platform.handle = lambda method, path, body: (404, {}) if method == "DELETE" and path.startswith(f"{kind}/") \
                        else handle(method, path, body)
                    lines = self.finish(platform, self.start(platform), left=left)
                    area = "delete-actor" if kind == "actors" else "delete-run-data"
                    self.assertTrue([line for line in lines if re.match(f"FAIL {area}: (unexpected answer|the answer is about something else) ", line)])

    def test_success_needs_the_run_and_the_text(self):
        """Whatever the steps return, only an explicit success of both is one."""
        for broken in ("finish_run", "read_rows", "start_run", "create_actor", "build_actor"):
            report, mine = check.Report(), check.Mine(None, USER)
            steps = {name: lambda *_: True for name in ("finish_run", "read_rows", "start_run", "create_actor", "build_actor")}
            quiet = mock.patch.object(sys, "stdout", io.StringIO())
            with quiet, mock.patch.multiple(check, print_reasons=lambda *_: None, **steps):
                self.assertIs(check.run_check(report, mine, {}), True)
                for nothing in (None, {}, "SUCCEEDED"):
                    with mock.patch.object(check, broken, lambda *_, found=nothing: found):
                        self.assertIs(check.run_check(report, mine, {}), False)

    def test_a_known_run_is_deleted_even_if_the_api_hides_it(self):
        self.assertEqual(self.verify(hide_runs=True)[0][-1:], DONE)
        # The first two reads are the wait for the run, and the next ones belong to the cleanup.
        for hidden in (1, 3, 20):
            lines, _ = self.verify(faults={r"GET actor-runs/\w+": [None, None] + [404] * hidden})
            self.assertEqual(lines[-1:], DONE)
        # A wrong 404 to a deletion counts for nothing while the object can still be read.
        self.assertEqual(self.verify(faults={r"DELETE (datasets|actor-runs|actors)/\w+": [404] * 3})[0][-1:], DONE)
        # The state can't be read, but the deletion can be checked.
        self.assertEqual(self.verify(faults={r"GET actor-runs/\w+": [None, None] + [500] * 4})[0][-1:], DONE)
        # Neither can be checked.
        lines, _ = self.verify(faults={r"GET actor-runs/\w+": [None, None] + [500] * 8}, left=("actor-runs",))
        self.assertRegex(lines[-3], r"^FAIL delete-run-data: HTTP 500 \(run actorruns\w+\)$")

    def test_a_run_that_cannot_be_stopped_is_named(self):
        lines, platform = self.verify(run="RUNNING", faults={
            r"GET actor-runs/\w+": [None, 404], r"POST actor-runs/\w+/abort": [500]}, stuck=True, left=("actor-runs",))
        self.assertEqual(lines[5], "FAIL run: missing")
        self.assertRegex(lines[-3], r"^FAIL delete-run-data: HTTP 400 \(run actorruns\w+\)$")

    def test_an_unclear_start_that_stays_unclear_keeps_the_actor(self):
        start = r"POST actors/\w+/runs"
        for options, reason in ((dict(hide_runs=True, faults={start: [0]}), "can't tell whether one started, so the Actor stays"),
                                (dict(faults={start: [0], r"GET actors/\w+/runs": [500] * 4}), "HTTP 500")):
            lines, platform = self.verify(**options, left=("actors", "actor-builds", *RUN_DATA))
            self.assertEqual(lines[:-2], [*START, *WORK[:2], "FAIL start-run: no answer", "PASS stop-build"])
            self.assertRegex(lines[-2], rf"^FAIL find-run: {reason} \({NAME}\)$")
            self.assertFalse([call for call in platform.calls if call.startswith("DELETE")])
        # A clear refusal started nothing.
        lines, _ = self.verify(faults={start: [402]})
        self.assertEqual(lines[4:], ["FAIL start-run: HTTP 402", "PASS stop-build", "PASS delete-actor", "FAILED"])

    def test_an_actor_that_may_exist_is_named(self):
        lines, _ = self.verify(faults={"POST actors": [500]})
        self.assertEqual(lines[2], "FAIL create-private-actor: HTTP 500")
        self.assertRegex(lines[3], rf"^FAIL find-actor: can't tell whether one was made \({NAME}\)$")

    def test_a_failed_deletion_fails_and_says_where_to_look(self):
        lines, platform = self.verify(faults={r"DELETE datasets/\w+": [500] * 4}, left=("actor-runs", "datasets"))
        self.assertRegex(lines[-3], r"^FAIL delete-run-data: HTTP 500 \(run actorruns\w+\)$")
        self.assertIn(("actor-runs", lines[-3].split()[-1][:-1]), platform.objects)
        self.assertEqual(lines[-2:], ["PASS delete-actor", "FAILED"])
        lines, _ = self.verify(faults={r"DELETE actors/\w+": [500] * 4}, left=("actor-builds", "actors"))
        self.assertRegex(lines[-2], rf"^FAIL delete-actor: HTTP 500 \({NAME}\)$")
        # Two failures are made up for by the third try.
        self.assertEqual(self.verify(faults={r"DELETE actors/\w+": [500, 429]})[0][-1:], DONE)

    def test_an_interrupted_check_cleans_up(self):
        for number in (signal.SIGINT, signal.SIGTERM):
            platform = Platform(run="RUNNING")
            process = self.start(platform)
            deadline = time.monotonic() + 30
            while not any(call.startswith("GET actor-runs/") for call in platform.calls) and time.monotonic() < deadline:
                time.sleep(0.01)
            process.send_signal(number)
            lines = self.finish(platform, process)
            self.assertEqual(lines, [*START, *WORK[:3], "FAIL interrupted", *CLEANUP, "FAILED"])

    def test_a_bad_token_or_address_sends_nothing(self):
        for token in ("", "two words", TOKEN + "\n"):
            lines, platform = self.verify(token=token)
            self.assertEqual(lines, [START[0], "FAIL token: APIFY_TOKEN is empty or has a character that no token has", "FAILED"])
            self.assertEqual(platform.calls, [])
        for api in ("http://127.0.0.1:1@example.com", "https://example.com"):
            self.assertEqual(self.verify(api=api)[0][1:], ["FAIL token: the offline API is not on loopback", "FAILED"])
        lines, platform = self.verify(faults={"GET users/me": [401] * 4})
        self.assertEqual(lines, [START[0], "FAIL token: HTTP 401", "FAILED"])

    def test_this_image_can_check_certificates(self):
        self.assertTrue(ssl.create_default_context().verify_mode is ssl.CERT_REQUIRED)
        self.assertTrue(list(Path(ssl.get_default_verify_paths().capath).iterdir()))


# Each pretend tool notes its arguments and whether it can see the token.
TOOL = """#!/bin/sh
echo "${0##*/} token=${APIFY_TOKEN:+yes} $*" >> "$STATE/calls"
"""
DIRNAME = TOOL + 'exec /usr/bin/dirname "$@"\n'
GIT = TOOL + """case "$1" in
    rev-parse) cat "$STATE/head" ;;
    status) cat "$STATE/changes" ;;
    archive) echo archive ;;
esac
"""
ENGINE = TOOL + """case "$1" in
    build) echo image ;;
    run) cat; echo "$APIFY_TOKEN" >&2; exit "$CHECK_STATUS" ;;
esac
"""


class LauncherTests(unittest.TestCase):
    head = "a" * 40

    def launch(self, *arguments, token=TOKEN, changes="", status=0):
        with tempfile.TemporaryDirectory() as work:
            root, state, tools = (Path(work) / name for name in ("checkout", "state", "tools"))
            for folder in (root / "scripts", state, tools):
                folder.mkdir(parents=True)
            shutil.copy(SCRIPTS / "platform-browser-pages.sh", root / "scripts")
            for path, text in ((tools / "git", GIT), (tools / "engine", ENGINE), (tools / "dirname", DIRNAME), (root / "scripts/test.sh", TOOL)):
                path.write_text(text)
                path.chmod(0o755)
            (state / "head").write_text(self.head + "\n")
            (state / "changes").write_text(changes)
            (state / "calls").touch()
            done = subprocess.run(
                ["bash", "-x", root / "scripts/platform-browser-pages.sh", *arguments], capture_output=True, text=True, timeout=30,
                env={"PATH": f"{tools}:{os.environ['PATH']}", "STATE": str(state), "CONTAINER_ENGINE": "engine",
                     "APIFY_TOKEN": token, "CHECK_STATUS": str(status)})
            calls = (state / "calls").read_text().splitlines()
            self.assertNotIn(TOKEN, done.stdout + done.stderr + "".join(calls))
            # Every command that the script starts is noted here, except for bash itself.
            self.assertTrue(calls[0].startswith("dirname "))
            self.assertEqual([call for call in calls if " token= " not in call], [call for call in calls if call.startswith("engine token=yes run ")])
            return done, [call for call in calls if not call.startswith("dirname ")]

    def test_only_the_check_gets_the_token(self):
        done, calls = self.launch("--live", self.head)
        self.assertEqual((done.returncode, done.stdout), (0, "archive\n"))
        self.assertEqual([call.split()[:3] for call in calls if not call.startswith("git")], [
            ["test.sh", "token=", "platform"], ["engine", "token=", "build"], ["engine", "token=yes", "run"]])
        self.assertIn(f"git token= archive {self.head} -- actors/browser-pages", calls)
        self.assertIn(" -e APIFY_TOKEN -v ", next(call for call in calls if " run " in call))

    def test_the_offline_tests_never_see_the_token(self):
        done, calls = self.launch("--test")
        self.assertEqual((done.returncode, calls), (0, ["test.sh token= platform"]))

    def test_anything_else_is_refused(self):
        for arguments, options in (((), {}), (("--live",), {}), (("--live", "b" * 40), {}), (("--live", self.head, "more"), {}),
                                   (("--live", self.head), dict(token="")),
                                   (("--live", self.head), dict(changes="?? actors/browser-pages/new.blood\n"))):
            done, calls = self.launch(*arguments, **options)
            self.assertEqual(done.returncode, 2)
            self.assertFalse([call for call in calls if not call.startswith("git")])

    def test_it_ends_like_the_check(self):
        done, _ = self.launch("--live", self.head, status=1)
        self.assertEqual(done.returncode, 1)
        self.assertNotIn("Look in Console for Actors", done.stdout)
        for status in (125, 137):
            done, _ = self.launch("--live", self.head, status=status)
            self.assertEqual(done.returncode, status)
            self.assertIn("blood-browser-pages-check-", done.stderr)


if __name__ == "__main__":
    unittest.main()
