"""
Server-Sent Events broadcaster.
Works with FastAPI's sync/async hybrid: sync route handlers call
broadcast_sync() which schedules onto the running event loop.
"""
import asyncio
import json
import threading
from typing import AsyncGenerator

_subscribers: set[asyncio.Queue] = set()
_lock = threading.Lock()
_loop: asyncio.AbstractEventLoop | None = None


def register_loop(loop: asyncio.AbstractEventLoop) -> None:
    global _loop
    _loop = loop


def broadcast(event_type: str, data: dict) -> None:
    """Thread-safe broadcast from sync or async context."""
    payload = f"event: {event_type}\ndata: {json.dumps(data)}\n\n"
    if _loop is None:
        return
    with _lock:
        dead: set[asyncio.Queue] = set()
        for q in _subscribers:
            try:
                asyncio.run_coroutine_threadsafe(q.put(payload), _loop)
            except Exception:
                dead.add(q)
        _subscribers.difference_update(dead)


async def subscribe() -> AsyncGenerator[str, None]:
    q: asyncio.Queue[str] = asyncio.Queue(maxsize=100)
    with _lock:
        _subscribers.add(q)
    try:
        while True:
            try:
                data = await asyncio.wait_for(q.get(), timeout=25)
                yield data
            except asyncio.TimeoutError:
                yield ": ping\n\n"  # keep-alive heartbeat
    finally:
        with _lock:
            _subscribers.discard(q)
