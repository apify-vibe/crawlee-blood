"""Extract the same URL, name and price fields as the Cheerio benchmark."""

import asyncio
import logging
import sys

from crawlee import ConcurrencySettings
from crawlee.crawlers import BeautifulSoupCrawler, BeautifulSoupCrawlingContext
from crawlee.storage_clients import MemoryStorageClient


async def main(start_url: str, concurrency: int) -> None:
    logging.disable(logging.CRITICAL)
    crawler = BeautifulSoupCrawler(
        parser='html.parser',
        concurrency_settings=ConcurrencySettings(
            min_concurrency=concurrency,
            max_concurrency=concurrency,
            desired_concurrency=concurrency,
        ),
        storage_client=MemoryStorageClient(),
        max_request_retries=0,
        use_session_pool=False,
        retry_on_blocked=False,
        respect_robots_txt_file=False,
        configure_logging=False,
    )

    @crawler.router.default_handler
    async def extract(context: BeautifulSoupCrawlingContext) -> None:
        name = context.soup.select_one('h1').get_text()
        price = context.soup.select_one('span.price').get_text()
        sys.stdout.write(f'{context.request.url}\t{name}\t{price}\n')
        await context.enqueue_links(selector='a[href]', strategy='same-hostname')

    stats = await crawler.run([start_url])
    if stats.requests_failed:
        raise RuntimeError(f'{stats.requests_failed} failed requests')


if __name__ == '__main__':
    asyncio.run(main(sys.argv[1], int(sys.argv[2])))
