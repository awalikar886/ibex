from __future__ import annotations

import asyncio
from collections import defaultdict
import json
import time
from typing import Any

from app.config import get_settings
from app.observability import metrics
from app.redis_client import get_redis
from app.telemetry import PerformanceSpan, telemetry_store

MAX_EVENT_QUEUE_SIZE = 512


class EventBus:
    """Broadcasts IDE run & workspace events via Redis Pub/Sub with bounded local fanout."""

    def __init__(self, *, max_queue_size: int = MAX_EVENT_QUEUE_SIZE) -> None:
        self.max_queue_size = max(1, int(max_queue_size))
        self._local_queues: dict[str, set[asyncio.Queue[dict[str, Any]]]] = defaultdict(set)
        self._subscriber_task: asyncio.Task[None] | None = None
        self._stop_event: asyncio.Event | None = None
        self._ready_event: asyncio.Event | None = None
        self._worker_id: str | None = None

    def _get_worker_id(self) -> str:
        if self._worker_id is None:
            self._worker_id = get_settings().worker_id
        return self._worker_id

    def _deliver_local(self, channel: str, event: dict[str, Any]) -> int:
        queues = list(self._local_queues.get(channel, ()))
        for queue in queues:
            if queue.full():
                try:
                    queue.get_nowait()
                    metrics.inc("event_bus_dropped_total")
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                metrics.inc("event_bus_dropped_total")
        return len(queues)

    async def publish(self, channel: str, event: dict[str, Any]) -> None:
        ws_started = time.perf_counter()
        delivered = self._deliver_local(channel, event)
        ws_ms = (time.perf_counter() - ws_started) * 1000.0
        run_id = channel.split(":", 2)[2] if channel.startswith("ide:run:") else None
        if delivered:
            telemetry_store.record_span(
                PerformanceSpan(
                    category="ws",
                    name=str(event.get("type") or "publish"),
                    duration_ms=ws_ms,
                    run_id=run_id,
                    metadata={"subscribers": delivered},
                )
            )
        r_started = time.perf_counter()
        try:
            redis = get_redis()
            wire_payload = {
                "_origin_worker": self._get_worker_id(),
                "channel": channel,
                "event": event,
            }
            await redis.publish(channel, json.dumps(wire_payload))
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

    async def handle_redis_pubsub_message(self, channel: str, raw_data: str | bytes) -> bool:
        """Handles a Redis Pub/Sub payload from another backend worker and fans out locally."""
        try:
            if isinstance(raw_data, bytes):
                raw_data = raw_data.decode("utf-8", errors="replace")
            parsed = json.loads(raw_data)
            if not isinstance(parsed, dict):
                return False
            if "event" in parsed and "_origin_worker" in parsed:
                if parsed.get("_origin_worker") == self._get_worker_id():
                    return False
                event = parsed.get("event")
                target_channel = str(parsed.get("channel") or channel)
            else:
                event = parsed
                target_channel = channel
            if isinstance(event, dict):
                self._deliver_local(target_channel, event)
                return True
        except Exception:
            return False
        return False

    async def _subscriber_loop(self) -> None:
        assert self._stop_event is not None
        while not self._stop_event.is_set():
            pubsub = None
            try:
                redis = get_redis()
                pubsub = redis.pubsub()
                await pubsub.psubscribe("ide:run:*", "ide:workspace:*")
                if self._ready_event is not None:
                    self._ready_event.set()
                while not self._stop_event.is_set():
                    msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.5)
                    if msg and msg.get("type") in ("pmessage", "message"):
                        ch = msg.get("channel")
                        if isinstance(ch, bytes):
                            ch = ch.decode("utf-8", errors="replace")
                        await self.handle_redis_pubsub_message(str(ch or ""), msg.get("data") or b"")
                    else:
                        await asyncio.sleep(0.05)
            except asyncio.CancelledError:
                raise
            except Exception:
                if self._ready_event is not None and not self._ready_event.is_set():
                    self._ready_event.set()
                await asyncio.sleep(0.5)
            finally:
                if pubsub is not None:
                    try:
                        if hasattr(pubsub, "aclose"):
                            await pubsub.aclose()
                        else:
                            await pubsub.close()
                    except Exception:
                        pass

    async def start_redis_subscriber(self) -> None:
        if self._subscriber_task and not self._subscriber_task.done():
            return
        self._stop_event = asyncio.Event()
        self._ready_event = asyncio.Event()
        self._subscriber_task = asyncio.create_task(self._subscriber_loop())
        try:
            await asyncio.wait_for(self._ready_event.wait(), timeout=1.0)
        except TimeoutError:
            pass

    async def stop_redis_subscriber(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()
        if self._subscriber_task and not self._subscriber_task.done():
            self._subscriber_task.cancel()
            try:
                await self._subscriber_task
            except (asyncio.CancelledError, Exception):
                pass
        self._subscriber_task = None

    def subscribe_local(self, channel: str) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=self.max_queue_size)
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
