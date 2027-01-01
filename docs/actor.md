# Page titles with an Apify Actor

The [example](../examples/actor.blood) accepts the following input in
`key_value_stores/default/INPUT.json` under the storage directory.

```json
{"startUrls": [{"url": "https://example.com/"}]}
```

The Actor accepts 1 to 100 individual public HTTPS URLs. It visits only the
start URLs, removes duplicate requests by URL without the fragment, and
extracts the first `head > title` from static HTML. Each successful page adds one
object to the default dataset. For example, a page titled “Example Domain”
would produce this row.

```json
{"url": "https://example.com/", "title": "Example Domain"}
```

The URL reflects redirects. If the head has no title, the Actor saves an
empty string even when the page contains an SVG icon with a title. When
a page fails, the Actor saves successful rows and returns a nonzero exit
code. A storage error stops the run. Repeating a run appends new rows,
including rows for URLs seen in previous runs.

## Offline checks

From the repository root, run `scripts/test.sh actor`. The first build
needs access to the pinned compiler and dependencies. Podman runs the
compiled example and [API probe](../examples/api_probe.blood) in a container
with external networking disabled. The tests use temporary storage, a local
shop, and a loopback API stub. They require no account or credentials.
Only local tests set `APIFY_TEST_LOOPBACK=1`. That mode accepts HTTP on
`127.0.0.1` and disables redirects.

Build the [runtime image](../.actor/Dockerfile) from the repository root
with `podman build -f .actor/Dockerfile -t localhost/crawlee-blood-actor .`.
The image runs the BLOOD executable as UID 1000. The Apify CLI's local
runner expects a JavaScript or Python entry point. Use the test script
for the standalone BLOOD example.

## Dependencies

The [example manifest](../examples/package.blood) pins the SDK and client to
Git commits. Crawlee itself needs neither package. Existing Actors can switch
from `crawlee.Actor` to `apify_sdk.Actor`, and from `crawlee.ApifyClient` and
`crawlee.ActorError` to their equivalents in `apify_client`. To queue a URL,
call `client.add_request(request.url, request.unique_key)`.

## What the runtime does

- [Actor.init](https://github.com/apify-vibe/apify-sdk-blood/blob/e022dd352e68c72926f2892db1f782a5c4d6016b/sdk/actor.blood) reads the run environment. Local runs
  use `APIFY_LOCAL_STORAGE_DIR` or `./storage`. `get_input` reads the default
  key-value store. `ACTOR_INPUT_KEY` or `APIFY_INPUT_KEY` can override `INPUT`.
- `push_data` writes one JSON object at a time. Local files start at
  `datasets/default/000000001.json`. Use one writer per directory.
  The item and dataset metadata are separate atomic writes.
  `exit` closes the Actor and releases the client.
- On the platform, `APIFY_IS_AT_HOME=1` selects the [API client](https://github.com/apify-vibe/apify-client-blood/blob/353c33f53846e4e15a3ae2a77bf49d91ba4457b3/client/client.blood).
  It requires the run's `APIFY_TOKEN` and the default dataset, key-value
  store and request queue IDs. It reads `ACTOR_DEFAULT_DATASET_ID`,
  `ACTOR_DEFAULT_KEY_VALUE_STORE_ID` and `ACTOR_DEFAULT_REQUEST_QUEUE_ID`
  first, then the corresponding `APIFY_DEFAULT_*` names.
  See [Actor environment variables](https://docs.apify.com/actors/development/programming-interface/environment-variables).
- The client reads and writes JSON records, appends dataset items, and
  adds a URL and unique key to the default request queue. IDs and keys
  accept ASCII letters, digits, hyphens and underscores. The example uses
  an in-memory crawl queue. It does not poll the platform queue.
- The client sends a bearer header only to `https://api.apify.com/v2`.
  It rejects redirects and non-2xx responses and never retries a write.
  See the [API documentation](https://docs.apify.com/api/v2) for the full protocol.

**Experimental only.** BLOOD's cryptography and TLS are unaudited.
Offline tests do not verify platform authentication, live TLS or a hosted run.
