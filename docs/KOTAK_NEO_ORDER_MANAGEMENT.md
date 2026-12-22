# VM-VMS — Kotak Neo Order Management

## Scope
Kotak Neo is the sole broker integration for VM-VMS. This module owns broker-compatible order lifecycle semantics while keeping strategy evaluation independent from execution.

## Safety invariants
- PAPER is the only enabled execution mode.
- No live order endpoint, live adapter, or broker order placement is enabled by this specification.
- The global kill switch blocks new paper submissions and all future execution adapters.
- A scanner signal is not an order. An order requires a fresh quote, validated instrument metadata, risk approval, and an explicit user confirmation.
- Never infer a fill from an order acknowledgement.
- Never retry an order placement after an ambiguous timeout until broker/order-book reconciliation proves whether the original order exists.
- Every state transition is idempotent and auditable.

## Canonical order lifecycle
- CREATED: validated local intent, not yet submitted.
- SUBMISSION_PENDING: paper submission transaction started.
- OPEN: accepted and awaiting execution.
- PARTIALLY_FILLED: one or more executions received, remaining quantity positive.
- FILLED: cumulative filled quantity equals order quantity.
- CANCEL_PENDING: cancellation requested, awaiting authoritative result.
- CANCELLED: broker/paper engine confirms cancellation; retain any partial fills.
- REJECTED: authoritative rejection with reason.
- EXPIRED: validity window elapsed without execution.
- UNKNOWN: external state cannot be reconciled; block duplicate submission and require reconciliation.

Terminal states: FILLED, CANCELLED, REJECTED, EXPIRED. CANCELLED may still have non-zero cumulative filled quantity.

## Order record contract
Persist at minimum:
- internal_order_id (stable UUID)
- idempotency_key (unique per user intent)
- signal_id (nullable for manual orders)
- broker (KOTAK_NEO)
- execution_mode (PAPER)
- exchange, segment, trading_symbol, instrument_token
- product, transaction_type, order_type, validity
- requested_quantity, filled_quantity, pending_quantity
- limit_price, trigger_price, average_fill_price
- status, rejection_reason
- broker_order_id (nullable until acknowledged)
- created_at, updated_at, last_broker_event_at
- version (optimistic concurrency)
- audit/event history

## Validation before paper submission
1. Verify local request and explicit confirmation.
2. Verify execution mode is PAPER and global kill switch is not active.
3. Verify signal remains ACTIVE and unexpired when signal-driven.
4. Verify instrument is present in the current Kotak instrument master and trading session is valid.
5. Verify quote freshness, bid/ask integrity, spread, tick size and lot-size multiples.
6. Verify order type fields: LIMIT requires a valid limit price; STOP_LIMIT requires valid trigger and limit prices; MARKET must not accept a price; unsupported broker order types fail closed.
7. Verify risk sizing, stop geometry, configured risk per trade, daily loss, consecutive losses, open-position limit and minimum reward/risk.
8. Persist the intent and idempotency key before simulated submission.

## Event processing
- Treat broker acknowledgements, order updates, trade executions and snapshots as distinct event types.
- Deduplicate events by broker event/trade identifier; if absent, use a stable canonical event fingerprint.
- Apply cumulative fill quantities monotonically; reject impossible regressions or overfills and flag reconciliation.
- Compute average fill price from execution records, not order acknowledgement prices.
- Preserve partial fills when cancellation completes.
- On reconnect, fetch order book, trade book and positions, then reconcile local state before accepting new intents.
- An unresolved order enters UNKNOWN and blocks another order with the same idempotency key/instrument-side intent.

## API contract (paper-only)
Planned endpoints:
- POST /api/orders/preview — validate and calculate; never submits.
- POST /api/orders — paper-only submission after explicit confirmation and all risk gates.
- GET /api/orders — local order book.
- GET /api/orders/{internal_order_id} — order detail and event history.
- POST /api/orders/{internal_order_id}/cancel — paper cancellation.
- GET /api/trades — simulated executions.
- GET /api/positions — positions derived from fills.
- POST /api/orders/reconcile — local paper ledger reconciliation; no live broker calls.

## Dashboard
Add an Order Entry / Review surface consistent with the existing dark dashboard:
- instrument, exchange, product, BUY/SELL
- MARKET / LIMIT / STOP_LIMIT only when supported
- quantity, limit and trigger price
- estimated notional, risk, stop, target and reward/risk
- explicit PAPER label and confirmation
- Order Book, Trade Book and Positions tabs
- statuses, partial-fill quantity, average fill, rejection/cancellation reason
- no enabled Live selector or live order button

## Test gates
- legal and illegal state transitions
- duplicate submission/idempotency
- partial fill then cancel
- partial fill then complete fill
- duplicate and out-of-order events
- acknowledgement without fill
- ambiguous submission timeout and UNKNOWN state
- reconnect reconciliation
- lot-size/tick-size validation
- stale quote and invalid spread rejection
- daily loss, loss-streak, open-position and kill-switch blocks
- restart recovery and durable event history

## Delivery sequence
1. Define order models, enums, transition validator and event ledger.
2. Implement paper order service with idempotent submission/cancel and simulated fills.
3. Derive trade book and positions from execution events.
4. Add API endpoints and dashboard Order Book / Trade Book / Positions.
5. Add Kotak Neo authentication and read-only broker reconciliation only after the paper lifecycle is tested.
6. Any live execution requires a separate explicit authorization and independent safety review.
