"""Low-latency fan-out for validated market ticks to local dashboard clients."""
from __future__ import annotations

import asyncio
from typing import Any

from backend.app.market_data.sfeed import NormalizedTick


class TickStreamHub:
    """Broadcast the newest tick per client, dropping stale queued updates."""

    def __init__(self) -> None:
        self._clients: set[asyncio.Queue[dict[str, Any]]] = set()

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=1)
        self._clients.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        self._clients.discard(queue)

    def publish(self, tick: NormalizedTick) -> None:
        if not isinstance(tick, NormalizedTick):
            raise ValueError("Only normalized Kotak ticks may be published")
        payload = {
            "symbol": tick.symbol,
            "exchange_segment": tick.exchange_segment,
            "instrument_token": tick.instrument_token,
            "timestamp": tick.timestamp.isoformat(),
            "ltp": tick.price,
            "cumulative_volume": tick.cumulative_volume,
        }
        for queue in tuple(self._clients):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(payload)
            except asyncio.QueueFull:
                # A slow browser must never back-pressure the broker feed.
                pass
