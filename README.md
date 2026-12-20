# VM-VMS 1.0

**Volatility Momentum Scanner & First-Pullback Engine**

VM-VMS is an independent research, scanning, backtesting and paper-trading application for NSE cash equities and index options.

## Locked release settings

- Universe: NSE cash equities and NSE index options.
- Signal timeframe: completed 5-minute candles only.
- Strategy: volatility momentum, relative volume, first pullback and price-structure confirmation.
- Execution: paper trading only.
- Live execution: disabled at configuration and application boundaries.
- No live broker order adapter is included in VM-VMS 1.0.

## Core modules

1. Market-data adapters, candle validation and instrument master.
2. Cash-equity and index-options scanners.
3. VWAP, EMA 9/20/200, ATR(14) and time-of-day RVOL.
4. First-pullback strategy state machine.
5. Risk, position sizing and daily circuit breakers.
6. Paper order lifecycle and conservative fill simulator.
7. Historical backtesting, walk-forward validation and reports.
8. Dashboard, audit log and trade journal.

## Development status

The initial repository foundation is documented on `feature/vms-foundation`. No application runtime or live trading integration is implied by these documents.

See:
- [Strategy specification](docs/strategy-spec.md)
- [System architecture](docs/architecture.md)
- [Implementation roadmap and QA](docs/implementation-roadmap.md)

## Safety

VM-VMS 1.0 is a paper-only research system. It must not submit orders to a broker. A future live-trading project, if ever considered, requires a separate implementation, regulatory and broker review, explicit authorization, and independent safety validation.
