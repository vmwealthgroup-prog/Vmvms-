# VM-VMS 1.0 — Implementation Roadmap and QA

## Phase 0 — Repository and safety foundation
- Establish backend/frontend structure and dependency management.
- Add typed settings and startup validation.
- Enforce PAPER-only execution by construction.
- Add health/status endpoints and structured logging.
- Add CI, formatting, linting and unit-test workflow.

Exit criteria: application starts in paper mode; unsupported live mode is rejected; no live order client exists.

## Phase 1 — Data and instrument layer
- Define provider-neutral quote, candle and instrument schemas.
- Implement historical-file/replay adapter first.
- Add exchange calendar and session handling.
- Add data quality, stale quote, gap and duplicate detection.
- Add versioned cash and option instrument master.

Exit criteria: deterministic candle construction and safe rejection of invalid/stale data.

## Phase 2 — Indicators and scanners
- Implement VWAP, EMA 9/20/200, ATR 14 and time-of-day RVOL.
- Implement cash momentum/liquidity scanner.
- Implement underlying-driven index-options contract scanner.
- Implement score and human-readable rejection reasons.

Exit criteria: deterministic scanner fixtures and indicator tests, including session reset and incomplete candles.

## Phase 3 — Strategy engine
- Implement long and short first-pullback state machine.
- Use completed 5-minute candles only.
- Add signal expiry, duplicate prevention and restart recovery.
- Record all state transitions and strategy configuration.

Exit criteria: golden test fixtures prove signal timing and no look-ahead.

## Phase 4 — Risk and paper execution
- Implement cash and option position sizing.
- Implement daily loss, consecutive-loss and open-position limits.
- Implement paper order lifecycle, partial fills, slippage, spread and fees.
- Implement targets, stops, trailing and session square-off.
- Add reconciliation and idempotency.

Exit criteria: lifecycle and failure-mode tests pass; live order submission is impossible.

## Phase 5 — Backtesting
- Build event-driven replay using the same strategy/risk logic.
- Add cash and historical option-contract datasets.
- Add transaction costs, spread, slippage, partial fills and gap-through-stop.
- Add train/test split, walk-forward and regime reports.
- Prevent look-ahead, survivorship and current-contract leakage.

Exit criteria: reproducible runs with data/config/version hashes and complete performance metrics.

## Phase 6 — Dashboard
- Market overview and feed health.
- Cash and options scanner.
- Signal details and rejection reasons.
- Paper orders, positions, P&L and risk panel.
- Trade journal and backtest reports.
- Paper pause/resume and simulated close controls.

Exit criteria: UI is driven by backend state; no UI-only safety assumptions.

## Phase 7 — Paper observation
- Observe across trending, sideways, volatile and low-volume sessions.
- Compare simulated fills with executable quote conditions.
- Review rejected candidates, data outages and stop behaviour.
- Tune only using controlled, versioned experiments.
- Publish a paper validation report; do not claim profitability from a short sample.

## Test matrix

### Indicators and scanner
- VWAP session reset and cumulative volume.
- EMA/ATR warm-up and missing candles.
- RVOL same-time-of-day calculation.
- Duplicate/out-of-order candles.
- Spread, stale quote and invalid contract rejection.

### Strategy
- Long and short mirrored fixtures.
- First pullback only.
- Confirmation on closed 5-minute candle.
- No intrabar or look-ahead entries.
- Expired setup and duplicate signal prevention.
- Restart recovery from each state.

### Risk
- Quantity and lot-size rounding.
- Costs included in risk.
- Zero/negative stop distance rejection.
- Daily loss and consecutive-loss lockout.
- Max positions and aggregate exposure.
- Zero-lot option rejection.

### Paper execution
- Next eligible price fill.
- Bid/ask-aware marketable fill.
- Limit not touched -> no fill.
- Partial fill, rejection, cancellation and expiry.
- Gap-through-stop.
- Tick-size rounding and fees.
- Idempotent order submission and restart reconciliation.

### Safety
- Live flags false by default.
- Live mode configuration fails closed.
- No live order endpoint or adapter.
- UI cannot override backend paper-only enforcement.
- Kill switch blocks new entries.
- Credentials are not logged.

## Backtest metrics

Report trade count, net P&L after costs, win rate, average winner/loser, profit factor, expectancy, maximum drawdown, largest losing streak, exposure, slippage, fill rate, long/short split, cash/options split, time-of-day split and regime split.

Backtest results are research evidence, not a guarantee of future results. Require out-of-sample and walk-forward validation before considering any strategy suitable for further paper observation.
