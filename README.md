# VM-VMS 1.0

**Volatility Momentum Scanner & First-Pullback Engine**

Independent research, scanning, backtesting and paper-trading application for NSE cash equities and index options.

## Locked settings

- NSE cash equities and index options.
- Completed 5-minute candles only; no intrabar signal confirmation.
- Volatility momentum + relative volume + first pullback.
- Paper trading only. Live execution flags are rejected at startup.
- No live broker order adapter or live order endpoint is included.

## Repository status

The current implementation branch is `feature/vms-foundation`. It contains the strategy specification, architecture, implementation roadmap, initial FastAPI service, candle validation, indicator primitives, in-memory paper broker, NSE instrument-master parser, deterministic signal evaluator, offline CSV candle loader and chronological replay. The application remains an early foundation. It is not connected to a live market-data feed, broker, scanner scheduler, or persistent storage. It now includes standalone risk-sizing gates and a conservative OHLC paper backtest simulator; these components are not yet wired into an automated scanner or order lifecycle. It is not production-ready.

## Run locally

From the repository root:

```bash
python -m venv .venv
# Windows PowerShell:
.venv\\Scripts\\Activate.ps1
# Git Bash:
source .venv/Scripts/activate
python -m pip install -r backend/requirements.txt
python -m pytest
uvicorn backend.app.main:app --reload
```

Health check: `http://127.0.0.1:8000/api/health`

Status: `http://127.0.0.1:8000/api/status`

## API foundation

- `GET /api/health`
- `GET /api/status`
- `POST /api/market-data/validate`
- `POST /api/paper/orders`
- `GET /api/paper/orders`
- `POST /api/paper/pause`
- `POST /api/paper/resume`

Paper orders are in-memory placeholders at this stage; they are not yet filled or persisted. The market-data endpoint validates payloads and does not connect to a market-data provider.

## Historical candle ingestion and replay

`backend/app/market_data/replay.py` loads a local CSV containing one symbol's OHLCV data. Required columns are `symbol,timestamp,open,high,low,close,volume`; optional columns are `timeframe,complete`. Timestamps must be timezone-aware and aligned to 5-minute boundaries. Rows must be chronological, unique, valid and complete.

`replay_completed_candles()` yields one `ReplayStep` per candle. Each step's history contains only candles up to and including that step, preventing the replay interface from exposing future candles to a strategy evaluator. Replay is offline and does not create paper orders.

## Risk management and backtest foundation\n\n`backend/app/strategy/risk.py` provides fail-closed position sizing for cash units and whole option lots, plus daily-loss, consecutive-loss, open-position, duplicate-symbol, kill-switch and minimum reward/risk gates. Option risk must be calculated from option-premium entry/stop/target values and the current contract lot size. The risk evaluator is a standalone component and is not yet connected to the paper order API.\n\n`backend/app/strategy/backtest.py` simulates entry at the next candle open, applies configured adverse slippage and two-sided fees, and conservatively assumes the stop is hit first if a candle touches both stop and target. It reports win rate, net P&L, profit factor and closed-equity drawdown. This is a basic OHLC simulator, not tick-level execution; results are not proof of future performance.\n\n## NSE instrument master status

`backend/app/market_data/instruments.py` parses a supplied CSV instrument-master export, validates required fields, builds an active NSE cash-equity universe, and resolves the nearest eligible NIFTY/BANKNIFTY index option expiry with one-strike-ITM preference (CE below spot; PE above spot). Expiry-day contracts are excluded by default. It does not fetch the master from an exchange or broker; the CSV format must map to the documented aliases in the parser. Validate the actual broker's current instrument-master format and contract lot sizes before using any resolved contract.

## Signal engine status

`backend/app/strategy/signal_engine.py` evaluates one symbol at a time and requires at least 201 completed 5-minute candles. It checks VWAP/EMA alignment, RVOL threshold, pullback-volume contraction and a completed-candle breakout/breakdown confirmation. It returns a signal candidate only; it does not size, route or fill an order. RVOL is supplied by the caller and must be calculated from historical same-time-of-day volume samples. No signal should be interpreted as a recommendation or a guarantee of performance.

## Documentation

- [Strategy specification](docs/strategy-spec.md)
- [System architecture](docs/architecture.md)
- [Implementation roadmap and QA](docs/implementation-roadmap.md)

## Safety

VM-VMS 1.0 is paper-only. It must not submit orders to a broker. A future live-trading project, if ever considered, requires a separate implementation, regulatory and broker review, explicit authorization, and independent safety validation.
