"""Persist a queue mid-crawl using the benchmark's real Crawlee storage client."""
import asyncio
from importlib.metadata import version

from crawlee import Request, service_locator
from crawlee.configuration import Configuration
from crawlee.events import Event, EventPersistStateData
from crawlee.storage_clients import FileSystemStorageClient
from crawlee.storages import RequestQueue


async def write_queue():
    if version("crawlee") != "1.11.9":
        raise RuntimeError("The queue compatibility test requires crawlee-python 1.11.9")
    service_locator.set_configuration(Configuration(storage_dir="/tmp/python-queue", purge_on_start=False))
    service_locator.set_storage_client(FileSystemStorageClient())
    async with service_locator.get_event_manager() as events:
        await populate()
        # Request files exist immediately. Crawlee writes the ordering record on this event.
        events.emit(event=Event.PERSIST_STATE, event_data=EventPersistStateData(is_migrating=False))
        await events.wait_for_all_listeners_to_complete()


async def populate():
    queue = await RequestQueue.open()
    root = "https://example.org/"
    await queue.add_request(root + "list")
    await queue.add_request(Request.from_url(root + "1", label="DETAIL", user_data={"page": 1}))
    await queue.add_request(root + "2")
    deeper = Request.from_url(root + "3")
    deeper.crawl_depth = 2
    await queue.add_request(deeper)
    await queue.mark_request_as_handled(await queue.fetch_next_request())
    retry = await queue.fetch_next_request()
    retry.retry_count += 1
    await queue.reclaim_request(retry)
    await queue.fetch_next_request()  # Leave page 2 in progress.
    await queue.add_request(root + "first", forefront=True)
    await queue.add_request(root + "newest", forefront=True)


if __name__ == "__main__":
    asyncio.run(write_queue())
    print("Wrote the queue with crawlee-python 1.11.9")
