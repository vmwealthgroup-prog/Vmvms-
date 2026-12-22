# Kotak SFeed integration notes

VM-VMS consumes Kotak Neo's official SFeed SDK through its asynchronous create_websocket() API. It must not use the removed callback subscribe() API or implement the binary protocol itself.

## Feed contract

- Authenticate using the existing in-memory KotakSessionManager session.
- Subscribe only to explicitly selected instruments resolved from the Kotak scrip master; do not invent tokens or subscribe an entire universe.
- Use one multiplexed SFeed connection, not one connection per instrument.
- Use typed SFeedScrip messages and the SDK WsToken type. Prices are already scaled by the SDK.
- Keep credentials, session tokens, raw packets and SDK exception details out of logs and API responses.
- The feed is market-data-only. No order feed and no order methods are used.

## Candle aggregation

FiveMinuteCandleAggregator aligns bars to the NSE regular session (09:15–15:30 IST). It uses exchange update timestamps, cumulative day-volume deltas, and ignores duplicate/out-of-order ticks. A bar is emitted only when a tick from a later five-minute bucket arrives. No partial bar is emitted at shutdown, no gap candles are synthesized, and no signal is evaluated intrabar.

The first cumulative-volume observation establishes the baseline, so the initial volume delta is zero. If the feed's cumulative volume resets unexpectedly, the delta is zero rather than negative. Historical candles should seed volume baselines in a later integration step if exact first-bar volume is required.

## Current scope boundary

This commit adds and tests the timestamp normalization and aggregation core only. It does not yet start a background WebSocket task, expose subscription controls, or claim that a live feed has been connected. The next integration step must bind validated scrip-master instruments to a managed async feed lifecycle and expose feed health in the dashboard. PAPER mode and all live-execution flags remain disabled.


## Managed feed lifecycle (VM-VMS implementation)

The managed read-only lifecycle lives in `backend/app/market_data/kotak_sfeed_manager.py`.

- It uses the authenticated in-memory NeoAPI client and the official `create_websocket()` async API.
- It creates one multiplexed connection and subscribes with typed `WsToken` objects.
- The input must be active `Instrument` records parsed from the validated instrument master. Only NSE cash equities and NSE index options are accepted; tokens are never accepted as free-form dashboard input.
- VM-VMS caps this first feed slice at 50 instruments, well below the SDK's documented 3,000-token ceiling.
- The SDK owns WebSocket ping/pong, reconnect, re-authentication and subscription restoration. VM-VMS tracks connection state, callback errors, last tick time, last completed candle time and stale-feed status.
- Only `SFeedScrip` touch-line messages are normalized. Unsupported message types are ignored. No depth or order-feed subscription is made.
- Completed bars are passed to an injected callback. The feed manager does not invoke the strategy engine or create paper orders.
- Shutdown cancels the managed task, exits the SDK context manager, and discards any partial candle.
- Status never returns credentials, session tokens, raw SDK exception text or packet payloads.

This implementation exposes sanitized feed health through `GET /api/kotak/feed/status` and the existing Kotak status endpoint. Starting a feed still requires a safe instrument-master selection flow. The feed is stopped before a new login, on explicit Kotak disconnect, and during application shutdown. Deterministic fake-SDK tests cover subscription, candle delivery, validation, subscription caps and shutdown. It deliberately does not expose a start button/API yet: the next integration must first provide a safe, in-memory instrument-master selection flow so dashboard users can choose actual validated NSE instruments rather than submit arbitrary tokens. Live execution remains disabled.
