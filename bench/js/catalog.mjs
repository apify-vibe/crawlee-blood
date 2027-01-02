// ORIGIN LIMIT DELAY_MS PATH... from the catalog runner, after it has checked robots.txt.
import { setTimeout as sleep } from 'node:timers/promises';

import { CheerioCrawler } from '@crawlee/cheerio';
import { log, LogLevel, MemoryStorageBackend } from '@crawlee/core';
import { ImpitHttpClient } from '@crawlee/impit-client';

const [, , origin, limit, delay, ...paths] = process.argv;
const delayMs = Number(delay);
const agent = 'CrawleeBlood/1.0 (+https://github.com/apify-vibe/crawlee-blood)';
const challenge = /captcha|robot check|verify you are human|just a moment|cf-chl-|access denied/i;
const print = (row) => process.stdout.write(`${JSON.stringify(row)}\n`);
let blocked = false;
const sent = new Set();

function stop() {
    if (!blocked) {
        blocked = true;
        crawler.stop();
    }
}

class CatalogClient extends ImpitHttpClient {
    #turn = Promise.resolve();
    #nextStart = 0;

    async sendRequest(request, options) {
        return super.sendRequest(new Request(request, { redirect: 'error' }), options);
    }

    async #send(request, options) {
        if (blocked) throw new Error('Stopped before sending');
        sent.add(request.url);
        const response = await super.fetch(request, { ...options, fingerprint: undefined });
        if (response.status === 403 || response.status === 429) stop();
        return response;
    }

    async fetch(request, options) {
        if (!delayMs) return this.#send(request, options);
        const previous = this.#turn;
        const { promise, resolve } = Promise.withResolvers();
        this.#turn = promise;
        await previous;
        try {
            while (!blocked && performance.now() < this.#nextStart) {
                await sleep(Math.ceil(this.#nextStart - performance.now()));
            }
            // Let the first response arrive before starting the clock. Impit initializes lazily.
            if (!this.#nextStart) return await this.#send(request, options);
            return this.#send(request, options);
        } finally {
            this.#nextStart = performance.now() + delayMs;
            resolve();
        }
    }
}

log.setLevel(LogLevel.OFF);
const crawler = new CheerioCrawler({
    minConcurrency: Number(limit),
    maxConcurrency: Number(limit),
    maxRequestRetries: 0,
    httpClient: new CatalogClient(),
    storageBackend: new MemoryStorageBackend(),
    saveResponseCookies: false,
    retryOnBlocked: false,
    respectRobotsTxtFile: false,
    // Let the handler inspect a challenge returned with a server error, too.
    ignoreHttpErrorStatusCodes: Array.from({ length: 100 }, (_, i) => 500 + i),
    requestHandler({ request, response, $, body }) {
        const url = request.url;
        if (challenge.test(body)) {
            stop();
            print({ url, error: 'Challenge' });
        } else if (response.status !== 200) {
            print({ url, error: `HTTP ${response.status}` });
        } else {
            print({ url, loaded: request.loadedUrl, status: response.status,
                title: $('title').first().text(), heading: $('h1').first().text() });
        }
    },
    failedRequestHandler({ request }, error) {
        if (sent.has(request.url)) print({ url: request.url, error: String(error.message).slice(0, 300) });
    },
});

await crawler.run(paths.map((path) => ({ url: origin + path, headers: { 'User-Agent': agent } })));
if (blocked) print({ blocked: true });
