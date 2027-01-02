# Reliability and parity tests

Both tests run offline in the benchmark image, against a [loopback site](faults.py) that fails on purpose.
The full suite runs short versions of both. Run them alone with

```sh
scripts/test.sh reliability                                  # all of it, as in the full suite
scripts/test.sh reliability checks                           # only the tests of the soak and parity checks
scripts/test.sh reliability soak --seconds 600 --seed 1000   # a long soak
scripts/test.sh reliability soak --seconds 0 --seed 1003     # repeat one round
scripts/test.sh reliability parity                           # only the comparison
scripts/test.sh reliability parity --strict                  # fail if any choice, fix or missing row remains
scripts/test.sh reliability parity --scenario 429 --record   # inspect observed output for matching scenarios
scripts/test.sh reliability parity --scenario POST --compat-scenario POST --record  # also record compat mode
```

## Soak

Each round builds a random site of 250 pages from its seed, and crawls it with [a BLOOD program](../examples/fault_probe.blood).
The seed also picks the concurrency (1 to 64), `run_concurrent` or `run_autoscaled`, robots.txt checks and a request
limit that splits the crawl into many runs.
Pages form a tree, so a lost page also loses everything behind it.

About a third of the pages fail one to three times before they work, and 4% never work. On another 10% the handler
saves the page and its links and then fails, so the retry must not save them twice. The server

- answers with 401, 403, 500, 502, 503 or 504
- doesn't answer, stops in the middle of the headers, or stops in the middle of the body, until the client gives up
- closes or resets the connection, before the answer or in the middle of the body
- ends a body before its `Content-Length`, or a chunked one without the last chunk
- sends markup that browsers have to repair, slow bodies, chunked bodies and bodies that end with the connection

A round passes if

- every page that works was saved once, with its title and the marker at its end
- every page that never works reached `on_failed` once, after all its retries
- the statistics and the retry counts add up to the same numbers
- no page was fetched again after it had worked, except once after a failed handler, and nothing was fetched that no
  page links to
- no connection stayed open past the timeout, and the crawl ended within two minutes

Status 429 isn't part of the soak, because each one pauses the whole crawl. The parity test has it.

## Parity

The [scenarios](scenarios.py) run with BLOOD, Crawlee for Python 1.11.9 and Crawlee for JavaScript 4.0.2.
[parity.json](parity.json) records what each of them does, so the test fails when any of them changes.
Every `"split"` row (where Python and JavaScript disagree) also names `"matches": "python"` or `"matches": "js"`,
and the runner verifies that BLOOD matches that upstream and the two upstreams still disagree.
Every `"compat"` row (where BLOOD keeps a safer default and matches upstream with `crawlee_compat`) records
`"bloodCompat"` alongside `"blood"`, and the runner verifies both default and compat runs (plus `"matches"` when
Python and JavaScript disagree).
[docs/parity.md](../docs/parity.md) lists the differences and is generated from it.

[docs/allowed-differences.md](../docs/allowed-differences.md) is written by hand. Its table has every scenario in which
BLOOD and JavaScript differ, with one of four reasons or as a bug to fix. The runner [reads it](allowed.py) and fails
for a difference that isn't there, for a listed one that is gone, and for a row without an entry that explains it.

To inspect observed output for a subset of scenarios without editing shared files, run
`scripts/test.sh reliability parity --scenario <substr> --record` (`--scenario` is case-insensitive and repeatable).
Pass `--compat-scenario <substr>` with `--record` to also capture BLOOD with `{"compat": true}`.
To check whether any open (`choice`, `fix`, `missing`) differences remain, pass `--strict` (`split` and `compat` pass).

After a wanted change, run `scripts/test.sh reliability parity --record`, update `parity.json` from its output,
explain new differences there, and run `python3 reliability/parity_doc.py > docs/parity.md`. If BLOOD now differs from
JavaScript, or no longer does, change `docs/allowed-differences.md` too.
