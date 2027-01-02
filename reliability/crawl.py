"""The crawlee-python counterpart of examples/fault_probe.blood: same job, same rows.

Everything that the job doesn't name keeps Crawlee's default, the session pool included.
"""
import asyncio
import base64
import json
import logging
import sys
import time
from datetime import timedelta

from crawlee import ConcurrencySettings, Request
from crawlee.crawlers import BasicCrawlingContext, BeautifulSoupCrawler, BeautifulSoupCrawlingContext
from crawlee.proxy_configuration import ProxyConfiguration
from crawlee.sessions import SessionPool
from crawlee.storage_clients import MemoryStorageClient


def emit(**row) -> None:
    sys.stdout.write(json.dumps(row) + "\n")


def request_of(ask) -> Request:
    payload = base64.b64decode(ask["payloadBase64"]) if "payloadBase64" in ask else ask.get("payload")
    # It has no option to skip the navigation.
    names = {"maxRetries": "max_retries", "noRetry": "no_retry", "useExtendedUniqueKey": "use_extended_unique_key",
             "alwaysEnqueue": "always_enqueue"}
    options = {names[name]: value for name, value in ask.items() if name in names}
    return Request.from_url(ask["url"], method=ask["method"], headers=ask["headers"], payload=payload, **options)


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
        **({"session_pool": SessionPool(max_pool_size=job["sessions"])} if "sessions" in job else {}),
        **({"session_pool": SessionPool(create_session_settings={"blocked_status_codes": job["blockedStatuses"]})}
           if "blockedStatuses" in job else {}),
        proxy_configuration=ProxyConfiguration(proxy_urls=job["proxies"]) if job["proxies"] else None,
        # It has no options for the encoding.
        **({"ignore_http_error_status_codes": job["ignoreStatuses"]} if "ignoreStatuses" in job else {}),
        **({"additional_http_error_status_codes": job["errorStatuses"]} if "errorStatuses" in job else {}),
        **({"retry_on_blocked": job["retryOnBlocked"]} if "retryOnBlocked" in job else {}),
        max_requests_per_crawl=job.get("maxRequests"),
        max_crawl_depth=job.get("maxDepth"),
        respect_robots_txt_file=job.get("respectRobots", False),
        configure_logging=False,
    )
    if job.get("hooks"):
        @crawler.pre_navigation_hook
        async def mark(context) -> None:
            context.request.headers = {**context.request.headers, "X-Test": "hook"}
            if "/hook-fails/" in context.request.url and context.request.retry_count == 0:
                raise RuntimeError("hook")

        @crawler.pre_navigation_hook
        async def mark_twice(context) -> None:
            context.request.headers = {**context.request.headers, "X-Test": context.request.headers["X-Test"] + " twice"}

        @crawler.post_navigation_hook
        async def note(context) -> None:
            await context.push_data(dict(event="extra", url=context.request.url, status=context.http_response.status_code))
            if "/after-fails/" in context.request.url and context.request.retry_count == 0:
                raise RuntimeError("hook")

    # Saved rows go through push_data, because Crawlee drops those of a failed attempt.
    @crawler.router.default_handler
    async def save(context: BeautifulSoupCrawlingContext) -> None:
        request = context.request
        if "/fail-first/" in request.url and request.retry_count == 0:
            raise RuntimeError("first attempt")
        if "extra" in job:
            extra = f"{request.url}-extra"
            binary = {"payload": b"\x00\xffA\x80", "headers": {"Content-Type": "application/octet-stream"}}
            reply = await context.send_request(extra, method=job["extra"], **(binary if job["extra"] == "POST" else {}))
            await context.push_data(dict(event="extra", url=extra, status=reply.status_code))
        await context.push_data(dict(
            event="page", url=request.url, loadedUrl=request.loaded_url, status=context.http_response.status_code,
            title=first_text(context.soup, "title"), end=first_text(context.soup, "#end"), retries=request.retry_count))
        if "/again/" in request.url and "again" not in request.user_data:
            await context.add_requests([Request.from_url(request.url, always_enqueue=True, user_data={"again": True})])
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

    stats = await crawler.run([*job["urls"], *map(request_of, job["requests"])])
    async for row in (await crawler.get_dataset()).iterate_items():
        emit(**row)
    emit(event="stats", finished=stats.requests_finished, failed=stats.requests_failed,
         retries=sum(n * count for n, count in enumerate(stats.retry_histogram)))


if __name__ == "__main__":
    asyncio.run(main(json.loads(sys.argv[1])))
