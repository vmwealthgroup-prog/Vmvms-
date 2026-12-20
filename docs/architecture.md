# VM-VMS 1.0 — System Architecture

## 1. Component topology

Market data adapters -> validation/normalisation -> instrument master -> candle builder -> indicators -> cash/options scanners -> strategy state machine -> risk engine -> paper order manager -> paper portfolio -> dashboard/journal.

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
- Provider integrations: isolated adapter interfaces; no provider is assumed until credentials, terms, endpoints and data entitlements are verified.

## 3. Suggested source layout

```text
backend/app/
  api/
  config.py
  market_data/
    adapters/
    candles.py
    validation.py
    instruments.py
  indicators/
  scanner/
  strategy/
  risk/
  execution/
    paper_broker.py
    fill_simulator.py
    portfolio.py
  backtest/
  database/
  services/
backend/tests/
frontend/
docs/
research/
.env.example
README.md
```

## 4. Service contracts

### Market data
Provide typed, timestamped quotes and candles. Validate symbol, exchange, timezone, session, monotonic timestamps, duplicates, missing intervals, OHLC consistency and quote age. Expose source health and data gaps.

### Instrument master
Provide versioned instrument snapshots. Resolve cash symbols and option contracts by underlying, expiry, strike and option type. Never hardcode lot size or expiry. Reject stale or ambiguous mappings.

### Indicators and scanner
Consume completed validated candles. Return indicator snapshots and candidate records with explicit filter results. Avoid shared mutable indicator state across symbols.

### Strategy
Consume candidate/indicator snapshots and produce deterministic signal-state transitions. Strategy does not place orders and cannot bypass risk.

### Risk engine
Pure decision service that returns APPROVE or REJECT with reason codes and calculated quantity. It is called immediately before every paper order and on relevant position changes.

### Paper execution
Only execution implementation in VM-VMS 1.0. Support pending, partially filled, filled, cancelled, rejected and expired orders; conservative price simulation; fees; slippage; tick rounding; and gap-through-stop handling.

### Backtester
Replay historical events in timestamp order. Use the same strategy and risk logic as paper mode where practical. Prevent look-ahead, survivorship and contract-selection leakage.

## 5. Data model

Minimum entities:
- instruments and instrument_master_versions
- candles and quotes
- scanner_candidates
- strategy_instances and strategy_signals
- risk_decisions and risk_events
- paper_orders and paper_fills
- paper_positions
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
- POST /api/paper/close-position (paper only)
- GET /api/risk
- GET /api/journal
- POST /api/backtests
- GET /api/backtests/{run_id}

All mutation endpoints require validation, audit logging and idempotency where appropriate. No live-order endpoint is defined.

## 7. Paper-only security boundary

- Register only a paper execution adapter.
- Do not implement a live broker order adapter or live order endpoint.
- Live execution flags default false and are validated at startup.
- If configuration requests live mode, fail startup or force a safe error; never silently fall back to a live path.
- No broker trading credentials are required.
- Frontend controls are not security boundaries.
- Paper order service must reject any execution mode other than PAPER.
- Kill switch blocks new entries and follows an explicit policy for simulated open positions.
- Log every rejected live-mode or unsupported execution request.
- Tests must assert no live network/order client can be constructed.

Suggested environment defaults are in .env.example. These values are safety defaults, not a promise that all market-data integrations are configured.
