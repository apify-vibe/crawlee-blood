"""Run actors/browser-pages once on the Apify platform. Start it with scripts/platform-browser-pages.sh --live.

Reads the Actor's files as a tar archive from stdin. Prints only fixed words, HTTP status codes, the random name of
the temporary Actor, the ID of its run, and messages that the Actor's own source contains. Only the lines about the
start of Chromium have other text in them, and of that only the words in `WORDS`.
"""
import json
import os
import re
import secrets
import signal
import sys
import tarfile
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

PREFIX = "blood-browser-pages-check-"
START_URL = "https://quotes.toscrape.com/js/"
MAX_PAGES = 2
INPUT = {"startUrls": [{"url": START_URL}], "maxRequests": MAX_PAGES}
# The HTML of this page has the quotes only as data in a script, with the author before the text. The script
# writes the text first and then "by" and the author, so this sequence exists only after it ran.
RENDERED = re.compile(r"It cannot be changed without changing our thinking\.\W*by Albert Einstein")
SOURCE = ("var data", "document.write", "<script", "<span")

# How the lines in the Actor's log start that have a part of Chromium's stderr. The first one only announces a second
# start without the sandbox. Each of the others ends the run, after a second start if there was an announcement.
RETRY = "Chromium nested sandbox unavailable ("
STARTUP = (RETRY, "Chromium exited before DevTools was ready: ", "Timed out waiting for Chromium DevTools: ",
           "Invalid Chromium DevTools port: ")
# What the Actor says if the announced start didn't happen, and what it says only after one.
NOT_STARTED = {"Could not create Chromium fallback profile directory", "Could not launch Chromium fallback"}
STARTED = {"Could not read Chromium fallback DevTools port"}
# The same after any start that worked.
RENDERED_PAGES = {"No pages rendered", "Some pages failed or were postponed"}
# The last line of every run that got as far as its rows.
SAVED = re.compile("Items saved: [0-9]+")
# The platform puts the time before each line.
TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.]+Z ")
DETAIL_BYTES = 512
# What can be printed of Chromium's stderr. A list of bad words would never be complete, because a secret can be
# encoded in any way. These words can't carry one. The errors of Linux are added below.
WORDS = set("""
about abort aborted access address after allocate allocation already and apparmor are argument as at audit available bad
base baseline be because been before binary bpf browser bus but by call can cannot cap capabilities capability cc check
child chrome chromium chroot clone closed code command config configuration configured connect connection content context
core correctly could crash crashpad create created credentials data dbus debug denied descriptor dev device devtools
directory disable disabled display does due dump dumped early egl empty enable enabled env errno error exec execve exist exists
exit exited exits expected fail failed failure fatal fault fd fdinfo file files filter filters flag font fontconfig for
fork found from function generic gl gpu handler has have headless heap helper home host icu if illegal impl implemented in
info init initialization initialize initialized input instruction int invalid is it kernel kill killed launch launched
launcher launching left lib libraries library limit limits line linux listening load loading locale lock logging main make
many map memory missing mode mount move must namespace namespaces net network new newnet newns newpid newuser no not null
object of on only oom open opening operation option or out output owned ozone pak parent parse path permission permitted
pid platform policy port posix prctl preload prematurely privileged proc process profile ptrace read reason received
required resource resources restricted root run running runtime sandbox sandboxed seccomp segmentation self server service
services set setting setuid shared shm shutdown signal singleton snapshot so socket space stack start started starting
startup status stop stopped such suid supported sure symbol sys syscall sysctl system task terminated the thread threads
timed timeout tls tmp to too trace trap type unable unavailable undefined unexpected unknown unprivileged unshare unsupported
unusable usable use user userns users using usr utility value var version wait waitpid warning was wayland when with without
write zygote
""".split()) | {word for number in range(1, 134) for word in re.findall("[a-z]{2,}", os.strerror(number).lower())}

ENDED = {"SUCCEEDED", "FAILED", "ABORTED", "TIMED-OUT"}
STORAGES = (("datasets", "defaultDatasetId"), ("key-value-stores", "defaultKeyValueStoreId"),
            ("request-queues", "defaultRequestQueueId"))
MEMORY_MB = 4096
RUN_LIMIT_S = 300
BUILD_LIMIT_S = 1800
# The names of the storages below actor-runs/ID/.
RUN_PARTS = {"datasets": "dataset", "key-value-stores": "key-value-store", "request-queues": "request-queue"}
# Only the tests set this. The launcher doesn't pass it on.
OFFLINE = os.environ.get("CHECK_OFFLINE_API", "")
PAUSE_S = 0.01 if OFFLINE else 3
WAIT_S = 0 if OFFLINE else 30
STOP_LIMIT_S = 1 if OFFLINE else 120


class Failed(Exception):
    """Carries a reason that is safe to print."""


class Missing(Failed):
    """The API answered 404. Nothing else counts as absent."""


# The API answered in a form that nobody expected. The message could quote it.
UNEXPECTED = (KeyError, TypeError, AttributeError, ValueError)


def expect(ok, reason):
    if not ok:
        raise Failed(reason)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


class Api:
    def __init__(self, token):
        if OFFLINE and not re.fullmatch(r"http://127\.0\.0\.1:\d+", OFFLINE):
            raise Failed("the offline API is not on loopback")
        self.base, self.token = OFFLINE or "https://api.apify.com", token
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)

    def call(self, method, path, body=None):
        """Status and body. Status 0 means that no complete answer came, so the outcome is unknown."""
        request = urllib.request.Request(f"{self.base}/v2/{path}", method=method)
        request.add_header("Authorization", f"Bearer {self.token}")
        if body is not None:
            request.data = json.dumps(body).encode()
            request.add_header("Content-Type", "application/json")
        try:
            with self.opener.open(request, timeout=WAIT_S + 30) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, b""
        except Exception:
            return 0, b""

    def read(self, path):
        """The decoded answer. Reads have no side effects, so they are tried again."""
        for attempt in range(4):
            time.sleep(PAUSE_S * attempt)
            status, raw = self.call("GET", path)
            if status == 404:
                raise Missing("missing")
            if status == 200:
                try:
                    return json.loads(raw)
                except ValueError:
                    status = 0
        raise Failed(f"HTTP {status}" if status else "no answer")

    def find(self, path):
        """The object in the answer, or None only for 404."""
        try:
            answer = self.read(path)
        except Missing:
            return None
        found = answer.get("data") if isinstance(answer, dict) else None
        expect(isinstance(found, dict), "unexpected answer")
        return found


def is_id(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[A-Za-z0-9]{1,64}", value))


class Mine:
    """What this check made. Nothing else is changed or deleted, whatever ID an answer has.

    The Actor proves itself by its random name and marker, a build or a run by that Actor, and a storage by that run.
    """
    def __init__(self, api, user):
        self.api, self.user = api, user
        self.name = PREFIX + secrets.token_hex(8)
        # Nobody else knows this, so an Actor that has it as its description is from here.
        self.marker = f"Temporary check {secrets.token_hex(16)}"
        # The IDs of "actors", "actor-builds" and "actor-runs" that proved to be ours.
        self.ids = {}
        # For which of them it isn't known whether something was made.
        self.unclear = set()
        # The answer to the start of a run. It proves nothing by itself.
        self.started = {}
        # Everything that proved to be ours at least once, as pairs of kind and ID.
        self.proven = set()
        self.storages, self.conflicts = {}, set()

    def look(self, kind, found_id, query=""):
        """An object by its ID, or None for 404. Fails if it isn't that object or isn't ours."""
        found = self.api.find(f"{kind}/{found_id}{query}")
        if found is None:
            return None
        if kind == "actors":
            ours = found.get("name") == self.name and found.get("description") == self.marker
        elif kind in ("actor-builds", "actor-runs"):
            ours = found.get("actId") == self.ids["actors"]
        else:
            # Both can be empty, but neither can name something else.
            ours = (found.get("actId") in (None, self.ids["actors"])
                    and found.get("actRunId") in (None, self.ids["actor-runs"]))
        expect(ours and found.get("id") == found_id, "the answer is about something else")
        if kind in RUN_PARTS and found.get("actRunId") is None:
            # Then the run itself has to say so.
            named = self.api.find(f"actor-runs/{self.ids['actor-runs']}/{RUN_PARTS[kind]}")
            expect(named and named.get("id") == found_id, "the run doesn't confirm this storage")
        if kind == "actor-runs":
            self.note_storages(found)
        self.proven.add((kind, found_id))
        return found

    def own(self, kind, found_id):
        """Notes an ID once the API has shown that it is ours. Returns the object."""
        expect(is_id(found_id), "unexpected answer")
        found = self.look(kind, found_id)
        expect(found, "missing")
        self.ids[kind] = found_id
        self.unclear.discard(kind)
        return found

    def note_storages(self, run):
        """The first ID counts. Another one later means that one of the two is wrong, and nobody knows which."""
        for _, key in STORAGES:
            if is_id(run.get(key)) and self.storages.setdefault(key, run[key]) != run[key]:
                self.conflicts.add(key)

    def agree(self, keys):
        expect(not self.conflicts & set(keys), "the API named different storages for the run")

    def storage(self, key):
        self.agree([key])
        expect(key in self.storages, "a storage is unknown")
        return self.storages[key]

    def listed(self, kind):
        """The IDs of the builds or runs of the Actor."""
        part = kind.removeprefix("actor-")
        found = self.api.find(f"actors/{self.ids['actors']}/{part}?desc=1&limit=10")
        expect(found and isinstance(found.get("items"), list), "unexpected answer")
        return [item["id"] for item in found["items"]]


class Report:
    failed = False

    def check(self, area, work, where=""):
        """Runs one step and prints its line. Returns what the step returned, or None if it failed."""
        try:
            value = work()
        except Failed as error:
            reason = str(error)
        except UNEXPECTED:
            reason = "unexpected answer"
        else:
            print("PASS", area, flush=True)
            return value
        self.failed = True
        print("FAIL", f"{area}: {reason}", *([f"({where})"] if where else []), flush=True)
        return None


def read_files(stream):
    """The Actor's files by name, except the one that only `apify push` reads."""
    files, folder = {}, "actors/browser-pages/"
    with tarfile.open(fileobj=stream, mode="r|") as archive:
        for entry in archive:
            if entry.isfile() and entry.name.startswith(folder) and not entry.name.endswith("/.actorignore"):
                files[entry.name.removeprefix(folder)] = archive.extractfile(entry).read().decode()
    return files


def check_source(files):
    """Stops before anything is created if the Actor no longer takes this input or returns these fields."""
    expect({".actor/Dockerfile", ".actor/main.blood", "workspace.blood", "package.lock"} <= set(files), "a file is missing")
    schema = json.loads(files[".actor/input_schema.json"])
    fields = schema["properties"]
    urls, limit = fields["startUrls"], fields["maxRequests"]
    item = urls["items"]
    expect(set(schema.get("required", [])) <= set(INPUT) <= set(fields), "the input has other fields")
    expect(urls["type"] == "array" and urls.get("minItems", 0) <= 1 <= urls.get("maxItems", 1)
           and item["properties"]["url"]["type"] == "string" and set(item.get("required", [])) <= {"url"}
           and re.search(item["properties"]["url"].get("pattern", ""), START_URL), "startUrls has another form")
    expect(limit["type"] == "integer" and limit.get("minimum", 1) <= MAX_PAGES <= limit.get("maximum", MAX_PAGES),
           "maxRequests has another form")
    rows = json.loads(files[".actor/dataset_schema.json"])["fields"]["properties"]
    expect(all(rows[name]["type"] == "string" for name in ("url", "text")), "the rows have another form")
    return True


def check_rows(rows):
    """Fails unless the start page has text that only its JavaScript writes."""
    expect(isinstance(rows, list) and rows, "the dataset is empty")
    expect(len(rows) <= MAX_PAGES, "more pages than allowed")
    expect(all(urlsplit(row["url"])[:2] == urlsplit(START_URL)[:2] for row in rows), "a page of another site")
    # The home page shows the same quotes without JavaScript, so no other page counts.
    texts = [" ".join(row["text"].split()) for row in rows if row["url"] == START_URL]
    expect(len(texts) == 1, "expected the start page once")
    expect(not any(mark in texts[0] for mark in SOURCE), "the text is the source of the page")
    expect(RENDERED.search(texts[0]), "the quotes that JavaScript writes are missing")
    return True


def wait_for(mine, kind, limit_s):
    """Polls a build or a run until it has ended."""
    deadline = time.monotonic() + limit_s
    while time.monotonic() < deadline:
        found = mine.look(kind, mine.ids[kind], f"?waitForFinish={WAIT_S}")
        expect(found, "missing")
        if found["status"] in ENDED:
            return found
        time.sleep(PAUSE_S)
    raise Failed("timed out")


def create(mine, kind, path, body=None):
    """Makes something once and notes its ID. A second try could make it twice."""
    # Before the request, because an interrupt can come at any time.
    mine.unclear.add(kind)
    status, raw = mine.api.call("POST", path, body)
    if 300 <= status < 500 and status != 408:
        # The API refused, so there is nothing to look for.
        mine.unclear.discard(kind)
    expect(status == 201, f"HTTP {status}" if status else "no answer")
    answer = json.loads(raw)["data"]
    if kind == "actor-runs" and is_id(answer["id"]):
        mine.started = answer
    mine.own(kind, answer["id"])


def adopt_actor(mine):
    """Finds the Actor after an unclear answer. One without the marker belongs to somebody else."""
    for attempt in range(4):
        time.sleep(PAUSE_S * attempt)
        found = mine.api.find(f"actors/{mine.user}~{mine.name}")
        if found:
            expect(found.get("description") == mine.marker, "another Actor has this name")
            mine.own("actors", found.get("id"))
            return True
    return False


def create_actor(mine, files):
    version = {"versionNumber": "0.1", "buildTag": "latest", "sourceType": "SOURCE_FILES",
               "sourceFiles": [{"name": path, "format": "TEXT", "content": text} for path, text in sorted(files.items())]}
    try:
        create(mine, "actors", "actors", {
            "name": mine.name, "description": mine.marker, "isPublic": False,
            "actorPermissionLevel": "LIMITED_PERMISSIONS", "versions": [version]})
    except (Failed, *UNEXPECTED):
        if "actors" not in mine.unclear or not adopt_actor(mine):
            raise
    found = mine.look("actors", mine.ids["actors"])
    expect(found, "missing")
    # A public Actor is still ours, so the cleanup deletes it.
    expect(found["isPublic"] is False, "the Actor is not private")
    return True


def build_actor(mine):
    create(mine, "actor-builds", f"actors/{mine.ids['actors']}/builds?version=0.1&tag=latest")
    status = wait_for(mine, "actor-builds", BUILD_LIMIT_S)["status"]
    expect(status == "SUCCEEDED", f"the build ended as {status}")
    return True


def start_run(mine):
    query = f"memory={MEMORY_MB}&timeout={RUN_LIMIT_S}&build=latest"
    create(mine, "actor-runs", f"actors/{mine.ids['actors']}/runs?{query}", INPUT)
    mine.note_storages(mine.started)
    return True


def finish_run(mine):
    run = wait_for(mine, "actor-runs", RUN_LIMIT_S + 60)
    expect(run["status"] == "SUCCEEDED", f"the run ended as {run['status']}")
    return True


def read_rows(mine):
    """The rows can show up in the API a little after the run has ended."""
    dataset = mine.storage("defaultDatasetId")
    expect(mine.look("datasets", dataset), "missing")
    for attempt in range(4):
        time.sleep(PAUSE_S * attempt)
        rows = mine.api.read(f"datasets/{dataset}/items?format=json&limit=10")
        if rows:
            break
    return check_rows(rows)


def harmless(text, token, user):
    """The known words in a text, with ? for everything else, and at most `DETAIL_BYTES` long."""
    def squeeze(value):
        return re.sub("[^a-z0-9]", "", value.lower())

    text = re.sub(rf"(?i)(?<![a-z0-9]){re.escape(user)}(?![a-z0-9])", "?", text)
    shown, before, numbers = [], "", 0
    for part in re.findall(r"""[\s:/.,()\[\]|=_"'!-]|[^\s:/.,()\[\]|=_"'!-]+""", text):
        # SetuidSandboxHost is three words. One unknown piece hides all of them.
        pieces = re.findall("[A-Z]+(?![a-z])|[A-Z]?[a-z]+|.", part, re.DOTALL)
        if part.isspace():
            shown.append(" ")
            continue
        if re.fullmatch(r"""[:/.,()\[\]|=_"'!-]""", part) or all(piece.lower() in WORDS for piece in pieces):
            shown.append(part)
        elif before in ("code", "signal", "status") and re.fullmatch("[0-9]{1,3}", part) and not numbers:
            # One number can't carry anything.
            numbers += 1
            shown.append(part)
        else:
            shown.append("?")
        before = part
    text = re.sub(r"\?(?:[^A-Za-z0-9|]*\?)+", "?", "".join(shown))
    # In case the token itself is made of such words.
    body, left = squeeze(token.removeprefix("apify_api_")), squeeze(text)
    size = min(8, len(body))
    if any(body[at:at + size] in left for at in range(len(body) - size + 1)):
        return "?"
    return text[:DETAIL_BYTES].strip()


def read_log(mine, files, succeeded):
    """The lines of the log without their times, those of them that are whole, and whether the log has its end.

    The end can show up a little after the run, and an answer can lack lines that an earlier one had.
    """
    known = {text for path, source in files.items() if path.endswith((".blood", ".c"))
             for text in re.findall(r'(?:message: |fprintf\(stderr, )"([A-Za-z0-9 ,.\'-]+)(?:\\n)?"', source)}
    seen, whole = {}, set()
    for attempt in range(4):
        time.sleep(PAUSE_S * attempt)
        status, raw = mine.api.call("GET", f"actor-runs/{mine.ids['actor-runs']}/log")
        if status == 200:
            found = [TIME.sub("", line, count=1) for line in raw.decode(errors="replace").split("\n")]
            seen.update(dict.fromkeys(found))
            # Only a line break shows that nothing is missing. The last line of an answer can be cut off.
            whole.update(found[:-1])
        lines = [line for line in seen if line and not any(other != line and other.startswith(line) for other in seen)]
        if succeeded:
            complete = any(SAVED.fullmatch(line) for line in whole)
        else:
            complete = any(line in known or line.startswith(STARTUP[1:]) for line in whole)
        if complete:
            break
    return lines, sorted(known & whole), complete


def second_start(lines, said, succeeded, complete):
    """What the log proves about a start of Chromium without its sandbox."""
    announced = any(line.startswith(RETRY) for line in lines)
    if NOT_STARTED & set(said):
        return "the Actor wanted to start Chromium again without it, but that start failed"
    if STARTED & set(said) or announced and (
            succeeded or RENDERED_PAGES & set(said) or any(line.startswith(STARTUP[1:]) for line in lines)):
        return "the Actor started Chromium again without it"
    if announced:
        return "the Actor announced a second start without it, but the log doesn't show whether it happened"
    return "no second start without it" if complete else "unknown, because the log is not complete"


def print_log(mine, files, succeeded):
    """What the Actor said, and how Chromium started. The run and its log are deleted afterwards."""
    lines, said, complete = read_log(mine, files, succeeded)
    for text in said:
        print("NOTE the Actor said:", text, flush=True)
    for line in [line for line in lines if line.startswith(STARTUP)][:len(STARTUP)]:
        start = next(start for start in STARTUP if line.startswith(start))
        detail = line.removeprefix(start).removesuffix("); retrying non-root inside container boundary")
        print(f"NOTE {start.rstrip(' (:')}:", harmless(detail, mine.api.token, mine.user), flush=True)
    print("NOTE sandbox:", second_start(lines, said, succeeded, complete), flush=True)


def run_check(report, mine, files):
    """True only if the run succeeded and its dataset has the text that JavaScript wrote."""
    for area, work in (("create-private-actor", lambda: create_actor(mine, files)),
                       ("build", lambda: build_actor(mine)), ("start-run", lambda: start_run(mine))):
        if report.check(area, work) is not True:
            return False
    print(f"NOTE run {mine.ids['actor-runs']}: its log is in Console until the cleanup", flush=True)
    ended = report.check("run", lambda: finish_run(mine))
    print_log(mine, files, ended is True)
    shown = report.check("javascript-text", lambda: read_rows(mine))
    return ended is True and shown is True


def delete(mine, kind, found_id):
    """Deletes one object of ours. Gone means an answer to the deletion and then a 404."""
    for attempt in range(4):
        time.sleep(PAUSE_S * attempt)
        # A 404 can be wrong, so it stops nothing that proved to be ours before. It proves nothing either.
        if mine.look(kind, found_id) or (kind, found_id) in mine.proven:
            break
    else:
        raise Failed("can't tell whose storage it is")
    if kind == "actor-runs":
        # The run leads to its storages, so it stays if that look has raised a doubt about them.
        mine.agree(key for _, key in STORAGES)
    for attempt in range(4):
        time.sleep(PAUSE_S * attempt)
        status, _ = mine.api.call("DELETE", f"{kind}/{found_id}")
        if (200 <= status < 300 or status == 404) and mine.look(kind, found_id) is None:
            return True
    raise Failed(f"HTTP {status}" if status >= 300 else "can't tell whether it is gone")


def stop(mine, kind):
    """Ends our build or run, if the API finds it."""
    for attempt in range(3):
        time.sleep(PAUSE_S * attempt)
        found = mine.look(kind, mine.ids[kind])
        if found:
            if found["status"] not in ENDED:
                mine.api.call("POST", f"{kind}/{mine.ids[kind]}/abort")
                wait_for(mine, kind, STOP_LIMIT_S)
            return


def stop_build(mine):
    """A build that isn't found needs nothing, because builds go with their Actor."""
    if "actor-builds" not in mine.ids:
        builds = mine.listed("actor-builds")
        if not builds:
            return True
        mine.own("actor-builds", builds[0])
    stop(mine, "actor-builds")
    return True


def find_run(mine):
    """Only after an unclear answer to the start."""
    for attempt in range(4):
        time.sleep(PAUSE_S * attempt)
        runs = mine.listed("actor-runs")
        if runs:
            expect(len(runs) == 1, "more than one run")
            mine.own("actor-runs", runs[0])
            if mine.started.get("id") == runs[0]:
                mine.note_storages(mine.started)
            return True
    raise Failed("can't tell whether one started, so the Actor stays")


def delete_run(mine):
    """The run and its storages, even if the API doesn't find the run any more."""
    try:
        stop(mine, "actor-runs")
    except (Failed, *UNEXPECTED):
        # Apify refuses to delete a run that is still active, so the deletion below finds out.
        pass
    problem = None
    for kind, key in STORAGES:
        try:
            delete(mine, kind, mine.storage(key))
        except Failed as error:
            problem = problem or error
    # The run goes last, and only if the rest is gone, because it leads to its storages.
    if problem:
        raise problem
    return delete(mine, "actor-runs", mine.ids["actor-runs"])


def clean_up(report, mine):
    if "actors" in mine.unclear:
        def find():
            expect(adopt_actor(mine), "can't tell whether one was made")
            return True

        report.check("find-actor", find, mine.name)
    if "actors" not in mine.ids:
        return
    if "actor-builds" in mine.ids or "actor-builds" in mine.unclear:
        report.check("stop-build", lambda: stop_build(mine), mine.name)
    if "actor-runs" in mine.unclear:
        maybe = f", maybe run {mine.started['id']}" if mine.started else ""
        if report.check("find-run", lambda: find_run(mine), mine.name + maybe) is not True:
            return
    if "actor-runs" in mine.ids:
        report.check("delete-run-data", lambda: delete_run(mine), f"run {mine.ids['actor-runs']}")
    report.check("delete-actor", lambda: delete(mine, "actors", mine.ids["actors"]), mine.name)


def user_name(api):
    name = api.find("users/me")["username"]
    expect(re.fullmatch(r"[A-Za-z0-9_.-]+", name), "unexpected answer")
    return name


def interrupt(*_):
    raise KeyboardInterrupt


def main():
    signal.signal(signal.SIGTERM, interrupt)
    # A signal inside the HTTP client can make Python print a warning with its own traceback.
    sys.unraisablehook = lambda *_: None
    # Nothing else in this process needs it.
    token = os.environ.pop("APIFY_TOKEN", "")
    report, passed = Report(), False

    def read_actor():
        files = read_files(sys.stdin.buffer)
        check_source(files)
        return files

    def connect():
        # A line break would end up in an error message of the HTTP client.
        expect(re.fullmatch(r"[\x21-\x7e]+", token), "APIFY_TOKEN is empty or has a character that no token has")
        api = Api(token)
        return api, user_name(api)

    files = report.check("source", read_actor)
    connected = files and report.check("token", connect)
    if connected:
        api, user = connected
        mine = Mine(api, user)
        try:
            passed = run_check(report, mine, files)
        except KeyboardInterrupt:
            report.failed = True
            print("FAIL interrupted", flush=True)
        finally:
            # A second Ctrl+C must not stop this.
            signal.signal(signal.SIGINT, signal.SIG_IGN)
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            clean_up(report, mine)
    passed = passed is True and not report.failed
    print("OK: the Actor ran the JavaScript of the page, and nothing is left behind" if passed else "FAILED", flush=True)
    return 0 if passed else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (Exception, KeyboardInterrupt):
        # A traceback could quote an answer of the API.
        print("FAILED unexpectedly", flush=True)
        sys.exit(1)
