from datetime import datetime

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from backend.app.config import get_settings
from backend.app.execution.paper_broker import PaperBroker
from backend.app.market_data.models import Candle, validate_candle_batch

settings = get_settings()
app = FastAPI(title=settings.app_name, version="1.0.0")
paper_broker = PaperBroker(settings.trading_mode)
if settings.global_kill_switch:
    paper_broker.pause_entries()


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


@app.get("/api/health")
def health():
    return {"status": "ok", "service": "vm-vms"}


@app.get("/api/status")
def status():
    return {
        "mode": "PAPER",
        "paper_trading_enabled": True,
        "live_trading_enabled": False,
        "live_order_adapter_enabled": False,
        "confirmation_timeframe": "5m",
        "intrabar_signals": False,
        "kill_switch_enabled": settings.global_kill_switch or paper_broker.entries_paused,
        "paper_entries_paused": paper_broker.entries_paused,
        "manual_order_api_enabled": False,
        "resume_api_enabled": False,
    }


@app.post("/api/market-data/validate")
def validate_market_data(payload: list[CandleInput]):
    try:
        candles = [
            Candle(
                symbol=item.symbol,
                timestamp=datetime.fromisoformat(item.timestamp.replace("Z", "+00:00")),
                open=item.open, high=item.high, low=item.low, close=item.close,
                volume=item.volume, timeframe=item.timeframe, complete=item.complete,
            )
            for item in payload
        ]
        validate_candle_batch(candles)
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"valid": True, "candles": len(candles)}


@app.post("/api/paper/pause")
def pause_paper_entries():
    paper_broker.pause_entries()
    return {"paused": True}


@app.post("/api/paper/resume")
def resume_paper_entries():
    raise HTTPException(
        status_code=409,
        detail="Resume is disabled until authenticated human approval is implemented.",
    )


@app.post("/api/paper/orders")
def create_paper_order():
    raise HTTPException(
        status_code=403,
        detail="Direct order creation is disabled. Orders must pass the risk-gated paper pipeline.",
    )


@app.get("/api/paper/orders")
def list_paper_orders():
    return paper_broker.list_orders()
