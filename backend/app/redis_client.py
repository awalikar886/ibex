from __future__ import annotations

import json
from typing import Any
import redis.asyncio as aioredis

from app.config import get_settings


_redis_client: aioredis.Redis | None = None


def set_redis_client(client: aioredis.Redis | None) -> None:
    """Allows tests to inject fakeredis."""
    global _redis_client
    _redis_client = client


def get_redis() -> aioredis.Redis:
    global _redis_client
    if _redis_client is None:
        settings = get_settings()
        if settings.redis_url.startswith("memory://"):
            import fakeredis.aioredis
            _redis_client = fakeredis.aioredis.FakeRedis(decode_responses=True)
        else:
            _redis_client = aioredis.from_url(
                settings.redis_url,
                decode_responses=True,
            )
    return _redis_client


async def publish_run_event(run_id: str, event_type: str, payload: dict[str, Any]) -> None:
    client = get_redis()
    message = json.dumps({"type": event_type, "run_id": run_id, **payload})
    await client.publish(f"ide:run:{run_id}", message)


async def publish_workspace_event(
    workspace_id: str, event_type: str, payload: dict[str, Any]
) -> None:
    client = get_redis()
    message = json.dumps({"type": event_type, "workspace_id": workspace_id, **payload})
    await client.publish(f"ide:workspace:{workspace_id}", message)
