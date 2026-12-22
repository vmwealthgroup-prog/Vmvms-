# Manual Order Confirmation and Live Execution Boundary

## Purpose

Define the dashboard workflow for an explicitly user-initiated BUY or SELL. A button press opens an order review; it does not itself submit an order. A separate confirmation is required.

## Current release boundary

VM-VMS currently supports PAPER mode only.

- `Settings.enforce_paper_only` rejects live mode and any live execution flags at application startup.
- `KotakLiveBroker.execution_available` is always false.
- `KotakLiveBroker.submit` raises an error and contains no Kotak order-placement SDK call.
- `/api/status` reports live trading, live adapter and manual order API as disabled.
- Kotak integration is currently a read-only market-data session.

Therefore, the dashboard must not claim that a LIVE order can be submitted. A LIVE choice, if shown for planning, must be disabled and labelled “Not available in this release”. Do not add an endpoint that pretends to submit or silently falls back to PAPER.

## User interaction

1. User selects an instrument and presses BUY or SELL.
2. Open a confirmation dialog showing exchange, tradingsymbol, product, side, quantity, order type, limit/trigger price where applicable, and a fresh quote timestamp.
3. User chooses PAPER. PAPER order can be submitted only through the existing paper order workflow and its risk controls.
4. LIVE remains disabled until a separately reviewed live broker implementation and readiness gates exist.
5. If LIVE becomes available in a future approved release, require all of:
   - master live-trading permission enabled by backend configuration;
   - manual-live permission enabled;
   - broker session and order API health confirmed;
   - kill switch inactive;
   - fresh market quote and valid instrument metadata;
   - mandatory risk approval;
   - explicit final confirmation showing the exact order details.
6. Submit once with a unique client order reference. On timeout, reconcile broker order book by that reference before any retry. Never blind-retry.
7. Show broker order ID and actual broker status. Acknowledgement is not a fill; only broker-confirmed fills update positions and P&L.

## Backend contract for a future live release

A manual order request must contain a client-generated idempotency key and validated instrument identity, side, quantity, order type and prices. The backend—not the browser—must enforce mode and permissions, validate the active broker session, obtain a fresh quote, run the central Risk Manager, persist an audit event, and submit through the shared Execution Service.

The dashboard must never call the Kotak SDK directly. Manual and strategy-originated orders must use the same execution service and risk gate. Source-specific permission checks are additional gates, not risk bypasses.

## Non-negotiable safeguards

- PAPER remains the default.
- Automatic LIVE execution remains OFF.
- No live order submission until the real Kotak adapter is implemented, independently tested and explicitly approved.
- No credentials or TOTP/MPIN values in logs, browser storage or Git.
- No fallback from LIVE to PAPER or PAPER to LIVE.
- Kill switch blocks new entries.
- Order timeouts require reconciliation.
- Partial fills and rejected/cancelled orders must be represented accurately.
- Dashboard confirmation must display the exact order that will be sent; any changed price/quantity requires a new confirmation.

## Acceptance tests before any live release

- BUY and SELL confirmation displays exact instrument and quantity.
- Cancel closes the dialog without creating an order.
- Stale quote, missing instrument metadata, disconnected broker, active kill switch and risk rejection all block submission.
- Repeated client order reference does not create a second order.
- Timeout reconciles before retry.
- Broker acknowledgement does not create a position.
- Only confirmed fills update positions and P&L.
- User can distinguish PAPER and LIVE in every order, position and audit view.
- Automated tests prove live execution is unavailable by default and no live SDK call occurs in PAPER mode.

## Kotak Neo SDK contract review (22 December 2026)

The official Kotak Neo Python SDK documentation confirms these client methods:

- `client.place_order(...)` accepts `exchange_segment`, `product`, `price`, `order_type`, `quantity`, `validity`, `trading_symbol`, `transaction_type`, and optional `amo`, `disclosed_quantity`, `trigger_price`, and `tag`.
- `client.order_report()` returns the order book; `client.order_report(order_id=...)` retrieves one order.
- The documented order acknowledgement includes `nOrdNo`, `stat`, and `stCode`. An acknowledgement is not proof of execution; the order book/trade report must be reconciled for status and fills.
- The REST API uses the active authenticated session and broker-provided base URL/session credentials. The official SDK abstracts those details. VM-VMS must not manually construct or log session headers/tokens.
- Instrument mapping must use the exact exchange segment and trading symbol from the current Kotak scrip master. Do not infer an exchange segment from a display symbol.
- The SDK docs describe market, limit and stop order types, and allowed product/validity values. The app must validate these against the selected instrument and exchange before a future submission.
- The SDK documentation says market protection is sent as zero by the Python helper; this must be reviewed before relying on market orders in a live release.
- Kotak's REST trading API documentation states bracket and cover orders have been discontinued on Trade APIs since 1 April 2026. VM-VMS must not build a live order workflow that depends on those order types.

### Implementation decision

The existing session manager creates the official SDK client and retains it after TOTP + MPIN validation, so the future adapter can receive that authenticated client through dependency injection. However, this is currently a market-data session lifecycle, not a production-ready trading authorization boundary.

Before enabling the adapter, separately verify the installed SDK version and runtime signatures against the pinned dependency, confirm the returned session is a trade-enabled session, and add contract tests with a fake client. Then add persistent order intents/idempotency, pre-submit risk checks, post-submit order reconciliation, and authenticated local dashboard controls. Do not call `place_order` from this documentation-only step.

### Official references reviewed

- Kotak Neo Python SDK `place_order`: https://github.com/Kotak-Neo/kotak-neo-python/blob/main/docs/functions/orders/place_order.md
- Kotak Neo Python SDK `order_report`: https://github.com/Kotak-Neo/kotak-neo-python/blob/main/docs/functions/orders/order_report.md
- Kotak Neo REST trading API fields and response: https://github.com/Kotak-Neo/Kotak-Neo/blob/main/docs/trading-apis.md
- Kotak Neo REST order report API: https://github.com/Kotak-Neo/Kotak-Neo/blob/main/docs/order-report-apis.md