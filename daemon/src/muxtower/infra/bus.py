"""In-process pub/sub. Topics: "sessions" (list changed), "screen:<id>" (a watched screen changed),
"attention:<id>" (a session entered an attention state), "done:<id>" (a session finished a turn),
"claude-login:expired" (Remote Control stopped working for the login).

Published from anywhere: the event loop, or a worker thread (a store's `changed`, a request run in the thread
pool). An asyncio.Queue belongs to the loop it is read on and is not thread-safe, so a frame published off that
loop is handed to it (`call_soon_threadsafe`), which also wakes a subscriber waiting on `get()`."""

import asyncio
import time
from collections import defaultdict
from typing import Any

Frame = tuple[str, Any]
BACKLOG = 100  # a stalled consumer drops frames instead of growing forever


def _running() -> asyncio.AbstractEventLoop | None:
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        return None


def _put(queue: asyncio.Queue[Frame], frame: Frame) -> None:
    if queue.qsize() < BACKLOG:
        queue.put_nowait(frame)


class EventBus:
    def __init__(self) -> None:
        self._subscribers: dict[str, set[asyncio.Queue[Frame]]] = defaultdict(set)
        # The loop each queue was subscribed on (it is read there); none: subscribed outside one (a test).
        self._loops: dict[asyncio.Queue[Frame], asyncio.AbstractEventLoop | None] = {}
        self._told_at: dict[str, float] = {}

    def told_at(self, topic: str) -> float:
        """When something was last published on a topic (monotonic), heard by a subscriber yet or not. What is
        published was done before: a reading begun after this has it."""
        return self._told_at.get(topic, float("-inf"))

    def subscribed(self, prefix: str) -> list[str]:
        """The topics under `prefix` that someone is subscribed to now."""
        return [t for t, queues in list(self._subscribers.items()) if queues and t.startswith(prefix)]

    def subscribe(self, topic: str, queue: asyncio.Queue[Frame]) -> None:
        self._loops.setdefault(queue, _running())
        self._subscribers[topic].add(queue)

    def unsubscribe(self, topic: str, queue: asyncio.Queue[Frame]) -> None:
        self._subscribers[topic].discard(queue)
        if not any(queue in queues for queues in self._subscribers.values()):
            self._loops.pop(queue, None)

    def unsubscribe_all(self, queue: asyncio.Queue[Frame]) -> None:
        for queues in self._subscribers.values():
            queues.discard(queue)
        self._loops.pop(queue, None)

    def publish(self, topic: str, payload: Any) -> None:
        prefix = topic.split(":", 1)[0] + ":*"
        here = _running()
        if ":" not in topic:  # a session's own topics are not kept: there is no end of them
            self._told_at[topic] = time.monotonic()
        for key in (topic, prefix):
            for queue in list(self._subscribers.get(key, ())):
                loop = self._loops.get(queue)
                if loop is None or loop is here:
                    _put(queue, (topic, payload))
                elif not loop.is_closed():
                    try:
                        loop.call_soon_threadsafe(_put, queue, (topic, payload))
                    except RuntimeError:  # closed in between: nobody reads it any more
                        pass
