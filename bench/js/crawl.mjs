import { mkdtempSync } from 'node:fs';

import { CheerioCrawler } from '@crawlee/cheerio';
import { Configuration, log, LogLevel } from '@crawlee/core';

const [, , startUrl, workers] = process.argv;
const concurrency = Number(workers);
if (!startUrl || !Number.isSafeInteger(concurrency) || concurrency < 1) {
    throw new Error('Usage: crawl.mjs URL CONCURRENCY');
}

log.setLevel(LogLevel.OFF);
const config = new Configuration({
    persistStorage: false,
    storageClientOptions: { localDataDirectory: mkdtempSync('/tmp/crawlee-js-') },
});

const crawler = new CheerioCrawler({
    minConcurrency: concurrency,
    maxConcurrency: concurrency,
    autoscaledPoolOptions: { desiredConcurrency: concurrency },
    maxRequestRetries: 0,
    // Pin 3.x because 4.x removed this switch. All clients run without session pools.
    useSessionPool: false,
    persistCookiesPerSession: false,
    retryOnBlocked: false,
    respectRobotsTxtFile: false,
    async requestHandler({ request, $, enqueueLinks }) {
        const name = $('h1').first().text();
        const price = $('span.price').first().text();
        process.stdout.write(`${request.url}\t${name}\t${price}\n`);
        await enqueueLinks({ selector: 'a[href]', strategy: 'same-hostname' });
    },
}, config);

const stats = await crawler.run([startUrl]);
if (stats.requestsFailed) throw new Error(`${stats.requestsFailed} failed requests`);
