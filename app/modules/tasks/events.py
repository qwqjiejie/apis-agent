"""Task event bus for asynchronous task-state change notifications.

Redis Pub/Sub is the cross-process transport, while local handlers provide a fast
in-process path. When Redis is unavailable, the bus falls back to in-memory mode
and remains available within one process.

Event type convention:
    task.{status} - task state change (created/executing/completed/failed/cancelled/interrupted/resumed)
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Callable

logger = logging.getLogger("apis")

Handler = Callable[[dict[str, Any]], Any]


class EventBus:
    """Lightweight event bus."""

    def __init__(self, redis_client=None):
        self._redis = redis_client
        self._handlers: dict[str, list[Handler]] = {}
        self._redis_available = redis_client is not None

    def set_redis(self, redis_client):
        """Inject a Redis client to enable cross-process Pub/Sub.

        Called during lifespan to upgrade this application instance from in-memory
        mode to cross-process broadcasting when Redis is available.
        """
        self._redis = redis_client
        self._redis_available = redis_client is not None

    def subscribe(self, event_type: str, handler: Handler):
        """Register an event handler and return an unsubscribe function."""
        self._handlers.setdefault(event_type, []).append(handler)

        def unsubscribe():
            try:
                self._handlers.get(event_type, []).remove(handler)
            except ValueError:
                pass
        return unsubscribe

    async def publish(self, event_type: str, data: dict[str, Any]):
        """Publish an event to all subscribers."""
        payload = {"type": event_type, "data": data}

        handlers = self._handlers.get(event_type, [])
        for handler in handlers:
            try:
                result = handler(data)
                if asyncio.iscoroutine(result):
                    await result
            except Exception:
                logger.exception(f"[EventBus] handler 异常: {event_type}")

        if self._redis_available:
            try:
                await self._redis.publish(
                    f"apis:event:{event_type}",
                    json.dumps(payload, ensure_ascii=False, default=str),
                )
            except Exception:
                logger.warning("[EventBus] Redis 发布失败，降级为纯内存模式")
                self._redis_available = False
