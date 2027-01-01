# The launch film

The Crawlee logo, literally in blood: 20 seconds, 1080p, 30 fps, with sound. It's an unofficial
experiment, like the rest of this repository. Made with
[bloodshot](https://github.com/anomalyco/bloodshot), which simulates the liquid, traces the light,
and synthesizes the music.

## Render it

```sh
video/render.sh
```

You need Bash and a running Podman or Docker engine with at least 6 GB of memory. The first run
downloads and compiles the tools, then the render runs without network. It continues where it
stopped if you start it again with the same image. To look at single frames, run `video/render.sh still 72 380`.

The full render took 5,221 seconds (about 87 minutes) with 4 CPUs of an Apple Silicon Mac, in Podman on
Linux arm64. It writes `video/crawlee-in-blood.mp4`, about 40 MB. Other processors haven't been tested.

Everything is pinned in the [Containerfile](Containerfile): Debian by digest, its packages by snapshot,
BLOOD 0.0.29, bloodshot at `b3410cf`, and `wgpu-native` 29.0.1.1. Assets and licenses are listed in
[SOURCES.md](SOURCES.md).

## How it's made

| Time | Scene | File |
|---|---|---|
| 0 to 4 s | A drop falls and hits a pool on the first beat of bar 2 | `film/sims.blood` |
| 4 to 8 s | Blood fills a mould in the shape of the logo | `film/sims.blood`, the calm end in `film/shapes.blood` |
| 8 to 10 s | Drops fly in and become the logo on the beat | `film/shapes.blood` |
| 10 to 17 s | The dripping logo, the title, and the CPU times | `film/shapes.blood` |
| 17 to 18 s | The logo crashes down | `film/sims.blood` |
| 18 to 20 s | The name, and a ring in the blood | `film/shapes.blood` |

Cameras, light, and text are in `film/film.blood`, the music in `film/score.blood`. The music runs
at 120 beats a minute, so a beat is exactly 15 frames. `film/logo.blood` holds the logo's outline and
compares it with the original SVG before every simulation.
