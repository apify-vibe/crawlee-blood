// The Crawlee JS client of bench/public.py. Same arguments and lines as bench/blood/public.blood.
import { setTimeout as sleep } from 'node:timers/promises';

import { CheerioCrawler } from '@crawlee/cheerio';
import { log, LogLevel, MemoryStorageBackend } from '@crawlee/core';
import { ImpitHttpClient } from '@crawlee/impit-client';

const [, , origin, delayMs, ...paths] = process.argv;
const print = (row) => process.stdout.write(`${JSON.stringify(row)}\n`);
let nextStart = 0;
let started = 0;
let pagesMs = 0;
let refused = false;
const ended = () => { pagesMs += performance.now() - started; };

// Crawlee's own client, but a redirect is an error. It could lead to another site or to a page that robots.txt forbids.
class OneHopClient extends ImpitHttpClient {
    async sendRequest(request, options) {
        return super.sendRequest(new Request(request, { redirect: 'error' }), options);
    }
}

log.setLevel(LogLevel.OFF);

const crawler = new CheerioCrawler({
    minConcurrency: 1,
    maxConcurrency: 1,
    maxRequestRetries: 0,
    httpClient: new OneHopClient(),
    storageBackend: new MemoryStorageBackend(),
    // Crawlee 4 always has a session pool, so a 403 or 429 is reported as an error of the session.
    saveResponseCookies: false,
    retryOnBlocked: false,
    // bench/public.py looks the rules up once for all clients.
    respectRobotsTxtFile: false,
    preNavigationHooks: [async () => {
        if (refused) throw new Error('not requested, because the site has answered with status 429');
        await sleep(Math.max(0, nextStart - performance.now()));
        started = performance.now();
        nextStart = started + Number(delayMs);
    }],
    requestHandler({ request, response, $ }) {
        const products = $('article.product_pod').length;
        ended();
        print({ url: request.url, loaded: request.loadedUrl, status: response.status, products });
    },
    failedRequestHandler({ request }, error) {
        if (!refused) ended();
        refused ||= /\b429\b/.test(error.message);
        print({ url: request.url, error: String(error.message).slice(0, 300) });
    },
});

await crawler.run(paths.map((path) => ({ url: `${origin}${path}`, headers: { 'User-Agent': 'CrawleeBlood' } })));
print({ pages_ms: Math.round(pagesMs) });
