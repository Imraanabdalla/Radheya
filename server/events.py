"""Live events for the browsers (Server-Sent Events)."""

from __future__ import annotations

import asyncio
import json
from typing import AsyncIterator

MAX_BROWSERS = 20
HEARTBEAT = 20                  # seconds; keeps proxies from closing a quiet connection


class EventHub:
    """Hands what happens in the assistant (in any thread) to every open browser window."""

    def __init__(self):
        self._queues: set[asyncio.Queue] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    def attach(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    @property
    def full(self) -> bool:
        return len(self._queues) >= MAX_BROWSERS

    def publish(self, kind: str, data: dict) -> None:
        self._call(self._spread, json.dumps({"type": kind, **data}, ensure_ascii=False, default=str))

    def close(self) -> None:
        """End all streams, so that the server can stop at once."""
        self._call(self._end_all)

    def _call(self, fn, *args) -> None:
        try:
            if self._loop is not None:
                self._loop.call_soon_threadsafe(fn, *args)
        except RuntimeError:                    # the loop is closed: the server is stopping
            pass

    def _spread(self, message: str) -> None:
        for q in list(self._queues):
            if q.full():                        # a sleeping phone: let it reconnect and load everything again
                self._end(q)
            else:
                q.put_nowait(message)

    def _end_all(self) -> None:
        for q in list(self._queues):
            self._end(q)

    def _end(self, q: asyncio.Queue) -> None:
        self._queues.discard(q)
        while not q.empty():
            q.get_nowait()
        q.put_nowait(None)

    async def stream(self) -> AsyncIterator[str]:
        q: asyncio.Queue = asyncio.Queue(maxsize=300)
        self._queues.add(q)
        try:
            yield "retry: 3000\n\n"
            while True:
                try:
                    message = await asyncio.wait_for(q.get(), HEARTBEAT)
                except asyncio.TimeoutError:
                    yield ": still here\n\n"
                    continue
                if message is None:
                    return
                yield f"data: {message}\n\n"
        finally:
            self._queues.discard(q)
