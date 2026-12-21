# VM-VMS 1.0 — System Architecture

## 1. Component topology

Kotak market data -> validation/normalisation -> instrument master -> candle builder -> indicators -> cash/options scanners -> strategy state machine -> shared risk engine -> execution interface -> selected adapter -> portfolio/journal/dashboard.

Paper execution is active for development. The Kotak live execution adapter boundary is present but hard-locked; it cannot submit orders in this release.

Historical data store -> backtest runner -> metrics/walk-forward reports -> versioned strategy configuration.

## 2. Suggested stack

- Backend: Python and FastAPI.
- Calculations: Pandas and NumPy.
- Real-time dashboard updates: WebSockets.
- Persistence: PostgreSQL.
- Cache/event coordination: Redis where justified.
- Frontend: Next.js, TypeScript and Tailwind.
- Charts: Recharts.
- Tests: Pytest.
- Provider integrations: isolated adapter interfaces; credentials, terms, endpoints and data entitlements must be verified.

## 3. Execution adapter boundary

Strategy and risk services must depend on the shared `ExecutionAdapter` protocol, not on a broker SDK or a concrete broker implementation.

- `PaperBroker`: in-memory paper adapter; no broker order network capability.
- `KotakLiveBroker`: fail-closed scaffold only. It has no SDK order-placement calls, cannot resume entries, and rejects every submit attempt.
- The selected adapter must enforce its own safety checks. UI state and environment flags are not security boundaries.
- Paper remains the only available execution mode. The live adapter is not production-ready and cannot be activated by changing a flag.

A future live implementation requires a separate reviewed change covering broker API contracts, account/order reconciliation, idempotency, partial fills, rejects, timeouts, reconnect behavior, audit records, kill-switch semantics, and explicit user approval. No live order endpoint is exposed in this release.

## 4. Service contracts

### Market data and instruments
Provide typed, timestamped quotes and candles. Validate symbol, exchange, timezone, session, monotonic timestamps, duplicates, missing intervals, OHLC consistency and quote age. Resolve cash symbols and option contracts by underlying, expiry, strike and option type. Never hardcode lot size or expiry. Reject stale or ambiguous mappings.

### Indicators and scanner
Consume completed validated candles. Return indicator snapshots and candidate records with explicit filter results. Avoid shared mutable indicator state across symbols.

### Strategy
Consume candidate/indicator snapshots and produce deterministic signal-state transitions. Strategy does not place orders and cannot bypass risk.

### Risk engine
Pure decision service that returns APPROVE or REJECT with reason codes and calculated quantity. It must be called immediately before every order submission and on relevant position changes.

### Execution
Use the common adapter interface. Paper orders must pass the risk-gated pipeline; direct manual order creation remains disabled. The Kotak live scaffold rejects submissions unconditionally.

### Positions and portfolio
Create or change a position only from a confirmed execution fill; pending orders and signals are not positions. The in-memory `PositionBook` is keyed by execution mode and symbol, applies weighted-average cost, realizes PnL on closes and reversals, deduplicates fill IDs, and marks unrealized PnL from explicit prices. `PaperPortfolio` composes the paper broker and position book so each explicit simulated fill is applied immediately. Paper orders do not fill automatically; a caller must provide an explicit simulated fill price and quantity. Snapshots report realized and unrealized PnL only; they do not represent cash, margin, buying power, fees, taxes or funding. `SQLiteFillJournal` optionally persists immutable confirmed fills with unique fill IDs and deterministic replay. `SQLitePaperOrderStore` additionally persists paper order state and atomically records each simulated fill with its updated order state. `PaperPortfolio` can rebuild both pending/partially filled paper orders and positions after restart, then continue a restored partial order. This is local paper-trading recovery, not broker reconciliation: it does not reconcile with Kotak, and cash, margin, fees, taxes and buying power are not persisted. A future production persistence layer must reconcile fills, open orders, broker positions and cash independently before live execution can be considered.

### Backtester
Replay historical events in timestamp order. Use the same strategy and risk logic as paper mode where practical. Prevent look-ahead, survivorship and contract-selection leakage.

## 5. Data model

Minimum entities:
- instruments and instrument_master_versions
- candles and quotes
- scanner_candidates
- strategy_instances and strategy_signals
- risk_decisions and risk_events
- orders, fills and positions with explicit execution mode
- trade_journal
- backtest_runs and backtest_metrics
- application_audit_events

Persist timestamps in UTC and display in Asia/Kolkata. Preserve exchange timestamps and source timestamps separately.

## 6. API surface (proposed)

- GET /api/health
- GET /api/status
- GET /api/instruments
- GET /api/scanner/cash
- GET /api/scanner/options
- GET /api/signals
- GET /api/paper/orders
- GET /api/paper/positions
- GET /api/paper/portfolio
- POST /api/paper/pause
- POST /api/paper/resume
- GET /api/risk
- GET /api/journal
- POST /api/backtests
- GET /api/backtests/{run_id}

All mutation endpoints require validation, audit logging and idempotency where appropriate. No live-order endpoint is exposed.

## 7. Safety defaults

- `PAPER` is the only supported execution mode in this release.
- Live execution flags default false and startup validation rejects attempts to enable them.
- The Kotak live adapter is deliberately non-functional for order placement.
- The global kill switch blocks new paper entries by default.
- Broker market-data connectivity does not imply permission or capability to place live orders.
- Tests assert that live submission and resume attempts fail closed.

Suggested environment defaults are in `.env.example`. These values are safety defaults, not a promise that all market-data integrations are configured.
