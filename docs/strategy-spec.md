# VM-VMS 1.0 — Strategy Specification

## 1. Scope and fixed settings

| Setting | VM-VMS 1.0 |
|---|---|
| Market | NSE cash equities and NSE index options |
| Confirmation timeframe | Completed 5-minute candles |
| Context timeframe | 15-minute candles and daily levels |
| Execution | Paper only |
| Live execution | Disabled; no live order adapter |
| Directions | Long and short where instrument rules permit |
| Strategy | Volatility momentum + first pullback |

The 5-minute candle must be closed before it can confirm a signal. No intrabar or repainting signal is eligible for entry.

## 2. Instruments

### Cash equities
Use an exchange instrument master and configurable eligible-symbol universe. Initial research filters may include price ₹50–₹2,000, daily absolute change of at least 3%, and time-of-day relative volume (RVOL) of at least 2.0. These are configurable discovery filters, not guaranteed performance thresholds.

Reject securities with inadequate liquidity, stale quotes, unsuitable spreads, missing data, or exchange/broker restrictions. Short signals must respect the instrument's actual short-selling and settlement constraints; the paper engine must label the assumed product type and not imply that every cash short is executable.

### Index options
Initial underlying universe: NIFTY and BANKNIFTY, subject to current exchange contract availability and specifications. Generate directional signals from the underlying index, then select an eligible option contract from the current instrument master.

Initial selection preference: near-ATM or one-strike ITM contract. Require valid expiry, strike, option type, lot size, quote freshness, traded volume, open interest, bid/ask and spread checks. Exclude expiry-day trading in the first release until separately tested. Do not hardcode contract symbols, lot sizes or expiry dates.

For a bullish underlying signal, evaluate a call; for a bearish signal, evaluate a put. Premium execution and P&L must use option-premium prices and realistic bid/ask assumptions. Underlying structural invalidation and option-premium stop execution are separate concepts.

## 3. Indicators

- Session VWAP, reset at the exchange session boundary.
- EMA(9), EMA(20), EMA(200) on 5-minute candles.
- ATR(14) on 5-minute candles.
- Time-of-day RVOL, comparing current cumulative or equivalent interval volume with historical volume at the same time of day.
- Previous-day high and low.
- Opening range, initially first 15 minutes.
- Optional 15-minute trend context.

Indicators must be calculated from chronological, validated data. Missing candles must not be silently fabricated. Store indicator and strategy versions with every signal.

## 4. Scanner

### Cash discovery filters
- Configurable price range and percentage move.
- RVOL >= 2.0; RVOL >= 3.0 is a preferred ranking tier.
- Minimum traded value and liquidity.
- Maximum spread and quote-age limits.
- Volatility floor based on ATR.
- Long candidates: price above VWAP and EMA9 > EMA20.
- Short candidates: price below VWAP and EMA9 < EMA20.

### Options contract filters
- Underlying has a qualifying directional candidate.
- Current, non-expired contract metadata.
- Valid and fresh bid/ask quotes.
- Configurable minimum volume and open interest.
- Configurable maximum absolute and percentage spread.
- Adequate depth and premium; reject zero, crossed or stale quotes.

Initial scanner score (ranking only; mandatory rules remain mandatory):
- RVOL: 25 points.
- Momentum: 20 points.
- VWAP/EMA alignment: 20 points.
- Breakout/pullback structure: 20 points.
- Liquidity/spread quality: 15 points.
- Minimum score to enter validation: 70/100.

Every candidate must expose pass/fail reasons. A score cannot override a failed safety or strategy condition.

## 5. Long entry — first pullback

1. Candidate passes discovery and liquidity filters.
2. Price is above session VWAP.
3. EMA9 > EMA20; broader context is evaluated with EMA200 and 15-minute structure.
4. A breakout or impulse is confirmed with above-average participation.
5. Wait for the first pullback toward VWAP, EMA9 or the breakout support area.
6. Pullback volume contracts relative to the impulse.
7. A completed bullish 5-minute candle confirms support and closes above the prior candle high.
8. Entry is simulated at the next eligible executable price, never retroactively at the signal candle close.
9. Risk engine approves the order before paper submission.

Do not chase an extended move. Reject a setup if the structural stop is too wide for the risk budget or the entry is materially extended from the planned support.

## 6. Short entry — mirrored setup

1. Price below VWAP and EMA9 < EMA20.
2. Lower-high/lower-low structure or confirmed breakdown.
3. Downward impulse with above-average participation.
4. First pullback toward VWAP, EMA9 or breakdown resistance.
5. Pullback volume contracts.
6. Completed bearish 5-minute candle confirms rejection and closes below the prior candle low.
7. Simulate at the next eligible executable price.
8. Apply instrument-specific short eligibility and risk checks.

## 7. Stop-loss

Cash long: below confirmed pullback swing low minus a buffer.
Cash short: above confirmed pullback swing high plus a buffer.

Buffer must account for tick size, spread and expected slippage. ATR(14) is a volatility sanity check; reject stops that are structurally invalid, unrealistically tight, or too wide for the approved risk budget.

For options, track underlying structural invalidation separately from premium-based simulated exit. Never convert underlying points directly into option-premium stop points using a fixed multiplier. Premium stop logic must use option data and be validated independently.

Initial stop may never be widened. Missing or invalid stop means reject the trade.

## 8. Targets and trailing stop

Define 1R as absolute entry-to-initial-stop distance in the traded instrument's price units.

Initial configurable management policy:
- +1R: reduce risk; move stop toward breakeven only if the execution model and costs permit.
- +1.5R: take up to 50% partial profit when quantity/lot constraints allow.
- +2R: trail below latest confirmed higher low for long positions or above latest confirmed lower high for short positions.
- +3R: take further partial profit or continue structural trailing.
- Exit remainder on confirmed structure failure, relevant VWAP breakdown, hard stop or session square-off.

All trail updates occur only after completed 5-minute candles. Stops can only move in the risk-reducing direction. Option exits are simulated using option executable-price assumptions.

## 9. Risk policy defaults

| Control | Default |
|---|---:|
| Risk per trade | 0.25% of start-of-day/equity reference, configurable |
| Maximum daily loss | 1.00% of start-of-day equity |
| Maximum consecutive losses | 2 |
| Maximum open positions | 2 |
| Minimum planned reward/risk | 2.0 |
| Averaging down | Disabled |
| New entries after daily loss limit | Disabled |
| Live execution | Disabled |

Position sizing for cash:
quantity = floor(allowed monetary risk / (entry-stop distance + estimated per-share execution cost)).

For options:
lots = floor(allowed monetary risk / (premium stop loss per lot + estimated costs per lot)); quantity = lots × current contract lot size. If zero lots, reject.

Risk checks include realized and unrealized P&L, fees, slippage, correlated exposure, open risk, daily loss, consecutive losses, market-data health, instrument eligibility and position limits. Reject rather than guess when required inputs are missing.

## 10. Session policy

Use exchange calendars and segment-specific sessions. Initial conservative policy:
- 09:00–09:15: load instruments and validate feeds.
- 09:15–09:30: observe; no new entries.
- 09:30–11:30: primary entry window.
- 11:30–13:30: selective entries.
- 13:30–14:45: secondary entry window.
- 14:45 onward: no new entries.
- 15:15: begin simulated square-off of remaining intraday positions, subject to applicable segment calendar.

Do not hardcode session or expiry-day assumptions without calendar data.

## 11. Signal state machine

SCANNING -> CANDIDATE -> TREND_VOLUME_CONFIRMED -> IMPULSE_CONFIRMED -> WAIT_FIRST_PULLBACK -> PULLBACK_VALIDATED -> FIVE_MIN_CONFIRMATION -> RISK_APPROVED -> PAPER_ORDER -> POSITION_OPEN -> EXIT_PENDING -> CLOSED.

A setup may transition to REJECTED or EXPIRED from any pre-entry state. Signal IDs must be unique; a candle cannot create duplicate orders for the same instrument and strategy instance. Persist state across process restarts.

## 12. Auditability

Every signal/order/fill/position must record:
- Instrument and contract metadata snapshot.
- Candle timestamps and data-source identifiers.
- Indicator values and strategy version.
- Filter outcomes and rejection reasons.
- Entry, initial stop, targets and trail changes.
- Risk decision and configuration snapshot.
- Order lifecycle, fill model, simulated prices, costs and slippage.
- Exit reason and realized P&L.

No profitability claim is made by this specification. Parameters are hypotheses requiring backtesting and paper validation.
