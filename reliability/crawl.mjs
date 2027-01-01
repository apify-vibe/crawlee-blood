// The Crawlee JS counterpart of examples/fault_probe.blood: same job, same rows.
// Everything that the job doesn't name keeps Crawlee's default, the session pool included.
import { mkdtempSync } from 'node:fs';
import { setTimeout as sleep } from 'node:timers/promises';

import { CheerioCrawler } from '@crawlee/cheerio';
import { Configuration, log, LogLevel } from '@crawlee/core';

const job = { concurrency: 1, maxRetries: 3, timeoutMs: 1000, respectRobots: false, ...JSON.parse(process.argv[2]) };
const print = (row) => process.stdout.write(`${JSON.stringify(row)}\n`);
const firstText = ($, selector) => ($ && $(selector).length ? $(selector).first().text() : null);

log.setLevel(LogLevel.OFF);
const config = new Configuration({
    persistStorage: false,
    storageClientOptions: { localDataDirectory: mkdtempSync('/tmp/crawlee-js-') },
});

const crawler = new CheerioCrawler({
    minConcurrency: job.concurrency,
    maxConcurrency: job.concurrency,
    maxRequestRetries: job.maxRetries,
    navigationTimeoutSecs: job.timeoutMs / 1000,
    respectRobotsTxtFile: job.respectRobots,
    ...(job.handlerTimeoutMs === undefined ? {} : { requestHandlerTimeoutSecs: job.handlerTimeoutMs / 1000 }),
    ...(job.maxRequests === undefined ? {} : { maxRequestsPerCrawl: job.maxRequests }),
    ...(job.maxDepth === undefined ? {} : { maxCrawlDepth: job.maxDepth }),
    async requestHandler({ request, response, $, enqueueLinks, pushData }) {
        if (request.url.includes('/fail-first/') && request.retryCount === 0) throw new Error('first attempt');
        await pushData({
            event: 'page',
            url: request.url,
            loadedUrl: request.loadedUrl,
            status: response.statusCode,
            title: firstText($, 'title'),
            end: firstText($, '#end'),
            retries: request.retryCount,
        });
        if ($) await enqueueLinks({ strategy: 'same-hostname' });
        if (request.url.includes('/fail-last/') && request.retryCount === 0) throw new Error('first attempt, after saving');
        const slowMs = (job.handlerTimeoutMs ?? 0) * 2.5;
        if (request.url.includes('/slow-always/') || (request.url.includes('/slow-first/') && request.retryCount === 0)) await sleep(slowMs);
        if (request.url.includes('/busy-first/') && request.retryCount === 0) {
            const end = Date.now() + slowMs;
            while (Date.now() < end);
        }
    },
    failedRequestHandler({ request }, error) {
        print({ event: 'failed', url: request.url, retries: request.retryCount, error: String(error.message).slice(0, 300) });
    },
}, config);

const stats = await crawler.run(job.urls);
(await crawler.getData()).items.forEach(print);
print({ event: 'stats', finished: stats.requestsFinished, failed: stats.requestsFailed, retries: stats.requestsRetries });
