"""Managed, read-only Kotak SFeed lifecycle for validated instruments.

The official SDK owns transport reconnection and re-subscription. This module
owns one multiplexed connection, bounded subscriptions, tick normalization,
5-minute aggregation, lifecycle state, and safe error reporting.
"""
from __future__ import annotations

import asyncio
from math import isfinite
from datetime import datetime, timezone
from inspect import isawaitable
from typing import Any, Callable, Iterable
from zoneinfo import ZoneInfo

from backend.app.market_data.instruments import Instrument, InstrumentKind
from backend.app.market_data.sfeed import FiveMinuteCandleAggregator, NormalizedTick, normalize_sfeed_tick

IST = ZoneInfo("Asia/Kolkata")
MAX_FEED_INSTRUMENTS = 3000


def _default_sdk_types():
    try:
        from neo_api_client.websocket.feed import SFeedScrip, WsToken
    except ImportError as exc:
        raise RuntimeError("Kotak SFeed SDK types are unavailable; install kotakneoapi>=3.0.1") from exc
    return SFeedScrip, WsToken


def _validated_instruments(items: Iterable[Instrument], limit: int) -> list[Instrument]:
    selected = list(items)
    if not selected:
        raise ValueError("Select at least one validated instrument before starting SFeed")
    if len(selected) > limit:
        raise ValueError(f"SFeed subscription is limited to {limit} instruments in this VM-VMS release")
    seen: set[tuple[str, str]] = set()
    for item in selected:
        if not isinstance(item, Instrument):
            raise ValueError("SFeed accepts only validated instrument-master records")
        if not item.active or not item.token or not item.token.strip():
            raise ValueError("Every SFeed instrument must be active and have an instrument-master token")
        if item.kind not in {InstrumentKind.EQUITY, InstrumentKind.INDEX_OPTION}:
            raise ValueError("Unsupported SFeed instrument kind")
        if item.exchange == "NSE" and item.kind is InstrumentKind.EQUITY:
            segment = "nse_cm"
        elif item.exchange in {"NFO", "NSEFO"} and item.kind is InstrumentKind.INDEX_OPTION:
            segment = "nse_fo"
        else:
            raise ValueError("Instrument kind and exchange do not match the supported NSE segments")
        key = (segment, item.token.strip())
        if key in seen:
            raise ValueError("Duplicate SFeed instrument token")
        seen.add(key)
    return selected


class KotakSFeedManager:
    """One async SFeed connection; no order APIs or live execution paths."""

    def __init__(
        self,
        client_getter: Callable[[], Any],
        on_candle: Callable[[Any], Any] | None = None,
        on_tick: Callable[[NormalizedTick], Any] | None = None,
        *,
        max_instruments: int = MAX_FEED_INSTRUMENTS,
        stale_after_seconds: int = 20,
        sdk_types_factory: Callable[[], tuple[type, type]] | None = None,
    ) -> None:
        if (
            isinstance(max_instruments, bool)
            or not isinstance(max_instruments, int)
            or not 1 <= max_instruments <= MAX_FEED_INSTRUMENTS
        ):
            raise ValueError(f"max_instruments must be an integer between 1 and {MAX_FEED_INSTRUMENTS}")
        if (
            isinstance(stale_after_seconds, bool)
            or not isinstance(stale_after_seconds, (int, float))
            or not isfinite(stale_after_seconds)
            or stale_after_seconds <= 0
        ):
            raise ValueError("stale_after_seconds must be a finite positive number")
        self._client_getter = client_getter
        self._on_candle = on_candle
        self._on_tick = on_tick
        self._max_instruments = max_instruments
        self._stale_after_seconds = stale_after_seconds
        self._sdk_types_factory = sdk_types_factory or _default_sdk_types
        self._aggregator = FiveMinuteCandleAggregator()
        self._task: asyncio.Task | None = None
        self._ws: Any | None = None
        self._state = "stopped"
        self._selected_count = 0
        self._selected_symbols: tuple[str, ...] = ()
        self._connected_at: datetime | None = None
        self._last_message_at: datetime | None = None
        self._last_candle_at: datetime | None = None
        self._last_error_type: str | None = None

    async def start(self, instruments: Iterable[Instrument]) -> None:
        if self._task is not None and not self._task.done():
            raise RuntimeError("Kotak SFeed is already running")
        client = self._client_getter()
        if client is None:
            raise RuntimeError("Connect Kotak Neo before starting market-data feed")
        selected = _validated_instruments(instruments, self._max_instruments)
        self._aggregator.flush()
        self._selected_count = len(selected)
        self._selected_symbols = tuple(item.symbol for item in selected)
        self._connected_at = None
        self._last_message_at = None
        self._last_candle_at = None
        self._last_error_type = None
        self._state = "connecting"
        self._task = asyncio.create_task(self._run(client, selected), name="vm-vms-kotak-sfeed")

    async def _run(self, client: Any, instruments: list[Instrument]) -> None:
        try:
            scrip_type, token_type = self._sdk_types_factory()
            tokens = []
            allowed_instruments: dict[tuple[str, str], Instrument] = {}
            for item in instruments:
                segment = "nse_cm" if item.exchange == "NSE" else "nse_fo"
                token = item.token.strip()
                tokens.append(token_type(segment, token))
                allowed_instruments[(segment, token)] = item

            # SDK-managed reconnect/re-authentication/re-subscription. Keep one
            # multiplexed socket and a deliberately small VM-VMS subscription cap.
            self._ws = client.create_websocket(
                max_subscriptions=self._max_instruments,
                reconnect_delay=5,
                max_reconnect_attempts=5,
                max_connect_retries=2,
                ping_interval=20,
            )
            self._ws.on_connect = self._mark_connected
            self._ws.on_disconnect = self._mark_reconnecting
            self._ws.on_error = self._mark_sdk_error
            async with self._ws as ws:
                await ws.subscribe_scrips(tokens)
                self._state = "connected"
                if self._connected_at is None:
                    self._connected_at = datetime.now(timezone.utc)
                async for message in ws:
                    if not isinstance(message, scrip_type):
                        continue
                    try:
                        tick = normalize_sfeed_tick(message)
                        instrument = allowed_instruments.get(
                            (tick.exchange_segment, tick.instrument_token)
                        )
                        if instrument is None:
                            continue
                        # Trust the selected instrument-master record, not the
                        # display symbol supplied by an untrusted feed packet.
                        tick = NormalizedTick(
                            symbol=instrument.symbol,
                            exchange_segment=tick.exchange_segment,
                            instrument_token=tick.instrument_token,
                            timestamp=tick.timestamp,
                            price=tick.price,
                            cumulative_volume=tick.cumulative_volume,
                        )
                        if self._on_tick is not None:
                            tick_result = self._on_tick(tick)
                            if isawaitable(tick_result):
                                await tick_result
                        completed = self._aggregator.push(tick)
                    except (TypeError, ValueError, OverflowError):
                        # Ignore malformed, timestamp-less and out-of-session packets;
                        # one bad market-data message must not tear down the feed.
                        continue
                    self._last_message_at = datetime.now(timezone.utc)
                    for candle in completed:
                        self._last_candle_at = candle.timestamp.astimezone(timezone.utc)
                        if self._on_candle is not None:
                            result = self._on_candle(candle)
                            if isawaitable(result):
                                await result
            if self._state not in {"stopping", "stopped"}:
                self._state = "disconnected"
        except asyncio.CancelledError:
            self._state = "stopped"
            raise
        except Exception as exc:
            # Never expose SDK exception text: it can contain session/request data.
            self._last_error_type = type(exc).__name__
            self._state = "error"
        finally:
            self._ws = None
            self._aggregator.flush()

    def _mark_connected(self) -> None:
        if self._state not in {"stopping", "stopped"}:
            self._state = "connected"
            self._connected_at = datetime.now(timezone.utc)

    def _mark_reconnecting(self) -> None:
        if self._state not in {"stopping", "stopped"}:
            self._state = "reconnecting"

    def _mark_sdk_error(self, _error: Any) -> None:
        # SDK error details intentionally stay out of application status/logs.
        self._last_error_type = "SdkFeedError"

    async def stop(self) -> None:
        task = self._task
        if task is None:
            self._state = "stopped"
            return
        if not task.done():
            self._state = "stopping"
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        self._task = None
        self._ws = None
        self._aggregator.flush()
        self._state = "stopped"

    async def wait(self) -> None:
        """Await task completion; primarily useful for orderly shutdown and tests."""
        if self._task is not None:
            await self._task

    def status(self) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        reference = self._last_message_at or self._connected_at
        age = None if reference is None else max(0.0, (now - reference).total_seconds())
        connected = self._state == "connected"
        return {
            "state": self._state,
            "connected": connected,
            "stale": bool(connected and age is not None and age > self._stale_after_seconds),
            "subscribed_instruments": self._selected_count,
            "subscribed_symbols": list(self._selected_symbols),
            "last_message_at": self._last_message_at.isoformat() if self._last_message_at else None,
            "last_candle_at": self._last_candle_at.isoformat() if self._last_candle_at else None,
            "last_error_type": self._last_error_type,
            "market_data_only": True,
            "live_execution_enabled": False,
        }
