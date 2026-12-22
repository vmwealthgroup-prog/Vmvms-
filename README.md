# VM-VMS 1.0

**Volatility Momentum Scanner & First-Pullback Engine**

Independent research, scanning, backtesting and paper-trading application for NSE cash equities and index options.

## Locked settings

- NSE cash equities and index options.
- Completed 5-minute candles only; no intrabar signal confirmation.
- Volatility momentum + relative volume + first pullback.
- Paper trading only. Live execution flags are rejected at startup.
- Kotak Neo market-data adapter and read-only SFeed are available; broker order placement is not implemented.

## Repository status

The current implementation branch is `feature/vms-foundation`. It contains the FastAPI foundation, validated 5-minute candle processing, indicators, NSE/Kotak instrument-master parsing, signal evaluation, offline replay, risk sizing, OHLC backtesting, replay-to-paper orchestration, paper-order lifecycle and optional SQLite order/fill storage. The Kotak Neo adapter supports market-data login, instrument-master refresh, quotes/historical data and a read-only SFeed WebSocket with tick-to-completed-candle aggregation. The API currently starts the feed without wiring its candle callback into a continuous scanner or paper pipeline; there is no scanner scheduler or automatic signal-to-order loop. The app-level paper broker persists paper orders and simulated fills in a local SQLite database (`PAPER_DATABASE_PATH`, default `data/vmvms-paper.sqlite3`) and restores them on restart. Keep the database on persistent local storage and back it up. The Kotak session and market-data candle cache remain in process memory. This is a research/paper-trading foundation, not production-ready.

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

## Frontend dashboard

The Next.js dashboard lives in `frontend/` and runs separately from the FastAPI backend during local development. Start the backend on port 8000, then in a second terminal:

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:3000`. The Next.js development server proxies `/api/*` requests to `http://127.0.0.1:8000`; override this with `VM_VMS_API_ORIGIN` when the backend runs elsewhere. The first dashboard slice includes backend health, Kotak session/feed state, paper-storage status, safety flags and the read-only paper portfolio. Scanner and strategy screens will be added in subsequent stages only as their backend workflows become available.

## API foundation

- `GET /api/health`
- `GET /api/status`
- `POST /api/market-data/validate`
- `GET /api/paper/orders`
- `GET /api/paper/portfolio` (read-only positions and P&L rebuilt from durable simulated fills)
- `POST /api/paper/pause`

The direct `POST /api/paper/orders` endpoint is intentionally blocked with HTTP 403 because it bypasses the risk evaluator. The `POST /api/paper/resume` endpoint is intentionally blocked with HTTP 409 until authenticated human approval is implemented. The service starts with paper entries paused when the global kill switch is enabled. These restrictions prevent an unauthenticated API caller from bypassing the default safety state. The internal replay-to-paper module still creates pending orders only when its risk context explicitly permits them and the broker is unpaused.

## Historical candle ingestion and replay

`backend/app/market_data/replay.py` loads a local CSV containing one symbol's OHLCV data. Required columns are `symbol,timestamp,open,high,low,close,volume`; optional columns are `timeframe,complete`. Timestamps must be timezone-aware and aligned to 5-minute boundaries. Rows must be chronological, unique, valid and complete.

`replay_completed_candles()` yields one `ReplayStep` per candle. Each step's history contains only candles up to and including that step, preventing the replay interface from exposing future candles to a strategy evaluator.

## Replay-to-paper pipeline

`backend/app/strategy/paper_pipeline.py` connects completed-candle replay, signal evaluation, position sizing/risk gates and the paper broker. The application-level broker persists orders and simulated fills in SQLite. The caller supplies time-of-day RVOL samples keyed by completed-candle timestamp and an explicit risk context. The default context keeps the kill switch active. Broker pause also blocks order creation.

For cash equities, provide the equity candle stream. For index options, provide actual option-premium candles and the current contract lot size from the instrument master. The pipeline never converts underlying index points into option-premium prices. A submitted order remains `PENDING`; this module does not simulate fills. The pipeline reserves pending-order risk during a replay run, but the caller must supply accurate portfolio/risk context between runs.

## Risk management and backtest

`backend/app/strategy/risk.py` provides fail-closed position sizing for cash units and whole option lots, plus daily-loss, consecutive-loss, open-position, duplicate-symbol, kill-switch and minimum reward/risk gates. Option risk must use option-premium entry/stop/target values and the current contract lot size.

`backend/app/strategy/backtest.py` simulates entry at the next candle open, applies configured adverse slippage and two-sided fees, and conservatively assumes the stop is hit first if a candle touches both stop and target. It reports win rate, net P&L, profit factor and closed-equity drawdown. This is a basic OHLC simulator, not tick-level execution; results are not proof of future performance.

## NSE instrument master

`backend/app/market_data/instruments.py` parses a supplied CSV instrument-master export, validates required fields, builds an active NSE cash-equity universe, and resolves the nearest eligible NIFTY/BANKNIFTY index option expiry with one-strike-ITM preference (CE below spot; PE above spot). Expiry-day contracts are excluded by default. It does not fetch the master from an exchange or broker. Validate the actual broker's current instrument-master format and contract lot sizes before use.


## Kotak Neo dashboard connection

Open the local dashboard at `http://127.0.0.1:8000/`. Enter the Kotak Consumer Key, registered mobile number, UCC and current 6-digit authenticator TOTP. After TOTP login succeeds, enter the Kotak MPIN in the second step. The current official SDK flow is `totp_login(mobile_number, ucc, totp)` followed by `totp_validate(mpin)`; the older password / OTP flow and consumer-secret OAuth flow are not used.

The connection credentials and SDK session are held in process memory only; they are not written to .env, a database, browser storage or logs. Disconnect clears the in-memory session. The credential endpoints reject non-loopback clients. Do not expose this local dashboard to the internet. Remote access requires a separately implemented authenticated HTTPS deployment. Restarting the backend clears the session and requires a new login.

The Kotak adapter supports 5-minute historical OHLCV candles (maximum 30-day request window), quote snapshots batched at no more than 50 instruments per SDK request, and current scrip-master CSV URLs/downloads restricted to the official Kotak host. The SFeed WebSocket and tick-to-completed-5-minute-candle aggregation are implemented as read-only market-data components. The current API feed-start route does not connect emitted candles to a continuous scanner or paper pipeline. This dashboard connection does not enable live order execution; VM-VMS remains PAPER-only.

## Signal engine

`backend/app/strategy/signal_engine.py` evaluates one symbol at a time and requires at least 201 completed 5-minute candles. It checks VWAP/EMA alignment, RVOL threshold, pullback-volume contraction and a completed-candle breakout/breakdown confirmation. RVOL is supplied by the caller and must be calculated from historical same-time-of-day volume samples.

## Documentation

- [Strategy specification](docs/strategy-spec.md)
- [System architecture](docs/architecture.md)
- [Implementation roadmap and QA](docs/implementation-roadmap.md)

## Safety

VM-VMS 1.0 is paper-only. It must not submit orders to a broker. `KotakLiveBroker` is a fail-closed scaffold with no order-placement SDK calls; its execution capability always reports unavailable and submit/resume raise errors. Live execution flags remain disabled and startup validation rejects attempts to enable them. Manual API order creation and unauthenticated resume are disabled. Kotak credential entry, instrument refresh, feed start/stop and disconnect routes are restricted to loopback clients. Do not expose the local dashboard/API to the internet. A pending paper order is not an executed trade. The app-level paper broker persists orders and simulated fills in SQLite at `PAPER_DATABASE_PATH` (default `data/vmvms-paper.sqlite3`). Keep this database on persistent local storage and back it up; the Kotak session and market-data candle cache remain in process memory.
