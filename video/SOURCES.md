# Sources

Everything in `video/` that this project didn't make itself, and everything the film shows or plays.

| What | Where it's used | Author | License | Source |
|---|---|---|---|---|
| Crawlee logo | The shape of the blood. The path data of `crawlee-logo.svg` is in [`film/logo.blood`](film/logo.blood) | Apify and the Crawlee contributors | Apache-2.0, as part of [apify/crawlee](https://github.com/apify/crawlee). The license doesn't cover the use of trademarks | [`website/static/img/crawlee-logo.svg`](https://github.com/apify/crawlee/blob/bc1cb7b6b3ef964b03ec09c575cbec5dd596ffbd/website/static/img/crawlee-logo.svg) at `bc1cb7b` |
| bloodshot | Modeling, liquid simulation, rendering, and sound synthesis. Downloaded by the image build, not stored here | Anomaly | MIT | [anomalyco/bloodshot](https://github.com/anomalyco/bloodshot/tree/b3410cf13dd76f8be7ca1764714662fd9fe2e0d2) at `b3410cf` |
| Anton Regular | Titles and numbers, [`fonts/Anton-Regular.ttf`](fonts/Anton-Regular.ttf) | Vernon Adams, The Anton Project Authors | SIL Open Font License 1.1, [`fonts/Anton-OFL.txt`](fonts/Anton-OFL.txt) | [google/fonts, `ofl/anton`](https://github.com/google/fonts/tree/cee74d7ca45d66d5c1878c828645c862f2788d2d/ofl/anton) at `cee74d7` |
| Barlow Medium | Small text, [`fonts/Barlow-Medium.ttf`](fonts/Barlow-Medium.ttf) | Jeremy Tribby, The Barlow Project Authors | SIL Open Font License 1.1, [`fonts/Barlow-OFL.txt`](fonts/Barlow-OFL.txt) | [google/fonts, `ofl/barlow`](https://github.com/google/fonts/tree/6d63f9ffb47704699f74fed2aa77f378bd908081/ofl/barlow) at `6d63f9f` |

**Music and sound effects:** made for this film in [`film/score.blood`](film/score.blood). Code synthesizes every sound. No recordings, samples, or loops.

**Pictures:** no stock footage or photos. Every frame is simulated and path traced from the code in [`film/`](film/).

**Numbers on screen:** the CPU times come from [the benchmark at 3334414](../bench/results/2026-12-31T232906Z-3334414a811f.md), 10,000 pages, one request at a time, median of five runs.
