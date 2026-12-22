"""The event bus: a frame published off the event loop (a worker thread) reaches a subscriber on the loop, and
wakes it at once."""

import asyncio
import threading
import time
from typing import Any

import pytest

from muxtower.infra.bus import EventBus


@pytest.mark.usefixtures("no_collection")
def test_a_frame_published_from_a_thread_wakes_a_waiting_subscriber_promptly() -> None:
    async def scenario() -> tuple[tuple[str, Any], float, bool]:
        bus = EventBus()
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        bus.subscribe("sessions", queue)
        loop_thread = threading.get_ident()
        published_on: list[int] = []

        def publish() -> None:
            time.sleep(0.05)  # the subscriber waits on get() by now
            published_on.append(threading.get_ident())
            bus.publish("sessions", "from a worker")

        started = time.monotonic()
        threading.Thread(target=publish).start()
        frame = await asyncio.wait_for(queue.get(), timeout=2)
        return frame, time.monotonic() - started, published_on[0] != loop_thread

    frame, waited, off_loop = asyncio.run(scenario())
    assert frame == ("sessions", "from a worker") and off_loop
    assert waited < 1  # woken by the frame, not some later tick


def test_on_its_loop_and_without_one_it_is_put_at_once_and_a_stalled_consumer_drops() -> None:
    async def scenario() -> int:
        bus = EventBus()
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        bus.subscribe("attention:*", queue)
        for n in range(150):
            bus.publish(f"attention:s{n}", None)
        return queue.qsize()

    assert asyncio.run(scenario()) == 100
    bus = EventBus()
    queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
    bus.subscribe("sessions", queue)  # outside a loop
    bus.publish("sessions", 1)
    assert queue.get_nowait() == ("sessions", 1)
    bus.unsubscribe_all(queue)
    bus.publish("sessions", 2)
    assert queue.empty()


def test_a_closed_loops_subscriber_is_skipped() -> None:
    bus = EventBus()

    async def subscribe() -> asyncio.Queue[tuple[str, Any]]:
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        bus.subscribe("sessions", queue)
        return queue

    queue = asyncio.run(subscribe())  # that loop is closed now
    bus.publish("sessions", None)
    assert queue.empty()
