from __future__ import annotations

import asyncio
import json
from collections import defaultdict
import time
from typing import Any

from app.redis_client import get_redis
from app.telemetry import PerformanceSpan, telemetry_store


class EventBus:
    """Broadcasts IDE run & workspace events via Redis Pub/Sub with local fanout."""

    def __init__(self) -> None:
        self._local_queues: dict[str, set[asyncio.Queue[dict[str, Any]]]] = defaultdict(set)

    async def publish(self, channel: str, event: dict[str, Any]) -> None:
        ws_started = time.perf_counter()
        queues = list(self._local_queues.get(channel, ()))
        for queue in queues:
            await queue.put(event)
        ws_ms = (time.perf_counter() - ws_started) * 1000.0
        run_id = channel.split(":", 2)[2] if channel.startswith("ide:run:") else None
        if queues:
            telemetry_store.record_span(
                PerformanceSpan(
                    category="ws",
                    name=str(event.get("type") or "publish"),
                    duration_ms=ws_ms,
                    run_id=run_id,
                    metadata={"subscribers": len(queues)},
                )
            )
        r_started = time.perf_counter()
        try:
            redis = get_redis()
            await redis.publish(channel, json.dumps(event))
            r_ms = (time.perf_counter() - r_started) * 1000.0
            telemetry_store.record_span(
                PerformanceSpan(
                    category="redis",
                    name="publish",
                    duration_ms=r_ms,
                    run_id=run_id,
                )
            )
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
