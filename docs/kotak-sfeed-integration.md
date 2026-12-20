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
