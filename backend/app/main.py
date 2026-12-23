from datetime import date, datetime, timedelta, timezone
from math import isfinite
from typing import Literal
import ipaddress
import logging

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field, model_validator

from backend.app.config import get_settings
from backend.app.security.operator_auth import OperatorAuthenticator
from backend.app.security.operator_auth_api import router as operator_auth_router
from backend.app.security.operator_auth_dependency import require_operator_session
from backend.app.dashboard import DASHBOARD_HTML
from backend.app.execution.paper_broker import PaperBroker
from backend.app.execution.kotak_live_broker import KotakLiveBroker
from backend.app.execution.live_readiness import evaluate_live_readiness
from backend.app.execution.paper_execution_composition import build_paper_execution_components
from backend.app.strategy.risk import RiskConfig
from backend.app.execution.paper_portfolio import PaperPortfolio
from backend.app.execution.journal import SQLitePaperOrderStore
from backend.app.execution.intent_store import SQLiteOrderIntentStore
from backend.app.market_data.models import Candle, validate_candle_batch
from backend.app.market_data.history_store import CandleHistoryStore
from backend.app.market_data.kotak_auth import KotakSessionManager
from backend.app.market_data.kotak_provider import KotakNeoMarketData
from backend.app.market_data.kotak_sfeed_manager import KotakSFeedManager
from backend.app.market_data.tick_stream import TickStreamHub
from backend.app.market_data.kotak_catalog import KotakInstrumentCatalog
from backend.app.market_data.volume_baseline import calculate_relative_volume
from backend.app.market_data.quality import MarketQualitySnapshot, MarketQualityStore
from backend.app.market_data.quality_refresh_worker import MarketQualityRefreshWorker
from backend.app.market_data.nse_bhavcopy import average_actual_turnover
from backend.app.market_data.nse_bhavcopy_downloader import NSEBhavcopyDownloader
from backend.app.market_data.nse_turnover_cache import NSETurnoverCache
from backend.app.strategy.config_store import StrategyConfigStore
from backend.app.strategy.continuous_scanner import ContinuousPaperScanner, ScannerRuntimeConfig
from backend.app.strategy.scanner import scan_cash_universe
from backend.app.strategy.lifecycle_store import SQLiteSignalLifecycleStore
from backend.app.strategy.state_machine import SignalLifecycle
from backend.app.strategy.signal_engine import evaluate_momentum_pullback, SignalSide

settings = get_settings()
app = FastAPI(title=settings.app_name, version="1.0.0")
app.state.live_master_switch = False
operator_allowed_origins = {
    origin.strip().rstrip("/")
    for origin in settings.operator_allowed_origins.split(",")
    if origin.strip()
}
app.state.operator_allowed_origins = operator_allowed_origins
app.add_middleware(
    CORSMiddleware,
    allow_origins=sorted(operator_allowed_origins),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-CSRF-Token"],
)
app.include_router(operator_auth_router)
if settings.operator_password_hash and settings.operator_session_secret:
    try:
        app.state.operator_authenticator = OperatorAuthenticator(
            password_hash=settings.operator_password_hash,
            session_secret=settings.operator_session_secret,
            session_ttl_seconds=settings.operator_session_ttl_seconds,
        )
    except ValueError:
        # Invalid auth configuration stays locked; never fall back to unauthenticated access.
        app.state.operator_authenticator = None
else:
    app.state.operator_authenticator = None
paper_order_store = SQLitePaperOrderStore(settings.paper_database_path)
paper_intent_store = SQLiteOrderIntentStore(settings.paper_database_path)
paper_broker = PaperBroker(
    settings.trading_mode,
    order_store=paper_order_store,
    intent_store=paper_intent_store,
)
if settings.global_kill_switch:
    paper_broker.pause_entries()


def create_kotak_client(consumer_key: str):
    # The SDK can include request metadata in structured error logs.
    # Disable its loggers before passing user credentials into the SDK.
    logging.getLogger("neo_api_client").disabled = True
    logging.getLogger("neo_api_client.rest").disabled = True
    return KotakNeoMarketData.from_consumer_key(consumer_key)._client


kotak_sessions = KotakSessionManager(create_kotak_client)
tick_stream_hub = TickStreamHub()
market_candle_store = CandleHistoryStore()
scanner_candle_store = CandleHistoryStore()
continuous_scanner: ContinuousPaperScanner | None = None
scanner_start_note = "Scanner is stopped; start the complete F&O live feed to initialize it."
kotak_catalog = KotakInstrumentCatalog()
nse_turnover_cache = NSETurnoverCache(max_entries=512, ttl_seconds=21600)
market_quality_store = MarketQualityStore(max_age_seconds=30)
quality_refresh_worker: MarketQualityRefreshWorker | None = None

strategy_config_store = StrategyConfigStore(settings.paper_database_path)


@app.on_event("startup")
async def initialize_paper_execution_components():
    """Compose the protected paper lifecycle without exposing order submission."""
    # Enforce the configured kill switch before any early return or composition work.
    if settings.global_kill_switch:
        paper_broker.pause_entries()
    app.state.paper_execution_components = None
    app.state.paper_execution_gateway = None
    app.state.paper_execution_status = {
        "composed": False,
        "manual_orders_enabled": False,
        "strategy_orders_enabled": False,
        "live_execution_available": False,
        "reason": "Trusted server-side paper start-of-day equity is not configured.",
    }
    if settings.paper_start_of_day_equity_rupees <= 0:
        return

    try:
        risk_config = RiskConfig(
            risk_per_trade_pct=settings.risk_per_trade_pct,
            max_daily_loss_pct=settings.max_daily_loss_pct,
            max_consecutive_losses=settings.max_consecutive_losses,
            max_open_positions=settings.max_open_positions,
            minimum_reward_risk=settings.min_reward_risk,
        )
        components = build_paper_execution_components(
            broker=paper_broker,
            database_path=settings.paper_database_path,
            start_of_day_equity=settings.paper_start_of_day_equity_rupees,
            risk_config=risk_config,
        )
        app.state.paper_execution_components = components
        app.state.paper_execution_gateway = components.gateway
        app.state.paper_execution_status = {
            "composed": True,
            "manual_orders_enabled": False,
            "strategy_orders_enabled": False,
            "live_execution_available": False,
            "reason": "Paper components are composed; order entry remains locked.",
        }
    except Exception:
        paper_broker.pause_entries()
        logging.exception("Paper execution composition failed; order entry remains locked.")
        app.state.paper_execution_components = None
        app.state.paper_execution_gateway = None
        app.state.paper_execution_status = {
            "composed": False,
            "manual_orders_enabled": False,
            "strategy_orders_enabled": False,
            "live_execution_available": False,
            "reason": "Paper execution recovery or composition failed; entries are locked.",
        }


def scanner_runtime_config() -> ScannerRuntimeConfig:
    saved = strategy_config_store.get()
    if not saved:
        raise ValueError("Save strategy risk settings before starting the continuous scanner.")
    symbols = tuple(item.instrument.symbol for item in kotak_catalog.fno_cash_instruments())
    if not symbols:
        raise ValueError("The active F&O cash universe is unavailable.")
    equity = float(saved.get("start_of_day_equity_rupees", 0))
    daily_loss = float(saved.get("max_daily_loss_rupees", 0))
    if equity <= 0 or daily_loss <= 0 or daily_loss >= equity:
        raise ValueError("Set valid start-of-day paper equity and a lower daily-loss limit in strategy settings.")
    return ScannerRuntimeConfig(
        symbol=symbols[0], symbols=symbols,
        quantity_cap=int(saved.get("quantity", 1)),
        start_of_day_equity=equity, max_daily_loss_rupees=daily_loss,
        max_open_positions=int(saved.get("max_open_positions", 2)),
        target_r_multiple=float(saved.get("target_r_multiple", 2.0)),
        risk_per_trade_pct=float(saved.get("risk_per_trade_pct", 0.25)),
    )


def signal_only_risk_context():
    raise RuntimeError("Risk context is intentionally not requested in signal-only mode.")


def on_kotak_completed_candle(candle: Candle):
    try:
        market_candle_store.append(candle)
    except (TypeError, ValueError):
        return {"event": "MARKET_HISTORY_REJECTED", "execution_enabled": False}
    if continuous_scanner is not None:
        try:
            return continuous_scanner.on_completed_candle(candle)
        except Exception:
            # Scanner faults are isolated from the upstream Kotak SFeed task.
            return {"event": "SCANNER_CALLBACK_ERROR", "execution_enabled": False}
    return None


kotak_sfeed = KotakSFeedManager(
    lambda: kotak_sessions.client, on_candle=on_kotak_completed_candle,
    on_tick=tick_stream_hub.publish,
)
signal_lifecycle_store = SQLiteSignalLifecycleStore(settings.paper_database_path)
# A corrupt or tampered snapshot intentionally prevents startup rather than
# silently resetting signal deduplication state.
signal_lifecycle = signal_lifecycle_store.load()


@app.on_event("shutdown")
async def stop_kotak_sfeed_on_shutdown():
    if quality_refresh_worker is not None:
        await quality_refresh_worker.stop()
    await kotak_sfeed.stop()
    if continuous_scanner is not None:
        continuous_scanner.stop()


def require_local_request(request: Request):
    host = request.client.host if request.client else ""
    try:
        is_local = ipaddress.ip_address(host).is_loopback
    except ValueError:
        is_local = host == "testclient"
    if not is_local:
        raise HTTPException(status_code=403, detail="Kotak credential entry is local-only until authenticated HTTPS dashboard access is implemented.")


class LiveMasterSwitchInput(BaseModel):
    enabled: bool


class KotakLoginInput(BaseModel):
    consumer_key: str = Field(min_length=1, max_length=512)
    mobile_number: str = Field(min_length=8, max_length=20)
    ucc: str = Field(min_length=1, max_length=64)
    totp: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")


class KotakMpinInput(BaseModel):
    mpin: str = Field(min_length=1, max_length=32)


class KotakFeedStartInput(BaseModel):
    keys: list[str] = Field(min_length=1, max_length=3000)


class KotakQuoteInput(BaseModel):
    keys: list[str] = Field(min_length=1, max_length=50)


class KotakDailyHistoryInput(BaseModel):
    key: str = Field(min_length=1, max_length=256)
    from_date: date
    to_date: date


class NSETurnoverInput(BaseModel):
    symbol: str = Field(min_length=1, max_length=32)
    from_date: date
    to_date: date
    series: str = Field(default="EQ", min_length=1, max_length=8)
    minimum_sessions: int = Field(default=10, ge=1, le=31)

class MarketQualityRefreshInput(BaseModel):
    key: str = Field(min_length=1, max_length=256)
    turnover_from_date: date
    turnover_to_date: date
    minimum_turnover_sessions: int = Field(default=10, ge=10, le=31)

class MarketQualityRefreshBatchInput(BaseModel):
    keys: list[str] = Field(min_length=1, max_length=50)
    turnover_from_date: date
    turnover_to_date: date
    minimum_turnover_sessions: int = Field(default=10, ge=10, le=31)

    @model_validator(mode="after")
    def unique_keys(self):
        if len(set(self.keys)) != len(self.keys):
            raise ValueError("Duplicate instrument keys are not allowed.")
        return self


class KotakFiveMinuteHistoryInput(BaseModel):
    key: str = Field(min_length=1, max_length=256)
    from_date: date
    to_date: date


class KotakFiveMinuteHistoryBatchInput(BaseModel):
    keys: list[str] = Field(min_length=1, max_length=50)
    from_date: date
    to_date: date

    @model_validator(mode="after")
    def unique_keys(self):
        if len(set(self.keys)) != len(self.keys):
            raise ValueError("Duplicate instrument keys are not allowed.")
        return self


class PaperSignalPreviewInput(BaseModel):
    signal_id: str = Field(min_length=1, max_length=256)
    side: Literal["BUY", "SELL"]


class StrategyConfigInput(BaseModel):
    instrument_type: Literal["STOCK", "INDEX", "INDEX_OPTIONS"]
    instrument_key: str = Field(min_length=1, max_length=256)
    strategy: Literal["momentum_pullback"] = "momentum_pullback"
    timeframe: Literal["5m"] = "5m"
    quantity: int = Field(default=1, ge=1, le=100000)
    stop_loss_pct: float = Field(default=1.0, gt=0, le=20)
    target_r_multiple: float = Field(default=2.0, ge=1, le=20)
    trailing_stop_enabled: bool = True
    trading_start: str = Field(default="09:30", pattern=r"^([01]\\d|2[0-3]):[0-5]\\d$")
    trading_end: str = Field(default="15:00", pattern=r"^([01]\\d|2[0-3]):[0-5]\\d$")
    start_of_day_equity_rupees: float = Field(default=0, ge=0, le=1000000000)
    risk_per_trade_pct: float = Field(default=0.25, gt=0, le=1)
    max_daily_loss_rupees: float = Field(default=1000, gt=0, le=100000000)
    max_open_positions: int = Field(default=2, ge=1, le=20)
    execution_destination: Literal["PAPER", "BROKER"] = "PAPER"
    auto_trade_enabled: bool = False

    @model_validator(mode="after")
    def paper_only_until_scanner_release(self):
        if self.trading_start >= self.trading_end:
            raise ValueError("trading_start must be earlier than trading_end")
        if self.start_of_day_equity_rupees > 0 and self.max_daily_loss_rupees > self.start_of_day_equity_rupees * 0.05:
            raise ValueError("max_daily_loss_rupees cannot exceed 5% of start-of-day paper equity")
        if self.auto_trade_enabled:
            raise ValueError("Auto Trade activation is unavailable until continuous scanner and paper orchestration are released")
        return self


class CandleInput(BaseModel):
    symbol: str
    timestamp: str
    open: float
    high: float
    low: float
    close: float
    volume: float
    timeframe: str = "5m"
    complete: bool = True


@app.get("/", response_class=HTMLResponse)
def dashboard():
    return DASHBOARD_HTML


@app.get("/api/health")
def health():
    return {"status": "ok", "service": "vm-vms"}


@app.get("/api/status")
def status():
    return {
        "mode": "PAPER", "paper_trading_enabled": True,
        "live_trading_enabled": False, "live_order_adapter_enabled": False,
        "confirmation_timeframe": "5m", "intrabar_signals": False,
        "kill_switch_enabled": settings.global_kill_switch or paper_broker.entries_paused,
        "paper_entries_paused": paper_broker.entries_paused,
        "paper_storage": {
            "durable": True,
            "orders": len(paper_broker.list_orders()),
            "fills": paper_order_store.count(),
        },
        "manual_order_api_enabled": False, "resume_api_enabled": False,
        "paper_execution": getattr(app.state, "paper_execution_status", {"composed": False, "manual_orders_enabled": False, "strategy_orders_enabled": False, "live_execution_available": False, "reason": "Application startup has not completed."}),
        "kotak_connected": kotak_sessions.connected,
        "market_feed": kotak_sfeed.status(),
        "market_history": {
            "symbols": len(market_candle_store.symbols()),
            "warm_symbols": sum(
                1 for symbol in market_candle_store.symbols()
                if market_candle_store.is_warm(symbol)
            ),
            "minimum_warmup_candles": 201,
            "scanner_connected": False,
        },
    }


@app.get("/api/scanner/readiness")
def scanner_readiness(request: Request):
    """Report per-stock live feed, completed-candle and quote readiness; never starts trading."""
    require_local_request(request)
    if kotak_catalog.count == 0:
        raise HTTPException(status_code=409, detail="Refresh the Kotak instrument master first.")
    now = datetime.now(timezone.utc)
    feed = kotak_sfeed.status()
    feed_symbols = {
        str(symbol).strip().upper()
        for symbol in feed.get("subscribed_symbols", [])
        if isinstance(symbol, str) and symbol.strip()
    }
    rows = []
    cash_by_key = {candidate.key: candidate for candidate in kotak_catalog.fno_cash_instruments()}
    for item in kotak_catalog.fno_stock_universe():
        # fno_stock_universe intentionally returns plain dictionaries so API
        # consumers cannot depend on an internal catalogue dataclass.
        underlying_symbol = str(item.get("symbol") or "").strip().upper()
        cash_instrument_key = item.get("cash_instrument_key")
        if not cash_instrument_key:
            rows.append({
                "symbol": underlying_symbol, "ready": False,
                "status": "UNMAPPED_CASH_INSTRUMENT",
                "reason": "No uniquely mapped active NSE cash instrument",
            })
            continue
        cash_item = cash_by_key.get(cash_instrument_key)
        if cash_item is None:
            rows.append({
                "symbol": underlying_symbol, "ready": False,
                "status": "CASH_INSTRUMENT_UNAVAILABLE",
                "reason": "Mapped NSE cash instrument is unavailable in the current catalogue",
            })
            continue
        symbol = cash_item.instrument.symbol
        reasons = []
        subscribed = symbol.strip().upper() in feed_symbols
        if not feed.get("connected") or feed.get("stale") or not subscribed:
            reasons.append("LIVE_FEED_NOT_FRESHLY_CONFIRMED")
        candles = market_candle_store.get(symbol)
        latest = candles[-1] if candles else None
        candle_age_seconds = None
        if len(candles) < 201:
            reasons.append("HISTORY_WARMUP_INCOMPLETE")
        if latest is not None:
            candle_end = latest.timestamp.astimezone(timezone.utc) + timedelta(minutes=5)
            candle_age_seconds = (now - candle_end).total_seconds()
            if candle_age_seconds < 0 or candle_age_seconds > 600:
                reasons.append("COMPLETED_CANDLE_STALE")
        snapshot = market_quality_store.get(symbol, now=now)
        if snapshot is None:
            reasons.append("QUOTE_OR_QUALITY_STALE")
        rows.append({
            "symbol": symbol,
            "ready": not reasons,
            "status": "READY" if not reasons else "NOT_READY",
            "feed_subscribed": subscribed,
            "completed_candles": len(candles),
            "latest_candle_at": latest.timestamp.isoformat() if latest else None,
            "candle_age_seconds": candle_age_seconds,
            "quality_fresh": snapshot is not None,
            "reasons": reasons,
        })
    ready = sum(1 for row in rows if row["ready"])
    worker_status = quality_refresh_worker.status() if quality_refresh_worker else {"running": False}
    full_cycle_at = worker_status.get("last_full_cycle_at")
    full_cycle_age_seconds = None
    if full_cycle_at:
        try:
            full_cycle_age_seconds = (now - datetime.fromisoformat(full_cycle_at).astimezone(timezone.utc)).total_seconds()
        except (TypeError, ValueError):
            full_cycle_age_seconds = None
    full_universe_data_ready = bool(rows) and ready == len(rows)
    worker_cycle_fresh = (
        bool(worker_status.get("running"))
        and bool(worker_status.get("last_cycle_complete"))
        and isinstance(full_cycle_age_seconds, (int, float))
        and 0 <= full_cycle_age_seconds <= 30
        and isinstance(worker_status.get("last_cycle_duration_seconds"), (int, float))
        and worker_status["last_cycle_duration_seconds"] <= 30
    )
    scanner_running = bool(continuous_scanner and continuous_scanner.status().get("running"))
    scanner_can_run_continuously = (
        full_universe_data_ready and worker_cycle_fresh and scanner_running
        and bool(feed.get("connected")) and not bool(feed.get("stale"))
    )
    return {
        "checked_at": now.isoformat(),
        "universe_count": len(rows),
        "ready_count": ready,
        "not_ready_count": len(rows) - ready,
        "feed_state": feed.get("state"),
        "feed_connected": bool(feed.get("connected")),
        "feed_stale": bool(feed.get("stale")),
        "feed_subscribed_count": feed.get("subscribed_instruments", 0),
        "quality_refresh_worker": worker_status,
        "full_cycle_age_seconds": full_cycle_age_seconds,
        "full_universe_data_ready": full_universe_data_ready,
        "scanner_can_run_continuously": scanner_can_run_continuously,
        "scanner_running": scanner_running,
        "scanner_execution_enabled": False,
        "orders_placed": 0,
        "live_execution_enabled": False,
        "stocks": rows,
    }


@app.get("/api/market-data/history/status")
def market_history_status():
    symbols = market_candle_store.symbols()
    return {
        "minimum_warmup_candles": 201,
        "scanner_connected": False,
        "symbols": [
            {
                "symbol": symbol,
                "candles": len(market_candle_store.get(symbol)),
                "warm": market_candle_store.is_warm(symbol),
                "latest_candle_at": (
                    market_candle_store.get(symbol)[-1].timestamp.isoformat()
                    if market_candle_store.get(symbol) else None
                ),
            }
            for symbol in symbols
        ],
    }


@app.get("/api/market-data/candles")
def market_history_candles(symbol: str, limit: int = 300):
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 2000:
        raise HTTPException(status_code=422, detail="limit must be between 1 and 2000")
    try:
        candles = market_candle_store.get(symbol, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "symbol": symbol,
        "count": len(candles),
        "warm": market_candle_store.is_warm(symbol),
        "candles": [
            {
                "timestamp": item.timestamp.isoformat(),
                "open": item.open, "high": item.high, "low": item.low,
                "close": item.close, "volume": item.volume,
                "timeframe": item.timeframe, "complete": item.complete,
            }
            for item in candles
        ],
    }


@app.get("/api/market-data/quality/rvol")
def market_relative_volume(symbol: str, lookback_sessions: int = 20, minimum_sessions: int = 10):
    """Return session-matched RVOL for the latest completed 5m candle, if warmed."""
    try:
        candles = market_candle_store.get(symbol)
        result = calculate_relative_volume(
            candles,
            lookback_sessions=lookback_sessions,
            minimum_sessions=minimum_sessions,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "symbol": symbol,
        "available": result is not None,
        "rvol": result.rvol if result else None,
        "observed_at": result.observed_at.isoformat() if result else None,
        "current_volume": result.current_volume if result else None,
        "baseline_average_volume": result.baseline_average_volume if result else None,
        "sessions_used": result.sessions_used if result else 0,
        "lookback_sessions": lookback_sessions,
        "minimum_sessions": minimum_sessions,
        "average_turnover": None,
        "quality_ready": False,
        "scanner_connected": False,
        "message": (
            "RVOL is based on matching 5-minute slots from prior sessions. "
            "Average turnover remains unavailable, so scanner eligibility stays disabled."
        ),
        "live_execution_enabled": False,
    }


@app.get("/api/kotak/status")
def kotak_status():
    return {"connected": kotak_sessions.connected, "login_pending": kotak_sessions.login_pending,
            "mode": "PAPER", "live_execution_enabled": False,
            "market_feed": kotak_sfeed.status()}


@app.get("/api/kotak/feed/status")
def kotak_feed_status():
    return kotak_sfeed.status()


@app.websocket("/ws/market-ticks")
async def stream_market_ticks(websocket: WebSocket):
    """Push each validated Kotak tick to local dashboard clients without polling."""
    host = websocket.client.host if websocket.client else ""
    try:
        is_local = ipaddress.ip_address(host).is_loopback
    except ValueError:
        is_local = host in {"testclient", "localhost"}
    if not is_local:
        await websocket.close(code=1008, reason="Local dashboard access only")
        return

    # Browser WebSocket handshakes carry an Origin header. Enforce the same
    # dashboard allowlist used by the operator session and CORS protections.
    origin = websocket.headers.get("origin", "").strip().rstrip("/")
    host_header = websocket.headers.get("host", "").strip()
    scheme = "https" if websocket.url.scheme == "wss" else "http"
    expected_origin = f"{scheme}://{host_header}".rstrip("/")
    if not origin or (
        origin != expected_origin
        and origin not in operator_allowed_origins
    ):
        await websocket.close(code=1008, reason="WebSocket origin is not allowed")
        return

    await websocket.accept()
    queue = tick_stream_hub.subscribe()
    try:
        while True:
            tick = await queue.get()
            await websocket.send_json(tick)
    except WebSocketDisconnect:
        pass
    finally:
        tick_stream_hub.unsubscribe(queue)


@app.post("/api/kotak/login")
async def kotak_login(payload: KotakLoginInput, request: Request, _operator_session: None = Depends(require_operator_session)): 
    require_local_request(request)
    if quality_refresh_worker is not None:
        await quality_refresh_worker.stop()
    await kotak_sfeed.stop()
    try:
        kotak_sessions.start_login(consumer_key=payload.consumer_key,
            mobile_number=payload.mobile_number, ucc=payload.ucc, totp=payload.totp)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        # Do not return SDK exception text: it may contain request metadata.
        raise HTTPException(status_code=502, detail="Kotak TOTP login failed. Verify details and try again.") from exc
    return {"login_pending": True, "message": "TOTP accepted. Enter MPIN to complete connection."}


@app.post("/api/kotak/validate")
def kotak_validate(payload: KotakMpinInput, request: Request, _operator_session: None = Depends(require_operator_session)): 
    require_local_request(request)
    try:
        kotak_sessions.validate_mpin(payload.mpin)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Kotak MPIN validation failed. Start login again.") from exc
    return {"connected": True, "message": "Kotak market-data session connected."}


@app.post("/api/kotak/instruments/refresh")
def refresh_kotak_instruments(request: Request, _operator_session: None = Depends(require_operator_session)): 
    require_local_request(request)
    if not kotak_sessions.connected or kotak_sessions.client is None:
        raise HTTPException(status_code=409, detail="Connect Kotak Neo before refreshing the instrument master.")
    try:
        provider = KotakNeoMarketData(kotak_sessions.client)
        count = kotak_catalog.refresh(provider.scrip_master_urls())
    except Exception as exc:
        # Do not return provider exception text or any signed URL metadata.
        raise HTTPException(status_code=502, detail="Kotak instrument-master refresh failed. Check connection and retry.") from exc
    return {"loaded": count, "loaded_at": kotak_catalog.loaded_at, "storage": "memory_only"}


@app.get("/api/scanner/universe")
def scanner_universe():
    """Describe validated F&O stock coverage and index spot-data readiness."""
    fno_stocks = kotak_catalog.fno_stock_universe()
    # Do not infer spot-index support from the presence of option contracts.
    # A validated spot/index token and its 5-minute data path are required.
    indices = [
        {
            "symbol": "NIFTY",
            "name": "NIFTY 50",
            "exchange": "NSE",
            "spot_data_supported": False,
            "reason": "A validated NSE spot-index instrument token is not yet available in the loaded catalogue.",
        },
        {
            "symbol": "BANKNIFTY",
            "name": "NIFTY BANK",
            "exchange": "NSE",
            "spot_data_supported": False,
            "reason": "A validated NSE spot-index instrument token is not yet available in the loaded catalogue.",
        },
        {
            "symbol": "SENSEX",
            "name": "SENSEX",
            "exchange": "BSE",
            "spot_data_supported": False,
            "reason": "BSE spot-index token and completed 5-minute history/feed support have not been validated.",
        },
    ]
    return {
        "source": "KOTAK_INSTRUMENT_MASTER",
        "catalogue_loaded": kotak_catalog.count > 0,
        "catalogue_loaded_at": kotak_catalog.loaded_at,
        "fno_stock_count": len(fno_stocks),
        "fno_stocks": fno_stocks,
        "indices": indices,
        "feed_subscription_limit": 3000,
        "feed_subscription_note": "One Kotak SFeed connection supports up to 3000 input tokens; subscribe the full validated F&O cash universe together within that budget.",
        "scanner_enabled": False,
        "live_execution_enabled": False,
    }


@app.get("/api/kotak/instruments")
def search_kotak_instruments(q: str = "", kind: str = "ALL", limit: int = 100):
    try:
        items = kotak_catalog.search(query=q, kind=kind, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"loaded": kotak_catalog.count, "loaded_at": kotak_catalog.loaded_at,
            "items": [{"key": x.key, "symbol": x.instrument.symbol,
                       "exchange": x.instrument.exchange, "kind": x.instrument.kind.value,
                       "underlying": x.instrument.underlying,
                       "expiry": x.instrument.expiry.isoformat() if x.instrument.expiry else None,
                       "strike": x.instrument.strike,
                       "right": x.instrument.option_right.value if x.instrument.option_right else None,
                       "lot_size": x.instrument.lot_size, "tick_size": x.instrument.tick_size}
                      for x in items]}


@app.post("/api/kotak/quotes")
def fetch_kotak_quotes(payload: KotakQuoteInput, request: Request):
    """Fetch read-only live quotes for explicitly selected catalogue instruments."""
    require_local_request(request)
    if not kotak_sessions.connected or kotak_sessions.client is None:
        raise HTTPException(status_code=409, detail="Connect Kotak Neo before fetching quotes.")
    try:
        instruments = kotak_catalog.resolve_keys(payload.keys)
        requests = [
            {
                "instrument_token": item.token,
                "exchange_segment": "nse_cm" if item.exchange == "NSE" else "nse_fo",
            }
            for item in instruments
        ]
        provider = KotakNeoMarketData(kotak_sessions.client)
        quotes = provider.fetch_normalized_quotes(requests)
        # Attach trusted catalogue identity by token+segment; never trust a
        # broker response's display symbol for the instrument name.
        by_key = {
            (request_item["exchange_segment"], request_item["instrument_token"]): instrument
            for request_item, instrument in zip(requests, instruments)
        }
        results = []
        for quote in quotes:
            instrument = by_key.get((quote["exchange_segment"], quote["instrument_token"]))
            if instrument is None:
                continue
            results.append({**quote, "symbol": instrument.symbol,
                            "catalogue_key": f"{instrument.exchange}:{instrument.token}"})
        return {
            "source": "kotak_quote",
            "count": len(results),
            "quotes": results,
            "quality_ready": False,
            "scanner_connected": False,
            "message": "Quotes are read-only. RVOL and average turnover baselines are not yet available; scanner remains disabled.",
            "live_execution_enabled": False,
        }
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        # Do not leak broker SDK responses, credentials or session metadata.
        raise HTTPException(status_code=502, detail="Kotak quote request failed. Check the session and retry.") from exc


@app.post("/api/kotak/history/5m")
def fetch_kotak_five_minute_history(payload: KotakFiveMinuteHistoryInput, request: Request):
    """Warm the scanner's candle store from real, completed Kotak 5-minute history."""
    require_local_request(request)
    if not kotak_sessions.connected or kotak_sessions.client is None:
        raise HTTPException(status_code=409, detail="Connect Kotak Neo before fetching 5-minute history.")
    if payload.to_date < payload.from_date or (payload.to_date - payload.from_date).days > 30:
        raise HTTPException(status_code=422, detail="5-minute history range must be within 30 calendar days.")
    try:
        instruments = kotak_catalog.resolve_keys([payload.key])
        if len(instruments) != 1:
            raise ValueError("Exactly one catalogue instrument is required")
        instrument = instruments[0]
        if instrument.kind.value != "EQUITY" or instrument.exchange != "NSE":
            raise ValueError("5-minute scanner warm-up currently supports NSE cash equities only.")
        if market_candle_store.get(instrument.symbol):
            raise HTTPException(status_code=409, detail="History already exists for this symbol. Stop the feed and use a fresh local data session before warming it again.")
        provider = KotakNeoMarketData(kotak_sessions.client)
        candles = provider.fetch_historical_5m(
            exchange_segment="nse_cm", instrument_token=instrument.token,
            from_date=payload.from_date, to_date=payload.to_date,
            symbol=instrument.symbol,
        )
        if not candles:
            return {"symbol": instrument.symbol, "loaded": 0, "warm": False,
                    "required_candles": 201, "message": "Kotak returned no completed 5-minute candles."}
        loaded = market_candle_store.extend(candles)
        return {
            "symbol": instrument.symbol, "loaded": loaded,
            "total_candles": len(market_candle_store.get(instrument.symbol)),
            "warm": market_candle_store.is_warm(instrument.symbol),
            "required_candles": 201,
            "latest_candle_at": market_candle_store.get(instrument.symbol)[-1].timestamp.isoformat(),
            "source": "kotak_historical_5m", "synthetic_candles": False,
            "live_execution_enabled": False,
        }
    except HTTPException:
        raise
    except (ValueError, LookupError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Kotak 5-minute history request failed. Check the session and retry.") from exc


@app.post("/api/kotak/history/5m/batch")
def fetch_kotak_five_minute_history_batch(payload: KotakFiveMinuteHistoryBatchInput, request: Request):
    """Warm up to 50 selected NSE cash histories sequentially; report partial outcomes."""
    require_local_request(request)
    if not kotak_sessions.connected or kotak_sessions.client is None:
        raise HTTPException(status_code=409, detail="Connect Kotak Neo before fetching 5-minute history.")
    if payload.to_date < payload.from_date or (payload.to_date - payload.from_date).days > 30:
        raise HTTPException(status_code=422, detail="5-minute history range must be within 30 calendar days.")
    try:
        instruments = kotak_catalog.resolve_keys(payload.keys)
        if len(instruments) != len(payload.keys):
            raise ValueError("Every selected instrument key must resolve uniquely.")
        if any(item.kind.value != "EQUITY" or item.exchange != "NSE" for item in instruments):
            raise ValueError("Batch history warm-up supports NSE cash equities only.")
    except (ValueError, LookupError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    provider = KotakNeoMarketData(kotak_sessions.client)
    results = []
    for instrument in instruments:
        existing = market_candle_store.get(instrument.symbol)
        if existing:
            results.append({"symbol": instrument.symbol, "status": "skipped_existing_history",
                            "loaded": 0, "total_candles": len(existing),
                            "warm": market_candle_store.is_warm(instrument.symbol)})
            continue
        try:
            candles = provider.fetch_historical_5m(exchange_segment="nse_cm", instrument_token=instrument.token,
                from_date=payload.from_date, to_date=payload.to_date, symbol=instrument.symbol)
            loaded = market_candle_store.extend(candles) if candles else 0
            total = len(market_candle_store.get(instrument.symbol))
            results.append({"symbol": instrument.symbol,
                "status": "ready" if total >= 201 else ("no_data" if total == 0 else "insufficient_history"),
                "loaded": loaded, "total_candles": total, "warm": market_candle_store.is_warm(instrument.symbol),
                "latest_candle_at": market_candle_store.get(instrument.symbol)[-1].timestamp.isoformat() if total else None})
        except Exception:
            results.append({"symbol": instrument.symbol, "status": "failed", "loaded": 0,
                "total_candles": 0, "warm": False,
                "message": "History request failed; verify Kotak data access and retry this stock."})
    return {"source": "kotak_historical_5m", "requested": len(instruments),
        "ready": sum(1 for item in results if item.get("warm")),
        "failed": sum(1 for item in results if item["status"] == "failed"),
        "results": results, "sequential": True, "synthetic_candles": False,
        "scanner_enabled": False, "live_execution_enabled": False}


@app.post("/api/kotak/history/daily")
def fetch_kotak_daily_history(payload: KotakDailyHistoryInput, request: Request):
    """Fetch read-only daily OHLCV for one selected catalogue instrument."""
    require_local_request(request)
    if not kotak_sessions.connected or kotak_sessions.client is None:
        raise HTTPException(status_code=409, detail="Connect Kotak Neo before fetching daily history.")
    if payload.to_date < payload.from_date:
        raise HTTPException(status_code=422, detail="to_date must be on or after from_date.")
    try:
        instruments = kotak_catalog.resolve_keys([payload.key])
        if len(instruments) != 1:
            raise ValueError("Exactly one catalogue instrument is required")
        instrument = instruments[0]
        if instrument.exchange not in {"NSE", "NFO"}:
            raise ValueError("Daily history currently supports NSE catalogue instruments only")
        segment = "nse_cm" if instrument.exchange == "NSE" else "nse_fo"
        provider = KotakNeoMarketData(kotak_sessions.client)
        candles = provider.fetch_historical_daily(
            exchange_segment=segment,
            instrument_token=instrument.token or "",
            from_date=payload.from_date,
            to_date=payload.to_date,
            symbol=instrument.symbol,
        )
        return {
            "source": "kotak_daily_ohlcv",
            "symbol": instrument.symbol,
            "catalogue_key": payload.key,
            "count": len(candles),
            "bars": [
                {
                    "timestamp": item.timestamp.isoformat(),
                    "open": item.open, "high": item.high, "low": item.low,
                    "close": item.close, "volume": item.volume,
                }
                for item in candles
            ],
            "traded_value": None,
            "average_turnover": None,
            "scanner_connected": False,
            "message": "Kotak daily history supplies OHLCV only; traded value and average turnover are not provided or inferred.",
            "live_execution_enabled": False,
        }
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Kotak daily-history request failed. Check the session, date range and instrument.") from exc


@app.post("/api/market-data/quality/refresh")
def refresh_market_quality(payload: MarketQualityRefreshInput, request: Request):
    """Build one real NSE-equity quality snapshot; missing inputs fail closed."""
    require_local_request(request)
    if not kotak_sessions.connected or kotak_sessions.client is None:
        raise HTTPException(status_code=409, detail="Connect Kotak Neo before refreshing market quality.")
    if payload.turnover_to_date < payload.turnover_from_date:
        raise HTTPException(status_code=422, detail="Turnover date range is invalid.")
    if (payload.turnover_to_date - payload.turnover_from_date).days + 1 > 31:
        raise HTTPException(status_code=422, detail="Turnover baseline range cannot exceed 31 calendar days.")
    try:
        instruments = kotak_catalog.resolve_keys([payload.key])
        if len(instruments) != 1:
            raise ValueError("Exactly one catalogue instrument is required.")
        instrument = instruments[0]
        if instrument.kind.value != "EQUITY" or instrument.exchange != "NSE":
            raise HTTPException(status_code=422, detail="Quality refresh currently supports NSE cash equities only.")
        history = market_candle_store.get(instrument.symbol)
        if len(history) < 201:
            raise HTTPException(status_code=409, detail="At least 201 completed 5-minute candles are required before quality refresh.")
        rvol_result = calculate_relative_volume(history, lookback_sessions=20, minimum_sessions=10)
        if rvol_result is None:
            raise HTTPException(status_code=409, detail="RVOL unavailable: need at least 10 prior sessions with the matching 5-minute time slot.")
        provider = KotakNeoMarketData(kotak_sessions.client)
        quote_rows = provider.fetch_normalized_quotes([{
            "instrument_token": instrument.token, "exchange_segment": "nse_cm"
        }])
        if len(quote_rows) != 1:
            raise HTTPException(status_code=502, detail="Kotak did not return exactly one quote for the selected instrument.")
        quote = quote_rows[0]
        if quote.get("observed_at") is None or quote.get("daily_move_pct") is None or quote.get("bid") is None or quote.get("ask") is None:
            raise HTTPException(status_code=409, detail="Kotak quote is missing timestamp, daily move or best bid/ask.")
        turnover_rows = nse_turnover_cache.get(
            instrument.symbol, "EQ", payload.turnover_from_date, payload.turnover_to_date
        )
        downloader = None
        try:
            if turnover_rows is None:
                downloader = NSEBhavcopyDownloader()
                turnover_rows = tuple(downloader.fetch_range(
                    payload.turnover_from_date, payload.turnover_to_date,
                    symbol=instrument.symbol, series="EQ",
                ))
                nse_turnover_cache.put(
                    instrument.symbol, "EQ", payload.turnover_from_date,
                    payload.turnover_to_date, turnover_rows,
                )
        finally:
            if downloader is not None:
                downloader.close()
        average_turnover = average_actual_turnover(
            turnover_rows, minimum_sessions=payload.minimum_turnover_sessions
        )
        if average_turnover is None:
            raise HTTPException(status_code=409, detail="NSE-reported average turnover unavailable: insufficient actual trading sessions.")
        observed_at = datetime.fromisoformat(quote["observed_at"])
        snapshot = MarketQualitySnapshot(
            symbol=instrument.symbol, observed_at=observed_at,
            source="kotak_quote+nse_bhavcopy+completed_5m_rvol",
            daily_move_pct=float(quote["daily_move_pct"]),
            rvol=float(rvol_result.rvol), bid=float(quote["bid"]),
            ask=float(quote["ask"]), average_turnover=float(average_turnover),
        )
        market_quality_store.update(snapshot)
        return {
            "available": True, "quality_ready": True, "symbol": instrument.symbol,
            "observed_at": snapshot.observed_at.isoformat(),
            "daily_move_pct": snapshot.daily_move_pct, "rvol": snapshot.rvol,
            "rvol_sessions_used": rvol_result.sessions_used,
            "bid": snapshot.bid, "ask": snapshot.ask,
            "spread_pct": snapshot.spread_pct,
            "average_turnover": snapshot.average_turnover,
            "turnover_source": "nse_cm_udiff_bhavcopy",
            "source": snapshot.source, "scanner_connected": False,
            "live_execution_enabled": False,
        }
    except HTTPException:
        raise
    except (ValueError, LookupError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Market-quality refresh failed. Verify Kotak quote, NSE turnover access and history.") from exc


def _refresh_market_quality_batch(payload: MarketQualityRefreshBatchInput):
    """Refresh up to 50 NSE equities; prime turnover from one full-market NSE archive pass."""
    if not kotak_sessions.connected or kotak_sessions.client is None:
        raise HTTPException(status_code=409, detail="Connect Kotak Neo before refreshing market quality.")
    if payload.turnover_to_date < payload.turnover_from_date:
        raise HTTPException(status_code=422, detail="Turnover date range is invalid.")
    if (payload.turnover_to_date - payload.turnover_from_date).days + 1 > 31:
        raise HTTPException(status_code=422, detail="Turnover baseline range cannot exceed 31 calendar days.")

    resolved_by_key = {}
    for key in payload.keys:
        try:
            resolved = kotak_catalog.resolve_keys([key])
            if len(resolved) == 1 and resolved[0].kind.value == "EQUITY" and resolved[0].exchange == "NSE":
                resolved_by_key[key] = resolved[0]
        except (ValueError, LookupError):
            continue

    missing_turnover = [
        item for item in resolved_by_key.values()
        if nse_turnover_cache.get(
            item.symbol, "EQ",
            payload.turnover_from_date, payload.turnover_to_date,
        ) is None
    ]
    turnover_prefetch_error = None
    if missing_turnover:
        downloader = None
        try:
            # One archive download per date, parsed once for all symbols. Never
            # fall back to one NSE archive request per stock in this batch.
            downloader = NSEBhavcopyDownloader()
            grouped_rows = downloader.fetch_range_universe(
                payload.turnover_from_date, payload.turnover_to_date, series="EQ",
            )
            for item in missing_turnover:
                symbol = item.symbol
                nse_turnover_cache.put(
                    symbol, "EQ", payload.turnover_from_date, payload.turnover_to_date,
                    grouped_rows.get(symbol, ()),
                )
        except Exception:
            turnover_prefetch_error = (
                "Full-market NSE turnover refresh failed; no per-symbol fallback was attempted."
            )
        finally:
            if downloader is not None:
                downloader.close()

    results = []
    quote_by_token = {}
    quote_fetch_error = None
    valid_instruments = list(resolved_by_key.values())
    if valid_instruments and turnover_prefetch_error is None:
        try:
            provider = KotakNeoMarketData(kotak_sessions.client)
            quote_rows = provider.fetch_normalized_quotes([
                {"instrument_token": item.token, "exchange_segment": "nse_cm"}
                for item in valid_instruments
            ])
            quote_by_token = {
                str(row.get("instrument_token")): row
                for row in quote_rows
                if row.get("instrument_token") is not None
            }
        except Exception:
            quote_fetch_error = "Kotak batch quote request failed; no quote values were inferred."

    for key in payload.keys:
        instrument = resolved_by_key.get(key)
        symbol = instrument.symbol if instrument is not None else key
        try:
            if instrument is None:
                raise HTTPException(status_code=422, detail="Selected key is not a validated NSE cash equity.")
            if turnover_prefetch_error is not None:
                raise HTTPException(status_code=502, detail=turnover_prefetch_error)
            if quote_fetch_error is not None:
                raise HTTPException(status_code=502, detail=quote_fetch_error)
            quote = quote_by_token.get(str(instrument.token))
            if quote is None:
                raise HTTPException(status_code=502, detail="Kotak batch quote omitted this instrument.")
            if any(quote.get(field) is None for field in ("observed_at", "daily_move_pct", "bid", "ask")):
                raise HTTPException(status_code=409, detail="Kotak quote is missing timestamp, daily move or best bid/ask.")
            history = market_candle_store.get(symbol)
            if len(history) < 201:
                raise HTTPException(status_code=409, detail="At least 201 completed 5-minute candles are required.")
            rvol_result = calculate_relative_volume(history, lookback_sessions=20, minimum_sessions=10)
            if rvol_result is None:
                raise HTTPException(status_code=409, detail="RVOL unavailable: need at least 10 prior sessions with the matching 5-minute time slot.")
            turnover_rows = nse_turnover_cache.get(
                symbol, "EQ", payload.turnover_from_date, payload.turnover_to_date
            )
            if turnover_rows is None:
                raise HTTPException(status_code=409, detail="NSE turnover cache is unavailable for this instrument.")
            average_turnover = average_actual_turnover(
                turnover_rows, minimum_sessions=payload.minimum_turnover_sessions
            )
            if average_turnover is None:
                raise HTTPException(status_code=409, detail="NSE-reported average turnover unavailable: insufficient actual trading sessions.")
            observed_at = datetime.fromisoformat(quote["observed_at"])
            snapshot = MarketQualitySnapshot(
                symbol=symbol, observed_at=observed_at,
                source="kotak_batch_quote+nse_bhavcopy+completed_5m_rvol",
                daily_move_pct=float(quote["daily_move_pct"]),
                rvol=float(rvol_result.rvol), bid=float(quote["bid"]),
                ask=float(quote["ask"]), average_turnover=float(average_turnover),
            )
            market_quality_store.update(snapshot)
            results.append({
                "key": key, "symbol": symbol, "status": "ready",
                "rvol": snapshot.rvol, "spread_pct": snapshot.spread_pct,
                "average_turnover": snapshot.average_turnover,
                "observed_at": snapshot.observed_at.isoformat(),
            })
        except HTTPException as exc:
            detail = exc.detail if isinstance(exc.detail, str) else "Quality inputs unavailable."
            results.append({
                "key": key, "symbol": symbol, "status": "not_ready",
                "http_status": exc.status_code, "reason": detail,
            })
        except Exception:
            results.append({
                "key": key, "symbol": symbol, "status": "failed",
                "reason": "Market-quality refresh failed. Verify the instrument and data sources.",
            })

    ready = sum(1 for item in results if item["status"] == "ready")
    return {
        "requested": len(payload.keys), "ready": ready,
        "not_ready": len(results) - ready, "results": results,
        "turnover_fetch_mode": "single_full_market_archive_pass" if missing_turnover else "cache",
        "quote_fetch_mode": "single_batch_request" if valid_instruments else "none",
        "quote_fetch_failed": quote_fetch_error is not None,
        "turnover_prefetch_failed": turnover_prefetch_error is not None,
        "sequential": True, "scanner_connected": False,
        "live_execution_enabled": False,
    }



@app.post("/api/market-data/quality/refresh/batch")
def refresh_market_quality_batch(payload: MarketQualityRefreshBatchInput, request: Request):
    require_local_request(request)
    return _refresh_market_quality_batch(payload)


def _run_quality_refresh_batch(keys: list[str], from_date: date, to_date: date):
    payload = MarketQualityRefreshBatchInput(
        keys=keys,
        turnover_from_date=from_date,
        turnover_to_date=to_date,
        minimum_turnover_sessions=10,
    )
    return _refresh_market_quality_batch(payload)


quality_refresh_worker = MarketQualityRefreshWorker(
    refresh_batch=_run_quality_refresh_batch,
    interval_seconds=15.0,
    batch_size=50,
)


@app.post("/api/market-data/nse/turnover")
def fetch_nse_actual_turnover(payload: NSETurnoverInput, request: Request):
    """Fetch exchange-reported NSE daily turnover; local-only and read-only."""
    require_local_request(request)
    if payload.to_date < payload.from_date:
        raise HTTPException(status_code=422, detail="to_date must be on or after from_date.")
    rows = nse_turnover_cache.get(
        payload.symbol, payload.series, payload.from_date, payload.to_date
    )
    cache_hit = rows is not None
    downloader = None
    try:
        if rows is None:
            downloader = NSEBhavcopyDownloader()
            rows = tuple(downloader.fetch_range(
                payload.from_date, payload.to_date,
                symbol=payload.symbol, series=payload.series,
            ))
            nse_turnover_cache.put(
                payload.symbol, payload.series, payload.from_date, payload.to_date, rows
            )
        average = average_actual_turnover(rows, minimum_sessions=payload.minimum_sessions)
        return {
            "source": "nse_cm_udiff_bhavcopy",
            "symbol": payload.symbol.strip().upper(),
            "series": payload.series.strip().upper(),
            "count": len(rows),
            "cache_hit": cache_hit,
            "minimum_sessions": payload.minimum_sessions,
            "average_turnover": average,
            "average_available": average is not None,
            "rows": [
                {
                    "trade_date": item.trade_date.isoformat(),
                    "traded_quantity": item.traded_quantity,
                    "traded_value": item.traded_value,
                }
                for item in rows
            ],
            "scanner_connected": False,
            "live_execution_enabled": False,
            "message": (
                "Average uses NSE-reported traded value in rupees."
                if average is not None else
                "Insufficient NSE trading sessions for the requested average; no proxy value was substituted."
            ),
        }
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail="NSE bhavcopy retrieval failed or was rate-limited. Retry later.") from exc
    finally:
        if downloader is not None:
            downloader.close()


async def _cleanup_failed_kotak_feed_start() -> None:
    """Best-effort rollback when feed or quality-worker startup fails."""
    global continuous_scanner
    if quality_refresh_worker is not None:
        try:
            await quality_refresh_worker.stop()
        except Exception:
            pass
    try:
        await kotak_sfeed.stop()
    except Exception:
        pass
    if continuous_scanner is not None:
        try:
            continuous_scanner.stop()
        finally:
            continuous_scanner = None


@app.post("/api/kotak/feed/start")
async def start_kotak_feed(payload: KotakFeedStartInput, request: Request, _operator_session: None = Depends(require_operator_session)): 
    require_local_request(request)
    if not kotak_sessions.connected:
        raise HTTPException(status_code=409, detail="Connect Kotak Neo before starting the market feed.")
    global continuous_scanner, scanner_start_note
    try:
        instruments = kotak_catalog.resolve_keys(payload.keys)
        required = {item.key for item in kotak_catalog.fno_cash_instruments()}
        selected = {f"{item.exchange}:{item.token}" for item in instruments}
        if required and required.issubset(selected):
            scanner_candle_store.clear()
            for item in kotak_catalog.fno_cash_instruments():
                history = market_candle_store.get(item.instrument.symbol)
                if history:
                    scanner_candle_store.extend(list(history))
            try:
                candidate_scanner = ContinuousPaperScanner(
                    history=scanner_candle_store, quality=market_quality_store,
                    broker=paper_broker, config_provider=scanner_runtime_config,
                    risk_context_provider=signal_only_risk_context,
                )
                candidate_scanner.start_signal_only()
                continuous_scanner = candidate_scanner
                scanner_start_note = "Signal-only scanner started; automatic full-universe quality refresh is starting."
            except (TypeError, ValueError):
                continuous_scanner = None
                scanner_start_note = "Feed started; save valid paper risk settings to initialize the signal-only scanner."
        else:
            continuous_scanner = None
            scanner_start_note = "Feed started, but scanner requires the complete active F&O cash universe."
        try:
            await kotak_sfeed.start(instruments)
            if required and required.issubset(selected):
                quality_refresh_worker.start(
                    keys=[f"{item.instrument.exchange}:{item.instrument.token}" for item in kotak_catalog.fno_cash_instruments()],
                    turnover_from_date=date.today() - timedelta(days=30),
                    turnover_to_date=date.today(),
                )
        except Exception:
            await _cleanup_failed_kotak_feed_start()
            raise
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"started": True, "subscribed_instruments": len(instruments),
            "scanner_running": bool(continuous_scanner and continuous_scanner.status().get("running")),
            "scanner_execution_mode": "SIGNAL_ONLY" if continuous_scanner else None,
            "scanner_note": scanner_start_note, "orders_placed": 0,
            "market_data_only": True, "live_execution_enabled": False}


@app.post("/api/kotak/feed/stop")
async def stop_kotak_feed(request: Request, _operator_session: None = Depends(require_operator_session)): 
    require_local_request(request)
    if quality_refresh_worker is not None:
        await quality_refresh_worker.stop()
    await kotak_sfeed.stop()
    if continuous_scanner is not None:
        continuous_scanner.stop()
    return {"stopped": True, "scanner_stopped": True, "quality_refresh_stopped": True, "live_execution_enabled": False}


@app.post("/api/kotak/disconnect")
async def kotak_disconnect(request: Request, _operator_session: None = Depends(require_operator_session)): 
    require_local_request(request)
    if quality_refresh_worker is not None:
        await quality_refresh_worker.stop()
    await kotak_sfeed.stop()
    if continuous_scanner is not None:
        continuous_scanner.stop()
    kotak_sessions.disconnect()
    return {"connected": False, "message": "Kotak session cleared from VM-VMS memory."}


@app.post("/api/market-data/validate")
def validate_market_data(payload: list[CandleInput]):
    try:
        candles = [Candle(symbol=item.symbol,
            timestamp=datetime.fromisoformat(item.timestamp.replace("Z", "+00:00")),
            open=item.open, high=item.high, low=item.low, close=item.close,
            volume=item.volume, timeframe=item.timeframe, complete=item.complete)
            for item in payload]
        validate_candle_batch(candles)
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"valid": True, "candles": len(candles)}




@app.post("/api/strategy/scan")
def scan_market_universe(request: Request):
    """Return only eligible NSE cash stocks with fresh, validated scan inputs."""
    require_local_request(request)
    if kotak_catalog.count == 0:
        raise HTTPException(status_code=409, detail="Refresh the Kotak instrument master first.")
    fno_universe = kotak_catalog.fno_stock_universe()
    instruments = kotak_catalog.fno_cash_instruments()
    histories = {}
    quality = {}
    instrument_by_symbol = {}
    not_ready = 0
    stale_history = 0
    missing_quality = 0
    scan_now = datetime.now(timezone.utc)
    max_completed_candle_age = timedelta(minutes=10)
    for item in instruments:
        instrument = item.instrument
        if instrument.exchange != "NSE":
            continue
        history = market_candle_store.get(instrument.symbol)
        if len(history) < 201:
            not_ready += 1
            continue
        latest = history[-1]
        # Candle timestamps are interval starts. A completed 5m bar is
        # current only for a bounded period after its interval has ended.
        candle_end = latest.timestamp.astimezone(timezone.utc) + timedelta(minutes=5)
        candle_age = scan_now - candle_end
        if candle_age < timedelta(0) or candle_age > max_completed_candle_age:
            not_ready += 1
            stale_history += 1
            continue
        snapshot = market_quality_store.get(instrument.symbol, now=scan_now)
        if snapshot is None:
            not_ready += 1
            missing_quality += 1
            continue
        histories[instrument.symbol] = history
        quality[instrument.symbol] = {
            "daily_move_pct": snapshot.daily_move_pct,
            "rvol": snapshot.rvol,
            "spread_pct": snapshot.spread_pct,
            "average_turnover": snapshot.average_turnover,
        }
        instrument_by_symbol[instrument.symbol] = item
    candidates = scan_cash_universe(histories, quality)
    # Expire stale records before considering new signals. Persist each
    # state transition before returning it to the dashboard.
    lifecycle_now = datetime.now().astimezone()
    signal_lifecycle.expire(lifecycle_now)
    signal_lifecycle_store.save(signal_lifecycle)

    passed = []
    for candidate in candidates:
        if not candidate.eligible:
            continue
        item = instrument_by_symbol.get(candidate.symbol)
        if item is None:
            continue
        signal = evaluate_momentum_pullback(
            histories[candidate.symbol],
            rvol=quality[candidate.symbol]["rvol"],
        )
        lifecycle_record = None
        if signal is not None:
            try:
                lifecycle_record = signal_lifecycle.register(signal)
            except ValueError:
                # Existing active signal or a conflicting identity is not
                # re-issued. The scanner result remains informational only.
                lifecycle_record = None
            signal_lifecycle_store.save(signal_lifecycle)
        passed.append({
            "key": item.key, "symbol": candidate.symbol,
            "direction": candidate.direction, "score": candidate.score,
            "last_price": candidate.last_price,
            "daily_move_pct": candidate.daily_move_pct,
            "rvol": candidate.rvol, "spread_pct": candidate.spread_pct,
            "reasons": list(candidate.reasons),
            "signal_id": lifecycle_record.signal_id if lifecycle_record else None,
            "signal_status": lifecycle_record.status.value if lifecycle_record else None,
        })
    return {
        "scanned_at": datetime.now().astimezone().isoformat(),
        "universe_size": len(fno_universe),
        "cash_data_supported_count": len(instruments),
        "unmapped_fno_count": len(fno_universe) - len(instruments),
        "data_ready_count": len(histories),
        "not_ready_count": not_ready,
        "stale_history_count": stale_history,
        "missing_or_stale_quality_count": missing_quality,
        "passed_count": len(passed),
        "candidates": passed, "selection_required": True,
        "orders_placed": 0, "execution_mode": "PAPER",
        "live_execution_enabled": False,
    }


@app.get("/api/strategy/continuous-status")
def continuous_scanner_status(request: Request):
    require_local_request(request)
    feed = kotak_sfeed.status()
    scanner = continuous_scanner.status() if continuous_scanner is not None else None
    return {
        "scanner_running": bool(scanner and scanner.get("running")),
        "scanner_connected": False,
        "scanner_execution_mode": scanner.get("execution_mode") if scanner else None,
        "scanner": scanner,
        "feed_connected": bool(feed.get("connected")),
        "feed_stale": bool(feed.get("stale")),
        "note": scanner_start_note,
        "quality_refresh_automated": bool(quality_refresh_worker and quality_refresh_worker.status().get("running")),
        "quality_refresh_worker": quality_refresh_worker.status() if quality_refresh_worker else {"running": False},
        "orders_placed": 0,
        "live_execution_enabled": False,
    }


@app.get("/api/strategy/signals")
def list_strategy_signals(request: Request):
    """Return durable signal lifecycle state; this endpoint never submits orders."""
    require_local_request(request)
    now = datetime.now().astimezone()
    expired = signal_lifecycle.expire(now)
    if expired:
        signal_lifecycle_store.save(signal_lifecycle)
    return {
        "signals": signal_lifecycle.snapshot(),
        "active_count": sum(1 for item in signal_lifecycle.snapshot() if item["status"] == "ACTIVE"),
        "ttl_bars": signal_lifecycle.ttl_bars,
        "bar_minutes": 5,
        "orders_placed": 0,
        "scanner_connected": False,
        "live_execution_enabled": False,
    }


@app.post("/api/paper/signal-preview")
def preview_paper_signal(payload: PaperSignalPreviewInput, request: Request):
    """Build a read-only paper preview; this endpoint never creates an order."""
    require_local_request(request)
    now = datetime.now().astimezone()
    expired = signal_lifecycle.expire(now)
    if expired:
        signal_lifecycle_store.save(signal_lifecycle)

    record = signal_lifecycle.get(payload.signal_id)
    if record is None or record.status.value != "ACTIVE":
        raise HTTPException(status_code=409, detail="Signal is missing, expired, or already consumed.")
    if record.signal.side.value != payload.side:
        raise HTTPException(status_code=409, detail="Requested side does not match the validated signal.")

    snapshot = market_quality_store.get(record.signal.symbol, now=now)
    if snapshot is None:
        raise HTTPException(status_code=409, detail="Fresh market quote is unavailable; refresh market quality before preview.")
    config = strategy_config_store.get()
    if not config:
        raise HTTPException(status_code=409, detail="Save paper risk settings before requesting an order preview.")

    entry_price = snapshot.ask if payload.side == "BUY" else snapshot.bid
    stop_price = record.signal.invalidation_price
    risk_per_unit = abs(entry_price - stop_price)
    if risk_per_unit <= 0:
        raise HTTPException(status_code=422, detail="Signal stop distance is invalid at the current quote.")
    target_multiple = config.get("target_r_multiple", 2.0)
    if (isinstance(target_multiple, bool) or not isinstance(target_multiple, (int, float))
            or not isfinite(target_multiple) or target_multiple <= 0):
        raise HTTPException(status_code=409, detail="Saved target multiple is invalid; update paper risk settings.")
    if target_multiple < settings.min_reward_risk:
        raise HTTPException(status_code=422, detail="Configured target is below the system minimum reward/risk.")
    if payload.side == "BUY":
        if stop_price >= entry_price:
            raise HTTPException(status_code=409, detail="BUY invalidation is no longer below the current ask.")
        target_price = entry_price + risk_per_unit * target_multiple
    else:
        if stop_price <= entry_price:
            raise HTTPException(status_code=409, detail="SELL invalidation is no longer above the current bid.")
        target_price = entry_price - risk_per_unit * target_multiple

    # Sizing and order submission remain blocked until authenticated approval,
    # daily loss-streak accounting, and durable protective exits are released.
    return {
        "preview_only": True,
        "order_submitted": False,
        "execution_mode": "PAPER_PREVIEW_ONLY",
        "signal_id": record.signal_id,
        "symbol": record.signal.symbol,
        "side": payload.side,
        "quote_source": snapshot.source,
        "quote_observed_at": snapshot.observed_at.isoformat(),
        "bid": snapshot.bid,
        "ask": snapshot.ask,
        "spread_pct": snapshot.spread_pct,
        "entry_reference": entry_price,
        "stop_reference": stop_price,
        "target_reference": target_price,
        "target_r_multiple": target_multiple,
        "quantity": None,
        "risk_sizing_available": False,
        "can_submit": False,
        "block_reason": (
            "Paper submission is locked: global kill switch is active; authenticated approval, "
            "complete loss-streak accounting, and tested durable protective exits are still required."
        ),
        "live_execution_enabled": False,
    }


@app.get("/api/strategy/config")
def get_strategy_config(request: Request):
    require_local_request(request)
    return {
        "configured": strategy_config_store.get() is not None,
        "config": strategy_config_store.get(),
        "auto_trade_available": False,
        "scanner_connected": False,
        "live_execution_enabled": False,
    }


@app.put("/api/strategy/config")
def save_strategy_config(payload: StrategyConfigInput, request: Request, _: None = Depends(require_operator_session)):
    require_local_request(request)
    try:
        saved = strategy_config_store.save(payload.model_dump())
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="Strategy configuration could not be saved.") from exc
    return {
        "saved": True,
        "config": saved,
        "auto_trade_available": False,
        "scanner_connected": False,
        "live_execution_enabled": False,
        "message": "Configuration saved. Auto Trade remains disabled until the continuous scanner, quality gates and paper orchestration are connected and validated.",
    }


@app.get("/api/live/switch")
def live_master_switch_status(_: None = Depends(require_operator_session)):
    """Return the one user-facing live master-switch state; never enables execution."""
    return {"enabled": False, "status": "LOCKED", "live_orders_enabled": False}


@app.post("/api/live/switch")
def set_live_master_switch(payload: LiveMasterSwitchInput, request: Request,
                           _: None = Depends(require_operator_session)):
    """OFF is always available; ON is refused until every live release gate is real."""
    require_local_request(request)
    if not payload.enabled:
        app.state.live_master_switch = False
        return {"enabled": False, "status": "OFF", "live_orders_enabled": False,
                "message": "Live trading is OFF. No broker order was sent."}
    readiness = live_trading_readiness(_=None)
    blockers = readiness.get("blockers", [])
    if blockers or not KotakLiveBroker().execution_available:
        app.state.live_master_switch = False
        raise HTTPException(status_code=409, detail={
            "message": "LIVE switch is locked. Resolve all release blockers first.",
            "enabled": False, "live_orders_enabled": False, "blockers": blockers,
        })
    app.state.live_master_switch = False
    raise HTTPException(status_code=409, detail={
        "message": "Live execution release has not been separately approved.",
        "enabled": False, "live_orders_enabled": False,
        "blockers": [{"code": "release_approval_missing",
                      "message": "A separately reviewed production release is required."}],
    })


@app.get("/api/live/readiness")
def live_trading_readiness(_: None = Depends(require_operator_session)):
    """Authenticated, read-only diagnostics; this endpoint never enables execution."""
    feed = kotak_sfeed.status()
    live_mode_supported = (
        settings.trading_mode.upper() == "LIVE"
        and settings.live_trading_enabled
        and settings.live_order_adapter_enabled
        and settings.allow_live
    )
    return evaluate_live_readiness(
        live_mode_supported=live_mode_supported,
        adapter_available=KotakLiveBroker().execution_available,
        kotak_market_data_session_connected=kotak_sessions.connected,
        market_feed_connected=bool(feed.get("connected")),
        market_feed_stale=bool(feed.get("stale", True)),
        # The current scaffold has no live order/position reconciliation API.
        live_broker_reconciliation_healthy=False,
        kill_switch_active=settings.global_kill_switch,
    )


@app.post("/api/paper/pause")
def pause_paper_entries(_: None = Depends(require_operator_session)):
    paper_broker.pause_entries()
    return {"paused": True}


@app.post("/api/paper/resume")
def resume_paper_entries(_: None = Depends(require_operator_session)):
    raise HTTPException(status_code=409,
        detail="Resume is disabled until authenticated human approval is implemented.")


@app.post("/api/paper/orders")
def create_paper_order(_: None = Depends(require_operator_session)):
    raise HTTPException(status_code=403,
        detail="Direct order creation is disabled. Orders must pass the risk-gated paper pipeline.")


@app.get("/api/paper/orders")
def list_paper_orders():
    return paper_broker.list_orders()


@app.get("/api/paper/portfolio")
def paper_portfolio_snapshot():
    """Read-only positions reconstructed from confirmed durable paper fills."""
    portfolio = PaperPortfolio(broker=paper_broker, journal=paper_order_store)
    snapshot = portfolio.snapshot()
    return {
        "mode": "PAPER",
        "positions": [
            {
                "symbol": position.symbol,
                "side": position.side,
                "quantity": position.quantity,
                "signed_quantity": position.signed_quantity,
                "average_price": position.average_price,
                "mark_price": position.mark_price,
                "realized_pnl": position.realized_pnl,
                "unrealized_pnl": position.unrealized_pnl,
            }
            for position in snapshot.positions
        ],
        "realized_pnl": snapshot.realized_pnl,
        "unrealized_pnl": snapshot.unrealized_pnl,
        "total_pnl": snapshot.total_pnl,
        "reconciliation": {
            "healthy": (
                portfolio.reconciliation_report.healthy
                if portfolio.reconciliation_report is not None else None
            ),
            "checked_orders": (
                portfolio.reconciliation_report.checked_orders
                if portfolio.reconciliation_report is not None else None
            ),
            "checked_fills": (
                portfolio.reconciliation_report.checked_fills
                if portfolio.reconciliation_report is not None else None
            ),
            "issues": (
                [
                    {"code": issue.code, "message": issue.message, "order_id": issue.order_id}
                    for issue in portfolio.reconciliation_report.issues
                ]
                if portfolio.reconciliation_report is not None else []
            ),
        },
        "live_execution_enabled": False,
        "message": "Positions are derived from confirmed simulated fills only; pending orders are excluded. Reconciliation must be healthy before this snapshot is trusted.",
    }
