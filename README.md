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

The current implementation branch is `feature/vms-foundation`. It contains strategy documentation, the FastAPI foundation, candle validation, indicators, NSE instrument-master parsing, signal evaluation, offline replay, risk sizing, OHLC backtesting, and replay-to-paper orchestration. The pipeline creates pending in-memory paper orders only after signal and risk checks. It does not fill orders, maintain a persistent journal, connect a live market-data feed, or run a scanner scheduler. This is an early research foundation, not production-ready.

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
- `GET /api/paper/orders`
- `POST /api/paper/pause`

The direct `POST /api/paper/orders` endpoint is intentionally blocked with HTTP 403 because it bypasses the risk evaluator. The `POST /api/paper/resume` endpoint is intentionally blocked with HTTP 409 until authenticated human approval is implemented. The service starts with paper entries paused when the global kill switch is enabled. These restrictions prevent an unauthenticated API caller from bypassing the default safety state. The internal replay-to-paper module still creates pending orders only when its risk context explicitly permits them and the broker is unpaused.

## Historical candle ingestion and replay

`backend/app/market_data/replay.py` loads a local CSV containing one symbol's OHLCV data. Required columns are `symbol,timestamp,open,high,low,close,volume`; optional columns are `timeframe,complete`. Timestamps must be timezone-aware and aligned to 5-minute boundaries. Rows must be chronological, unique, valid and complete.

`replay_completed_candles()` yields one `ReplayStep` per candle. Each step's history contains only candles up to and including that step, preventing the replay interface from exposing future candles to a strategy evaluator.

## Replay-to-paper pipeline

`backend/app/strategy/paper_pipeline.py` connects completed-candle replay, signal evaluation, position sizing/risk gates and the in-memory paper broker. The caller supplies time-of-day RVOL samples keyed by completed-candle timestamp and an explicit risk context. The default context keeps the kill switch active. Broker pause also blocks order creation.

For cash equities, provide the equity candle stream. For index options, provide actual option-premium candles and the current contract lot size from the instrument master. The pipeline never converts underlying index points into option-premium prices. A submitted order remains `PENDING`; this module does not simulate fills or update open-position counts.

## Risk management and backtest

`backend/app/strategy/risk.py` provides fail-closed position sizing for cash units and whole option lots, plus daily-loss, consecutive-loss, open-position, duplicate-symbol, kill-switch and minimum reward/risk gates. Option risk must use option-premium entry/stop/target values and the current contract lot size.

`backend/app/strategy/backtest.py` simulates entry at the next candle open, applies configured adverse slippage and two-sided fees, and conservatively assumes the stop is hit first if a candle touches both stop and target. It reports win rate, net P&L, profit factor and closed-equity drawdown. This is a basic OHLC simulator, not tick-level execution; results are not proof of future performance.

## NSE instrument master

`backend/app/market_data/instruments.py` parses a supplied CSV instrument-master export, validates required fields, builds an active NSE cash-equity universe, and resolves the nearest eligible NIFTY/BANKNIFTY index option expiry with one-strike-ITM preference (CE below spot; PE above spot). Expiry-day contracts are excluded by default. It does not fetch the master from an exchange or broker. Validate the actual broker's current instrument-master format and contract lot sizes before use.


## Kotak Neo dashboard connection

Open the local dashboard at `http://127.0.0.1:8000/`. Enter the Kotak Consumer Key, registered mobile number, UCC and current 6-digit authenticator TOTP. After TOTP login succeeds, enter the Kotak MPIN in the second step. The current official SDK flow is `totp_login(mobile_number, ucc, totp)` followed by `totp_validate(mpin)`; the older password / OTP flow and consumer-secret OAuth flow are not used.

The connection credentials and SDK session are held in process memory only; they are not written to .env, a database, browser storage or logs. Disconnect clears the in-memory session. The credential endpoints reject non-loopback clients. Do not expose this local dashboard to the internet. Remote access requires a separately implemented authenticated HTTPS deployment. Restarting the backend clears the session and requires a new login.

The Kotak adapter supports 5-minute historical OHLCV candles (maximum 30-day request window), quote snapshots batched at no more than 50 instruments per SDK request, and current scrip-master CSV URLs/downloads restricted to the official Kotak host. The SFeed WebSocket connection and tick-to-candle aggregation are the next integration step. This dashboard connection does not enable live order execution; VM-VMS remains PAPER-only.

## Signal engine

`backend/app/strategy/signal_engine.py` evaluates one symbol at a time and requires at least 201 completed 5-minute candles. It checks VWAP/EMA alignment, RVOL threshold, pullback-volume contraction and a completed-candle breakout/breakdown confirmation. RVOL is supplied by the caller and must be calculated from historical same-time-of-day volume samples.

## Documentation

- [Strategy specification](docs/strategy-spec.md)
- [System architecture](docs/architecture.md)
- [Implementation roadmap and QA](docs/implementation-roadmap.md)

## Safety

VM-VMS 1.0 is paper-only. It must not submit orders to a broker. Live execution flags remain disabled and startup validation rejects attempts to enable them. Manual API order creation and unauthenticated resume are disabled. A pending paper order is not an executed trade.
