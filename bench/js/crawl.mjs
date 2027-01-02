import { CheerioCrawler } from '@crawlee/cheerio';
import { log, LogLevel, MemoryStorageBackend } from '@crawlee/core';

const [, , startUrl, workers] = process.argv;
const concurrency = Number(workers);
if (!startUrl || !Number.isSafeInteger(concurrency) || concurrency < 1) {
    throw new Error('Usage: crawl.mjs URL CONCURRENCY');
}

log.setLevel(LogLevel.OFF);

const crawler = new CheerioCrawler({
    minConcurrency: concurrency,
    maxConcurrency: concurrency,
    initialConcurrency: concurrency,
    maxRequestRetries: 0,
    storageBackend: new MemoryStorageBackend(),
    // Crawlee 4 always has a session pool. Like the Rust client, skip saving response cookies.
    saveResponseCookies: false,
    retryOnBlocked: false,
    respectRobotsTxtFile: false,
    async requestHandler({ request, $, enqueueLinks }) {
        const name = $('h1').first().text();
        const price = $('span.price').first().text();
        process.stdout.write(`${request.url}\t${name}\t${price}\n`);
        await enqueueLinks({ selector: 'a[href]', strategy: 'same-hostname' });
    },
});

const stats = await crawler.run([startUrl]);
if (stats.requestsFailed) throw new Error(`${stats.requestsFailed} failed requests`);
