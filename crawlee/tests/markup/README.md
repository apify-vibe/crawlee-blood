# Markup for the parser tests

`markup_tests.blood` parses every source here, and compares the tree with the one that
Chromium's `DOMParser` builds. `differences.json` lists each source whose tree differs, with
the reason. The test fails if a tree differs that isn't listed, or if a listed one no longer does.

`selector_tests.blood` runs every selector of `selectors.json` on `selectors.html` and the
four real pages, and compares the result with Chromium's `querySelectorAll`. Both
have to accept the valid ones and refuse the malformed ones.

| File | Source | License |
|---|---|---|
| `snippets.json`, `selectors.json`, `selectors.html` | Written for this repository | Apache-2.0 |
| `web-platform-tests.json` | `html/syntax/parsing/resources/*.dat` of [web-platform-tests](https://github.com/web-platform-tests/wpt/tree/8746bafe086e036b5e5be028ac200e4a595ef3d0/html/syntax/parsing/resources), only the input. Left out: fragments, duplicates, and cases that need scripting | [BSD-3-Clause](web-platform-tests.LICENSE.md) |
| `nhc.html` | <https://www.nhc.noaa.gov/>, fetched on 2027-01-01 | US government work, public domain |
| `spc.html` | <https://www.spc.noaa.gov/>, fetched on 2027-01-01 | US government work, public domain |
| `ndbc.html` | <https://www.ndbc.noaa.gov/faq/measdes.shtml>, fetched on 2027-01-01 | US government work, public domain |
| `crawlee-quick-start.html` | <https://crawlee.dev/js/docs/quick-start>, fetched on 2027-01-01 | [Apache-2.0](https://github.com/apify/crawlee/blob/master/LICENSE.md) |

The pages are unchanged, line endings included.
