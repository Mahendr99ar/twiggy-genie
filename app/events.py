"""In-memory publish/subscribe, used to push cart and order updates to open pages.

This works because the app runs as ONE process. With several, use Redis or
Postgres LISTEN/NOTIFY instead."""
import asyncio

_queues: dict[str, set[asyncio.Queue]] = {}
_loop: asyncio.AbstractEventLoop | None = None


def set_loop(loop: asyncio.AbstractEventLoop) -> None:
    global _loop
    _loop = loop


def subscribe(user_id: str) -> asyncio.Queue:
    queue: asyncio.Queue = asyncio.Queue()
    _queues.setdefault(user_id, set()).add(queue)
    return queue


def unsubscribe(user_id: str, queue: asyncio.Queue) -> None:
    _queues.get(user_id, set()).discard(queue)
    if not _queues.get(user_id):
        _queues.pop(user_id, None)


def _deliver(user_id: str, event: dict) -> None:
    for queue in _queues.get(user_id, ()):
        queue.put_nowait(event)


def publish(user_id: str, kind: str, data: dict) -> None:
    """Safe to call from worker threads, where the database code runs."""
    if _loop and not _loop.is_closed():
        _loop.call_soon_threadsafe(_deliver, user_id, {"type": kind, "data": data})
