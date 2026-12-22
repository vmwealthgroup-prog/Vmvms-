# Next-candle paper fill model

The paper fill simulator is an isolated, paper-only component. It does not connect to Kotak or any live broker.

## Rules

- A signal's completed 5-minute candle timestamp is persisted with its submitted paper order.
- The signal candle itself is never eligible for a fill.
- The first later completed 5-minute candle for the same symbol is eligible.
- A BUY fills at candle open plus adverse slippage; a SELL fills at candle open minus adverse slippage.
- Slippage is configured in basis points and validated between 0 and 500 bps. The default is 5 bps.
- The simulator fills the remaining order quantity at once. The underlying paper broker still supports partial fills through its explicit-fill API, but this simulator does not model queue-based partial liquidity.
- The paper broker's durable terminal order state prevents a replay from creating a second fill if a process stops after the fill commit.
- Protective stop/target registration occurs only after the fill is confirmed by the existing execution coordinator.

This is a deterministic simulation assumption, not a prediction or guarantee of real market execution. It does not model bid/ask spread, queue priority, market impact, exchange latency, fees, taxes, or liquidity.

## Activation boundary

This component is not connected to scanner startup, public API, or dashboard controls. Scanner behavior remains signal-only by default. Paper execution remains opt-in at the service integration layer; live execution remains disabled.

## Tests

Covers adverse BUY/SELL slippage, no same-candle fill, rejection of incomplete candles, duplicate-candle replay, and persistence of the signal-candle boundary across restart.
