// Public, read-only catalog for one short-lived private Actor run. No remote data, logs or credentials.
import { createReadStream } from 'node:fs';
import { createServer } from 'node:http';
import { createInterface } from 'node:readline';

const pages = new Map();
for await (const line of createInterface({ input: createReadStream('products.ndjson'), crlfDelay: Infinity })) {
    const [path, html] = JSON.parse(line);
    if (path !== '/p/' + pages.size || !html) throw new Error('Bad catalog record');
    pages.set(path, Buffer.from(html));
}
if (pages.size !== 10_000) throw new Error('Incomplete catalog');

const rules = Buffer.from('User-agent: *\nAllow: /p/\nDisallow: /\n');
const server = createServer((request, response) => {
    const robots = request.url === '/robots.txt';
    const body = request.method === 'GET' && (robots ? rules : pages.get(request.url));
    response.writeHead(body ? 200 : 404, {
        'Content-Type': (robots ? 'text/plain' : 'text/html') + '; charset=utf-8',
        'Content-Length': body ? body.length : 0,
        'Cache-Control': 'no-store',
        'X-Robots-Tag': 'noindex',
    });
    response.end(body || undefined);
});
server.setTimeout(15_000);
const test = process.argv[2] === '--loopback';
server.listen(test ? 0 : Number(process.env.ACTOR_WEB_SERVER_PORT ?? 4321), test ? '127.0.0.1' : '0.0.0.0', () => {
    if (test) {
        process.stdout.write(String(server.address().port) + '\n');
        process.stdin.on('end', () => server.close()).resume();
    } else {
        setTimeout(() => server.close(), 2 * 60 * 60 * 1000).unref();
    }
});
