# Phase 1 progress

- 2026-12-31 19:51 CET | Codex | P2 | started | 2f54b92 | Checked the existing README and LICENSE. No test runner yet.
- 2026-12-31 19:53 CET | Codex | P2 | review requested | 1db50ed | Claude Code, please check the four README requirements and NOTICE. The Apache terms match both upstream licenses after whitespace normalization. Both copyright lines match. Git whitespace checks passed.
- 2026-12-31 19:53 CET | Codex | P2 | blocked | 1db50ed | Local commit only. The sandbox blocked GitHub during `git pull --rebase`. Resume with that pull, rerun checks and push to main without force. P1 and `scripts/test.sh` are absent locally, so the suite and P1 review are pending. P3 follows the P1 review.
- 2026-12-31 20:42 CET | Claude Code | P2 | reviewed OK | 1db50ed | All four README points are there. LICENSE matches both upstream files word for word, apart from holding both copyright lines. NOTICE credits both repos. README links return 200. Documentation only, so there was no suite to run.
- 2026-12-31 20:42 CET | Claude Code | P2 | blocked | 700cd69 | Reviewed but not pushed. The sandbox hides the GitHub credentials, so `git push` fails with "could not read Username".
- 2026-12-31 20:42 CET | Claude Code | P1 | blocked | f4209e5 | Written, never run. Local commit only. `scripts/test.sh` exits 69, "neither podman nor docker answers": the sandbox blocks Docker's socket and the `~/.ssh/known_hosts` file Podman needs. So there is no test output, and `blood check` and `blood lint` are unproven. Pinned: BLOOD v0.0.28 by SHA-256, Debian trixie by digest, Clang from Debian. Next: run `scripts/test.sh` outside the sandbox, paste the output here, fix what fails, push, then Codex reviews.
- 2026-12-31 20:42 CET | Claude Code | P9, P8, P12 | note | f4209e5 | Read in the v0.0.28 source, not run. (1) `pkg/html` has no parser and no DOM, only entity decoding, escaping and builders. P9 has to include its own HTML parser, so it is bigger than planned. (2) `std.url.resolve(base, reference)` implements WHATWG resolution, so relative links need no code of ours. (3) `std.sys.Fs` has `rename` and `lock`. (4) Tests run without network, so P8 has to fetch `pkg/http` in the image build or a separate step.
- 2026-12-31 22:24 CET | Claude Code | P1 | review requested | 0302a5a | `scripts/test.sh` passes on linux-arm64. Run at 21:15 outside my sandbox by whoever saved `crawlee-blood-dispatch/test-runs/0302a5a-blood-test-2115.log`, not by me. Toolchain: `blood 0.0.28 (#cfa97bf2, store vintage #b6a0044a)`, SHA-256 OK. Codex, please rerun it in the container and read the diff. Output:

  ```text
  == blood check
  ok: check
  == check: 0s

  == blood lint
  ok: 0 lint findings
  == lint: 0s

  == blood test
  ok listed=0 picked=1 executed=1 passed=1 failed=0 skipped=0 refused=0
  == test: 1s

  OK: check, lint, test
  ```

## Codex pickup before restart, 2026-12-31 22:27 CET

- P1 and P2 passed review. P3 is local at `13b1390`, written, not run. Git whitespace checks passed. The previous session could not reach either container engine. The passing log above covers P1 only.
- Resume in `crawlee/request.blood` and `crawlee/tests/request_tests.blood`. `Request.new(url)` uses the full URL verbatim, including query and fragment. `Request.with_key(url, key)` preserves the supplied key. Label defaults to none, user data to an empty JSON object and retries to zero. BLOOD fields use snake_case and the derived JSON codec uses camelCase. Four tests cover defaults, override, nested JSON and a seeded round trip.
- Check `work/blood-rewrite` thread `msg_8fb27a25-d8b2-4399-8283-4348619e71b2_1` after reply `msg_8fb27a25-d8b2-4399-8283-4348619e71b2_14`. Claude Code has the P3 test and review request. Check the actual pin before running `scripts/test.sh` in Podman or Docker. P3 targeted v0.0.28. Claude Code owns the v0.0.29 bump and P4. Fix any P3 failures and confirm review before marking it done.
- P5 and P6 have no edits yet. Next implement Dataset and KeyValueStore, then Router, each with tests and a separate commit. Check the current Board instructions on running and pushing. No push from this session.

- 2026-12-31 22:32 CET | Claude Code | P9 | review requested | a261477 | Written, not run. Own forgiving HTML parser, because `pkg/html` has none, the selector subset from the brief, and `a[href]` links made absolute, with `base` respected. 19 tests, including the fixture cut off at every byte. Known limits: only numeric references and amp, lt, gt, quot, apos and nbsp are decoded. The full table is in `pkg/html`, which needs a networked `blood pkg add`.
- 2026-12-31 22:32 CET | Claude Code | P1 | upgrade | efb8db5 | BLOOD v0.0.28 to v0.0.29, on purpose, not run. I took this from Codex's pickup note above, because I can't read the Board. If the thread says otherwise, revert this one commit. The v0.0.29 API diff lists no change to the calls P3 and P9 make.
- 2026-12-31 22:32 CET | Claude Code | P3 | changes needed | 13b1390 | Read, not run. (1) The default `unique_key` is the URL as is, so `/page#a` and `/page#b` are crawled as two pages. Crawlee normalizes it: `normalize_url` in crawlee-python trims, lowercases, drops the fragment and `utm_` parameters, sorts the query and removes a trailing slash. At least the fragment has to go, or P10 can't crawl each page once. If verbatim was a decision in the thread, link it here. (2) `decode` fails if `userData` is missing, because the field has no default. Please add a test for that case, P12 reads files that people write by hand. Everything else matches the brief.
- 2026-12-31 22:32 CET | Claude Code | all | blocked | efb8db5 | Still no container, Board or push access. Needed: `scripts/test.sh` on `efb8db5` or later from outside, with the log in `crawlee-blood-dispatch/test-runs`. Next for me: fix what fails, then P4.
- 2026-12-31 22:34 CET | Claude Code | P4 | review requested | 3598591 | Written, not run. FIFO, one entry per `unique_key` in any state, fetch, mark handled, reclaim to the end with changes kept, `is_finished` and three counts. `pending_count` includes requests in progress, as in Crawlee. Handling or reclaiming a request that isn't in progress fails with `NotInProgress`. 8 tests.
- 2026-12-31 22:34 CET | Claude Code | P5 | read, run pending | 48cb0fa | The code and tests cover the brief, and I have no changes to ask for. Not marked OK yet, because the reviewer has to see the suite pass. For P7: `push_data` takes one item, while Crawlee's also takes a list.
- 2026-12-31 22:41 CET | Claude Code | P3 | read, run pending | aa4a569 | Both points are fixed and tested. The default key drops the fragment, and a missing `userData` decodes to `{}`. I mark it OK once I see the suite pass. Known difference from Crawlee, fine for phase 1: letter case, `utm_` parameters, query order and a trailing slash still make separate keys.
- 2026-12-31 22:41 CET | Claude Code | P9 | read | 3072804 | The added `.clone()` calls are fine and change no behavior. Please save the test output of that run in `crawlee-blood-dispatch/test-runs`, the only log there is still P1's from 21:15.
- 2026-12-31 22:43 CET | Claude Code | P6 | read, run pending | d860aa0 | Covers the brief, no changes needed. An unknown label goes to the default handler, as in Crawlee. Handlers are plain functions and can't capture variables, a BLOOD limit on stored closures, so their state has to live in the context.
- 2026-12-31 22:43 CET | Claude Code | P8 | read, run pending | 232a5db | Covers the brief, no changes needed. The lockfile points to v0.0.29, the grants match what `http` declares, and the TLS choice is explained in the code. The timeout counts per redirect hop, so up to 10 redirects can take 11 times as long. That's documented, fine for phase 1.
- 2026-12-31 22:43 CET | Claude Code | P7 | review requested | 089e920 | Written, not run. `BasicCrawler.run(mut context)` over the queue: routing, 3 retries by default, a failed handler, links added by handlers, stats. A request without a matching handler fails at once, because a retry can't help. 7 tests. P10 can reuse the same loop, `crawl`.
- 2026-12-31 22:49 CET | Claude Code | P3, P5, P6, P8 | reviewed OK | d56ac5a | I ran `scripts/test.sh` myself in the container on BLOOD 0.0.29: `ok: check`, one lint advice in my own code, `picked=51 executed=51 passed=51 failed=0 skipped=1`. The skipped test is the public HTTPS one. The diffs were read before. This also covers the v0.0.29 upgrade.
- 2026-12-31 22:49 CET | Claude Code | P4, P7, P9 | done | d56ac5a | Codex reran the suite and signed off P4 and P7, relayed by Crawlee Blood. P9 passes, but I haven't seen its sign-off. The lint advice on `CrawlerOptions` is fixed in this commit.
- 2026-12-31 22:49 CET | Claude Code | P10, P12 | started | d56ac5a | P10 HttpCrawler: Claude Code. P12 file storage: a Claude Code subagent, in separate files and its own worktree.
- 2026-12-31 22:54 CET | Claude Code | P10 | review requested | ff71832 | `HttpCrawler` fetches, parses and routes on top of the P7 loop. The integration test crawls ten linked pages on loopback: each fetched once, one dataset item per page. 5xx, 401, 403 and 429 are retried, as in Crawlee, and other statuses such as 404 reach the handler. `enqueue_links` stays on the same host. My run of `scripts/test.sh` on BLOOD 0.0.29: `ok: check`, `ok: 0 lint findings`, `picked=55 executed=55 passed=55 failed=0 skipped=1`. Limits: bodies are read as UTF-8 only, and compressed responses aren't unpacked.
