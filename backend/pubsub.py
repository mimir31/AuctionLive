"""In-process bounded pub/sub for live auction SSE updates with stale-event protection."""
from __future__ import annotations

import asyncio
import threading
from collections import defaultdict
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, eq=False)
class Subscriber:
    loop: asyncio.AbstractEventLoop
    queue: asyncio.Queue[dict[str, Any]]


class PubSub:
    """Bounded conflating pub/sub per auction.

    Slow subscribers drop their oldest queued update rather than applying
    back-pressure to the bidding path. Versions are tracked per auction so
    out-of-order stale events are suppressed.
    """

    def __init__(self, max_queue: int = 32) -> None:
        if max_queue < 1:
            raise ValueError("max_queue must be >= 1")
        self._max_queue = max_queue
        self._lock = threading.Lock()
        self._subs: dict[str, set[Subscriber]] = defaultdict(set)
        self._latest_version: dict[str, int] = {}

    def subscribe(self, auction_id: str) -> Subscriber:
        loop = asyncio.get_running_loop()
        sub = Subscriber(loop=loop, queue=asyncio.Queue(maxsize=self._max_queue))
        with self._lock:
            self._subs[auction_id].add(sub)
        return sub

    def unsubscribe(self, auction_id: str, sub: Subscriber) -> None:
        with self._lock:
            subs = self._subs.get(auction_id)
            if subs is not None:
                subs.discard(sub)
                if not subs:
                    self._subs.pop(auction_id, None)

    def subscriber_count(self, auction_id: str) -> int:
        with self._lock:
            return len(self._subs.get(auction_id, ()))

    def publish(self, auction_id: str, event: dict[str, Any]) -> None:
        version = int(event.get("version", 0))
        with self._lock:
            prev = self._latest_version.get(auction_id, 0)
            if version < prev:
                return
            self._latest_version[auction_id] = version
            targets = list(self._subs.get(auction_id, ()))

        if not targets:
            return

        try:
            current_loop = asyncio.get_running_loop()
        except RuntimeError:
            current_loop = None

        for sub in targets:
            if sub.loop.is_closed():
                self.unsubscribe(auction_id, sub)
                continue
            if current_loop is sub.loop:
                self._enqueue_conflated(sub.queue, event)
            else:
                try:
                    sub.loop.call_soon_threadsafe(self._enqueue_conflated, sub.queue, event)
                except RuntimeError:
                    self.unsubscribe(auction_id, sub)

    @staticmethod
    def _enqueue_conflated(q: asyncio.Queue[dict[str, Any]], event: dict[str, Any]) -> None:
        while q.full():
            try:
                q.get_nowait()
            except asyncio.QueueEmpty:
                break
        try:
            q.put_nowait(event)
        except asyncio.QueueFull:
            pass
