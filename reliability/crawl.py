"""The crawlee-python counterpart of examples/fault_probe.blood: same job, same rows.

Everything that the job doesn't name keeps Crawlee's default, the session pool included.
"""
import asyncio
import json
import logging
import sys
import time
from datetime import timedelta

from crawlee import ConcurrencySettings
from crawlee.crawlers import BasicCrawlingContext, BeautifulSoupCrawler, BeautifulSoupCrawlingContext
from crawlee.storage_clients import MemoryStorageClient


def emit(**row) -> None:
    sys.stdout.write(json.dumps(row) + "\n")


def first_text(soup, selector):
    found = soup.select_one(selector)
    return found.get_text() if found else None


async def main(job) -> None:
    logging.disable(logging.CRITICAL)
    workers = job.get("concurrency", 1)
    crawler = BeautifulSoupCrawler(
        concurrency_settings=ConcurrencySettings(
            min_concurrency=workers, max_concurrency=workers, desired_concurrency=workers),
        storage_client=MemoryStorageClient(),
        max_request_retries=job.get("maxRetries", 3),
        navigation_timeout=timedelta(milliseconds=job.get("timeoutMs", 1000)),
        **({"request_handler_timeout": timedelta(milliseconds=job["handlerTimeoutMs"])} if "handlerTimeoutMs" in job else {}),
        max_requests_per_crawl=job.get("maxRequests"),
        max_crawl_depth=job.get("maxDepth"),
        respect_robots_txt_file=job.get("respectRobots", False),
        configure_logging=False,
    )
    # Saved rows go through push_data, because Crawlee drops those of a failed attempt.
    @crawler.router.default_handler
    async def save(context: BeautifulSoupCrawlingContext) -> None:
        request = context.request
        if "/fail-first/" in request.url and request.retry_count == 0:
            raise RuntimeError("first attempt")
        await context.push_data(dict(
            event="page", url=request.url, loadedUrl=request.loaded_url, status=context.http_response.status_code,
            title=first_text(context.soup, "title"), end=first_text(context.soup, "#end"), retries=request.retry_count))
        await context.enqueue_links(strategy="same-hostname")
        if "/fail-last/" in request.url and request.retry_count == 0:
            raise RuntimeError("first attempt, after saving")
        slow_s = job.get("handlerTimeoutMs", 0) / 1000 * 2.5
        if "/slow-always/" in request.url or ("/slow-first/" in request.url and request.retry_count == 0):
            await asyncio.sleep(slow_s)
        if "/busy-first/" in request.url and request.retry_count == 0:
            time.sleep(slow_s)

    @crawler.failed_request_handler
    async def note_failed(context: BasicCrawlingContext, error: Exception) -> None:
        emit(event="failed", url=context.request.url, retries=context.request.retry_count,
             error=f"{type(error).__name__}: {error}"[:300])

    stats = await crawler.run(job["urls"])
    async for row in (await crawler.get_dataset()).iterate_items():
        emit(**row)
    emit(event="stats", finished=stats.requests_finished, failed=stats.requests_failed,
         retries=sum(n * count for n, count in enumerate(stats.retry_histogram)))


if __name__ == "__main__":
    asyncio.run(main(json.loads(sys.argv[1])))
