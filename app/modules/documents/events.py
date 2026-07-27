import asyncio
import logging

logger = logging.getLogger("apis")


class DocumentEventBus:
    """SSE publisher for document processing progress.

    Each file_id maps to an asyncio.Queue. Pipeline stages publish events to the
    queue, and the frontend subscribes through the /file/progress SSE endpoint.
    """

    def __init__(self):
        self._subscribers: dict[str, asyncio.Queue] = {}

    def subscribe(self, file_id: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=32)
        self._subscribers[file_id] = q
        return q

    def unsubscribe(self, file_id: str):
        self._subscribers.pop(file_id, None)

    async def publish(self, file_id: str, status: str, message: str = "",
                      progress: int = 0, **extra):
        """Publish a progress event to subscribers."""
        q = self._subscribers.get(file_id)
        if q is None:
            return
        event = {"type": "doc_progress", "fileId": file_id, "status": status,
                 "message": message, "progress": progress, **extra}
        try:
            await q.put(event)
        except asyncio.QueueFull:
            pass


event_bus = DocumentEventBus()
