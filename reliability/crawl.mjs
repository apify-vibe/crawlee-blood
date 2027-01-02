// The Crawlee JS counterpart of examples/fault_probe.blood: same job, same rows.
// Everything that the job doesn't name keeps Crawlee's default, the session pool included.
import { setTimeout as sleep } from 'node:timers/promises';

import { CheerioCrawler, SessionPool } from '@crawlee/cheerio';
import { log, LogLevel, MemoryStorageBackend, ProxyConfiguration, serviceLocator } from '@crawlee/core';

const job = { concurrency: 1, maxRetries: 3, timeoutMs: 1000, respectRobots: false, ...JSON.parse(process.argv[2]) };
const print = (row) => process.stdout.write(`${JSON.stringify(row)}\n`);
const firstText = ($, selector) => ($ && $(selector).length ? $(selector).first().text() : null);

log.setLevel(LogLevel.OFF);
// For everything, because a session pool of our own would save its cookies to the shared /tmp.
serviceLocator.setStorageBackend(new MemoryStorageBackend());

const crawler = new CheerioCrawler({
    minConcurrency: job.concurrency,
    maxConcurrency: job.concurrency,
    maxRequestRetries: job.maxRetries,
    navigationTimeoutSecs: job.timeoutMs / 1000,
    respectRobotsTxtFile: job.respectRobots,
    ...(job.handlerTimeoutMs === undefined ? {} : { requestHandlerTimeoutSecs: job.handlerTimeoutMs / 1000 }),
    ...(job.sessions === undefined ? {} : { sessionPool: new SessionPool({ maxPoolSize: job.sessions }) }),
    ...(job.proxies.length ? { proxyConfiguration: new ProxyConfiguration({ proxyUrls: job.proxies }) } : {}),
    ...(job.maxRequests === undefined ? {} : { maxRequestsPerCrawl: job.maxRequests }),
    ...(job.maxDepth === undefined ? {} : { maxCrawlDepth: job.maxDepth }),
    ...(job.ignoreStatuses === undefined ? {} : { ignoreHttpErrorStatusCodes: job.ignoreStatuses }),
    ...(job.errorStatuses === undefined ? {} : { additionalHttpErrorStatusCodes: job.errorStatuses }),
    ...(job.blockedStatuses === undefined ? {} : { blockedStatusCodes: job.blockedStatuses }),
    ...(job.retryOnBlocked === undefined ? {} : { retryOnBlocked: job.retryOnBlocked }),
    ...(job.suggestEncoding === undefined ? {} : { suggestResponseEncoding: job.suggestEncoding }),
    ...(job.forceEncoding === undefined ? {} : { forceResponseEncoding: job.forceEncoding }),
    ...(job.hooks
        ? {
              preNavigationHooks: [
                  ({ request }) => {
                      request.headers = { ...request.headers, 'X-Test': 'hook' };
                      if (request.url.includes('/hook-skips/')) request.skipNavigation = true;
                      if (request.url.includes('/hook-fails/') && request.retryCount === 0) throw new Error('hook');
                  },
                  ({ request }) => {
                      request.headers = { ...request.headers, 'X-Test': `${request.headers['X-Test']} twice` };
                  },
              ],
              postNavigationHooks: [
                  async ({ request, response, pushData }) => {
                      await pushData({ event: 'extra', url: request.url, status: response.status });
                      if (request.url.includes('/after-fails/') && request.retryCount === 0) throw new Error('hook');
                  },
              ],
          }
        : {}),
    async requestHandler(context) {
        const { request, enqueueLinks, pushData, sendRequest } = context;
        // Reading these throws if there is no page.
        const { response, $ } = request.skipNavigation ? {} : context;
        if (request.url.includes('/fail-first/') && request.retryCount === 0) throw new Error('first attempt');
        if (job.extra) {
            const url = `${request.url}-extra`;
            const binary = { body: Buffer.from([0x00, 0xff, 0x41, 0x80]), headers: { 'Content-Type': 'application/octet-stream' } };
            const reply = await sendRequest({ url, method: job.extra, ...(job.extra === 'POST' ? binary : {}) });
            await pushData({ event: 'extra', url, status: reply.status });
        }
        await pushData({
            event: 'page',
            url: request.url,
            loadedUrl: request.skipNavigation ? request.url : request.loadedUrl,
            status: response?.status ?? 0,
            title: firstText($, 'title'),
            end: firstText($, '#end'),
            retries: request.retryCount,
        });
        if (request.url.includes('/again/') && !request.userData.again) {
            await context.addRequests([{ url: request.url, userData: { again: true }, alwaysEnqueue: true }]);
        }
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
});

const requests = job.requests.map(({ payloadBase64, ...request }) =>
    payloadBase64 === undefined ? request : { ...request, payload: Buffer.from(payloadBase64, 'base64') });
const stats = await crawler.run([...job.urls, ...requests]);
(await crawler.getData()).items.forEach(print);
const retries = stats.retryHistogram.reduce((sum, requests, count) => sum + requests * count, 0);
print({ event: 'stats', finished: stats.requestsSucceeded, failed: stats.requestsFailed, retries });
