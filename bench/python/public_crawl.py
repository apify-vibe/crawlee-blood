"""The Crawlee for Python client of bench/public.py. Same arguments and lines as bench/blood/public.blood."""
import asyncio
import json
import logging
import re
import sys
import time

from crawlee import ConcurrencySettings, Request
from crawlee.crawlers import BasicCrawlingContext, BeautifulSoupCrawler, BeautifulSoupCrawlingContext
from crawlee.http_clients import ImpitHttpClient
from crawlee.storage_clients import MemoryStorageClient


def emit(**row) -> None:
    sys.stdout.write(json.dumps(row) + "\n")


async def main(origin: str, delay_ms: int, paths: list[str]) -> None:
    logging.disable(logging.CRITICAL)
    next_start = started = pages_s = 0.0
    refused = False
    crawler = BeautifulSoupCrawler(
        parser="html.parser",
        concurrency_settings=ConcurrencySettings(min_concurrency=1, max_concurrency=1, desired_concurrency=1),
        # Crawlee's own client. A redirect could lead to another site or to a page that robots.txt forbids.
        http_client=ImpitHttpClient(follow_redirects=False),
        storage_client=MemoryStorageClient(),
        max_request_retries=0,
        use_session_pool=False,
        retry_on_blocked=False,
        # bench/public.py looks the rules up once for all clients.
        respect_robots_txt_file=False,
        configure_logging=False,
    )

    @crawler.pre_navigation_hook
    async def pace(_) -> None:
        nonlocal next_start, started
        if refused:
            raise RuntimeError("not requested, because the site has answered with status 429")
        await asyncio.sleep(max(0.0, next_start - time.monotonic()))
        started = time.monotonic()
        next_start = started + delay_ms / 1000

    @crawler.router.default_handler
    async def save(context: BeautifulSoupCrawlingContext) -> None:
        nonlocal pages_s
        products = len(context.soup.select("article.product_pod"))
        pages_s += time.monotonic() - started
        emit(url=context.request.url, loaded=context.request.loaded_url, status=context.http_response.status_code, products=products)

    @crawler.failed_request_handler
    async def note_failed(context: BasicCrawlingContext, error: Exception) -> None:
        nonlocal pages_s, refused
        if not refused:
            pages_s += time.monotonic() - started
        refused = refused or bool(re.search(r"\b429\b", str(error)))
        emit(url=context.request.url, error=f"{type(error).__name__}: {error}"[:300])

    await crawler.run([Request.from_url(origin + path, headers={"User-Agent": "CrawleeBlood"}) for path in paths])
    emit(pages_ms=round(pages_s * 1000))


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], int(sys.argv[2]), sys.argv[3:]))
