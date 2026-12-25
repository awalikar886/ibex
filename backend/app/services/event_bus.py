from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from typing import Any

from app.redis_client import get_redis


class EventBus:
    """Broadcasts IDE run & workspace events via Redis Pub/Sub with local fanout."""

    def __init__(self) -> None:
        self._local_queues: dict[str, set[asyncio.Queue[dict[str, Any]]]] = defaultdict(set)

    async def publish(self, channel: str, event: dict[str, Any]) -> None:
        for queue in list(self._local_queues.get(channel, ())):
            await queue.put(event)
        try:
            redis = get_redis()
            await redis.publish(channel, json.dumps(event))
        except Exception:
            # Local queue fanout still delivers in-process events if Redis is temporarily unavailable.
            pass

    def subscribe_local(self, channel: str) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._local_queues[channel].add(queue)
        return queue

    def unsubscribe_local(self, channel: str, queue: asyncio.Queue[dict[str, Any]]) -> None:
        queues = self._local_queues.get(channel)
        if not queues:
            return
        queues.discard(queue)
        if not queues:
            self._local_queues.pop(channel, None)


event_bus = EventBus()
