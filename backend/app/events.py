"""In-process notifications: tells every open voice session when an engineer decides an approval.

One Cloud Run instance holds the sessions it serves. With --max-instances > 1 a decision made on
another instance won't reach them; the check_status tool still returns the truth from the store.
"""
from __future__ import annotations

import asyncio

_subscribers: set[asyncio.Queue] = set()


def subscribe() -> asyncio.Queue:
    q: asyncio.Queue = asyncio.Queue()
    _subscribers.add(q)
    return q


def unsubscribe(q: asyncio.Queue) -> None:
    _subscribers.discard(q)


async def publish(event: dict) -> None:
    for q in list(_subscribers):
        await q.put(event)
