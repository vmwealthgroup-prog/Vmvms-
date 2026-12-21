import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from backend.app.market_data.instruments import Instrument, InstrumentKind
from backend.app.market_data.kotak_sfeed_manager import KotakSFeedManager


IST = ZoneInfo("Asia/Kolkata")


class FakeScrip:
    def __init__(self, token: str, at: str, price: float, volume: float, symbol="RELIANCE-EQ"):
        self.exchange_segment = "nse_cm"
        self.instrument_token = token
        self.trading_symbol = symbol
        self.last_update_time = datetime.fromisoformat(at).replace(tzinfo=IST)
        self.last_trade_time = None
        self.last_traded_price = price
        self.volume_traded_today = volume


class FakeWs:
    def __init__(self, messages):
        self.messages = messages
        self.tokens = []
        self.closed = False
        self.on_connect = None
        self.on_disconnect = None
        self.on_error = None

    async def __aenter__(self):
        if self.on_connect:
            self.on_connect()
        return self

    async def __aexit__(self, *_):
        self.closed = True

    async def subscribe_scrips(self, tokens):
        self.tokens = tokens

    def __aiter__(self):
        async def generate():
            for message in self.messages:
                yield message
        return generate()


class FakeClient:
    def __init__(self, ws):
        self.ws = ws
        self.kwargs = None

    def create_websocket(self, **kwargs):
        self.kwargs = kwargs
        return self.ws


def equity(token="2885"):
    return Instrument(
        symbol="RELIANCE-EQ", exchange="NSE", kind=InstrumentKind.EQUITY,
        token=token, active=True,
    )


def test_manager_subscribes_only_validated_instruments_and_emits_completed_bar():
    async def scenario():
        invalid = FakeScrip("2885", "2026-12-21T09:15:01", 99, 990)
        invalid.last_update_time = 0  # SDK sentinel: no exchange update timestamp yet
        invalid.last_trade_time = 0
        ws = FakeWs([
            invalid,
            FakeScrip("2885", "2026-12-21T09:15:01", 100, 1000),
            FakeScrip("2885", "2026-12-21T09:17:00", 102, 1010),
            FakeScrip("2885", "2026-12-21T09:20:01", 103, 1025),
        ])
        client = FakeClient(ws)
        candles = []
        manager = KotakSFeedManager(
            lambda: client, candles.append,
            sdk_types_factory=lambda: (FakeScrip, lambda segment, token: (segment, token)),
        )

        await manager.start([equity()])
        await manager.wait()

        assert ws.tokens == [("nse_cm", "2885")]
        assert client.kwargs["max_subscriptions"] == 3000
        assert client.kwargs["max_reconnect_attempts"] == 5
        assert len(candles) == 1
        assert candles[0].complete is True
        assert candles[0].close == 102
        assert manager.status()["state"] == "disconnected"
        assert manager.status()["live_execution_enabled"] is False

    asyncio.run(scenario())



def test_manager_accepts_full_fno_cash_universe_above_old_50_symbol_cap():
    async def scenario():
        selected = [equity(str(10000 + index)) for index in range(125)]
        ws = FakeWs([])
        client = FakeClient(ws)
        manager = KotakSFeedManager(
            lambda: client,
            sdk_types_factory=lambda: (FakeScrip, lambda segment, token: (segment, token)),
        )
        await manager.start(selected)
        await manager.wait()
        assert len(ws.tokens) == 125
        assert client.kwargs["max_subscriptions"] == 3000
        assert manager.status()["subscribed_instruments"] == 125
    asyncio.run(scenario())



def test_manager_requires_authenticated_client():
    async def scenario():
        manager = KotakSFeedManager(lambda: None)
        with pytest.raises(RuntimeError, match="Connect Kotak"):
            await manager.start([equity()])
    asyncio.run(scenario())


def test_manager_rejects_unvalidated_or_duplicate_instruments():
    async def scenario():
        manager = KotakSFeedManager(lambda: object())
        with pytest.raises(ValueError, match="validated instrument-master"):
            await manager.start([{"symbol": "FAKE", "token": "1"}])
        with pytest.raises(ValueError, match="Duplicate"):
            await manager.start([equity(), equity()])
    asyncio.run(scenario())


def test_manager_enforces_small_subscription_limit():
    async def scenario():
        manager = KotakSFeedManager(lambda: object(), max_instruments=1)
        with pytest.raises(ValueError, match="limited to 1"):
            await manager.start([equity("1"), equity("2")])
    asyncio.run(scenario())


def test_stop_cancels_feed_and_clears_status():
    async def scenario():
        entered = asyncio.Event()

        class BlockingWs(FakeWs):
            async def __aenter__(self):
                entered.set()
                return self

            def __aiter__(self):
                async def generate():
                    await asyncio.Event().wait()
                    if False:
                        yield None
                return generate()

        ws = BlockingWs([])
        manager = KotakSFeedManager(
            lambda: FakeClient(ws),
            sdk_types_factory=lambda: (FakeScrip, lambda segment, token: (segment, token)),
        )
        await manager.start([equity()])
        await entered.wait()
        await manager.stop()
        assert manager.status()["state"] == "stopped"
        assert manager.status()["subscribed_instruments"] == 1
        assert ws.closed is True

    asyncio.run(scenario())



@pytest.mark.parametrize("value", [0, -1, True, float("nan"), float("inf"), "20"])
def test_manager_rejects_invalid_stale_threshold(value):
    with pytest.raises(ValueError, match="stale_after_seconds"):
        KotakSFeedManager(lambda: object(), stale_after_seconds=value)


@pytest.mark.parametrize("value", [0, -1, True, 1.5, 3001, "5"])
def test_manager_rejects_invalid_subscription_limit(value):
    with pytest.raises(ValueError, match="max_instruments"):
        KotakSFeedManager(lambda: object(), max_instruments=value)



def test_manager_ignores_unsubscribed_tokens_and_uses_master_symbol():
    async def scenario():
        ws = FakeWs([
            FakeScrip("9999", "2026-12-21T09:15:01", 500, 5000, "UNSUBSCRIBED"),
            FakeScrip("2885", "2026-12-21T09:15:02", 100, 1000, "SPOOFED-SYMBOL"),
            FakeScrip("2885", "2026-12-21T09:20:01", 101, 1010, "SPOOFED-SYMBOL"),
        ])
        candles = []
        manager = KotakSFeedManager(
            lambda: FakeClient(ws), candles.append,
            sdk_types_factory=lambda: (FakeScrip, lambda segment, token: (segment, token)),
        )
        await manager.start([equity()])
        await manager.wait()
        assert len(candles) == 1
        assert candles[0].symbol == "RELIANCE-EQ"
        assert candles[0].close == 100
    asyncio.run(scenario())
