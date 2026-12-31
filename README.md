# Crawlee in BLOOD

This is an unofficial, experimental fork of [Crawlee](https://crawlee.dev) rewritten in [BLOOD](https://blood-lang.org).

> [!WARNING]
> **Don't use this fork in production.** BLOOD's cryptography and TLS are unaudited.
> [BLOOD v0.0.29](https://github.com/anomalyco/blood/tree/v0.0.29) is pre-alpha. BLOOD offers no backward compatibility before 1.0.
> Neither Apify nor the Crawlee team supports this fork.

## Status

Claude Code and Codex are rewriting Crawlee incrementally. Some features may be missing or broken.

See the [local benchmark](bench/README.md) for the workload, results, and instructions to repeat the comparison.

## What it is based on

Crawlee is a web scraping and browser automation library. This repository rewrites its two editions:

- [Crawlee for JavaScript and TypeScript](https://github.com/apify/crawlee)
- [Crawlee for Python](https://github.com/apify/crawlee-python)

If you want a crawler that works today, use one of those.

## License

[Apify](https://apify.com) and its contributors develop Crawlee. This fork keeps Crawlee's [Apache License 2.0](LICENSE) and copyright notices. See [NOTICE](NOTICE) for credits to both upstream projects.

BLOOD is a separate project with its own [license](https://github.com/anomalyco/blood/blob/v0.0.29/LICENSE).
