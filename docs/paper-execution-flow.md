# Paper Signal-to-Order Lifecycle

## Status

This document defines the first paper-only execution integration boundary. It does not enable automatic execution, clear the paper kill switch, expose a fill endpoint, or permit live broker orders.

## Current implementation

- `ContinuousPaperScanner` validates completed candles and calculates a risk decision.
- The scanner currently emits `PAPER_SIGNAL_READY`; it does not submit an order.
- `PaperBroker` is paper-only and supports durable idempotent order intents when both the order store and intent store are configured.
- `PaperPortfolio` reconstructs positions from confirmed fills.
- `PaperProtectiveExitManager` persists protective plans and simulates exits from completed candles.
- The application starts the scanner in signal-only mode. Paper entries remain paused by the global kill switch by default.

## Required lifecycle

1. **Signal:** accept only a validated signal from a newly completed candle. The signal identity must include strategy, symbol, side, and candle timestamp.
2. **Risk:** calculate quantity using the current risk context. Include existing positions and all pending/partially filled orders in exposure checks. Reject if the kill switch is active.
3. **Order intent:** reserve a durable idempotency key before creating a paper order. Repeated delivery of the same signal must return the original order; an unresolved intent must block retries.
4. **Paper order:** create a pending paper order only. A pending order is not a fill and must not create a position.
5. **Fill:** record only an explicit simulated fill event. Apply the fill to the durable order/fill journal before updating in-memory position state.
6. **Protection:** after a confirmed fill, register the stop and target for the filled quantity. Partial fills must be protected; any unfilled remainder must be handled explicitly.
7. **Exit:** evaluate protection only against subsequent completed candles. If both stop and target are touched in one candle, use the conservative stop-first rule. Record the simulated exit as a reduce-only paper order and confirmed fill.
8. **Recovery:** after restart, reconcile order intents, paper orders, fills, positions, and protective plans. If any relationship is missing or contradictory, pause new entries and report an unhealthy state.

## Persistence requirement

The signal-to-order relationship and the stop/target levels must survive a process restart, including the interval between order submission and the first fill. Do not rely on an in-memory dictionary for this relationship. The implementation must either persist the complete execution intent before submission or provide an atomic persistence boundary that makes the order and its protection metadata recoverable together.

An order whose submission outcome is uncertain must not be blindly retried. Reconcile its durable intent and order record first.

## Activation boundary

The first implementation must remain paper-only. The application continues to start in signal-only mode, with:
- live trading disabled;
- live order adapter disabled;
- paper kill switch active by default;
- no public endpoint that can clear the kill switch or fabricate a fill;
- no change to the dashboard layout or production settings.

Automatic paper execution may be enabled only through a separately reviewed, explicit paper-mode control after the lifecycle and recovery tests pass. This does not authorize live trading.

## Acceptance tests

- Duplicate signal delivery creates at most one pending paper order.
- Reusing an idempotency key with different order details is rejected.
- Risk rejection creates no order.
- Kill switch activation prevents new entries.
- Pending orders count against position and duplicate-symbol limits.
- Pending orders do not create positions.
- Partial fills create positions only for confirmed filled quantity.
- Every confirmed entry fill has a persisted protective plan.
- Stop/target exits reduce, and never reverse, the open position.
- A restart at each lifecycle boundary either recovers the same state or fails closed.
- A stale, incomplete, conflicting, or duplicate candle cannot trigger an order or exit.
- All tests run without any live broker adapter or network order placement.

## Non-goals

This change does not implement Kotak live order placement, live stop orders, automatic capital allocation, or a dashboard redesign.
