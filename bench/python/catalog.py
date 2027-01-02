"""ORIGIN LIMIT DELAY_MS PATH... from the catalog runner, after it has checked robots.txt."""
import asyncio
import json
import logging
import re
import sys
import time

from crawlee import ConcurrencySettings, Request
from crawlee.crawlers import BasicCrawlingContext, BeautifulSoupCrawler, BeautifulSoupCrawlingContext
from crawlee.http_clients import HttpCrawlingResult, ImpitHttpClient
from crawlee.storage_clients import MemoryStorageClient

AGENT = "CrawleeBlood/1.0 (+https://github.com/apify-vibe/crawlee-blood)"
CHALLENGE = re.compile(rb"captcha|robot check|verify you are human|just a moment|cf-chl-|access denied", re.I)


def emit(**row) -> None:
    print(json.dumps(row), flush=True)


async def main(origin: str, limit: int, delay_ms: int, paths: list[str]) -> None:
    logging.disable(logging.CRITICAL)
    blocked = False
    next_start = 0.0
    sent = set()
    gate = asyncio.Lock()

    class CatalogClient(ImpitHttpClient):
        async def crawl(self, request: Request, **kwargs) -> HttpCrawlingResult:
            nonlocal next_start
            if not delay_ms:
                return await self.send(request, **kwargs)
            # Serialize starts only. A refusal during the wait cancels the next start too.
            async with gate:
                # Let the first response arrive before starting the clock. Impit initializes lazily.
                if not next_start:
                    try:
                        return await self.send(request, **kwargs)
                    finally:
                        next_start = time.monotonic() + delay_ms / 1000
                if not blocked:
                    await asyncio.sleep(max(0.0, next_start - time.monotonic()))
                next_start = time.monotonic() + delay_ms / 1000
            return await self.send(request, **kwargs)

        async def send(self, request: Request, **kwargs) -> HttpCrawlingResult:
            nonlocal blocked
            if blocked:
                raise RuntimeError("Stopped before sending")
            sent.add(request.url)
            result = await super().crawl(request, **kwargs)
            response = result.http_response
            if response.status_code in (403, 429) or CHALLENGE.search(await response.read()):
                blocked = True
                crawler.stop()
                raise RuntimeError(f"Blocked (HTTP {response.status_code})")
            return result

    crawler = BeautifulSoupCrawler(
        parser="html.parser",
        concurrency_settings=ConcurrencySettings(min_concurrency=limit, max_concurrency=limit, desired_concurrency=limit),
        http_client=CatalogClient(follow_redirects=False, browser=None, persist_cookies_per_session=False),
        storage_client=MemoryStorageClient(),
        max_request_retries=0,
        use_session_pool=False,
        retry_on_blocked=False,
        respect_robots_txt_file=False,
        configure_logging=False,
    )

    @crawler.router.default_handler
    async def save(context: BeautifulSoupCrawlingContext) -> None:
        url = context.request.url
        status = context.http_response.status_code
        if status != 200:
            emit(url=url, error=f"HTTP {status}")
            return
        title = context.soup.find("title")
        heading = context.soup.find("h1")
        emit(url=url, loaded=context.request.loaded_url, status=status,
             title=title.get_text() if title else "", heading=heading.get_text() if heading else "")

    @crawler.failed_request_handler
    async def note_failed(context: BasicCrawlingContext, error: Exception) -> None:
        if context.request.url in sent:
            emit(url=context.request.url, error=f"{type(error).__name__}: {error}"[:300])

    await crawler.run([Request.from_url(origin + path, headers={"User-Agent": AGENT}) for path in paths])
    if blocked:
        emit(blocked=True)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4:]))
