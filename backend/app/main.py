from datetime import datetime

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from backend.app.config import get_settings
from backend.app.execution.paper_broker import OrderSide, PaperBroker
from backend.app.market_data.models import Candle, validate_candle_batch

settings = get_settings()
app = FastAPI(title=settings.app_name, version="1.0.0")
paper_broker = PaperBroker(settings.trading_mode)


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


class PaperOrderInput(BaseModel):
    symbol: str
    side: OrderSide
    quantity: int = Field(gt=0)
    limit_price: float | None = Field(default=None, gt=0)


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
        "kill_switch_enabled": settings.global_kill_switch,
        "paper_entries_paused": paper_broker.entries_paused,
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
    paper_broker.resume_entries()
    return {"paused": False}


@app.post("/api/paper/orders")
def create_paper_order(payload: PaperOrderInput):
    try:
        order = paper_broker.submit(payload.symbol, payload.side, payload.quantity, payload.limit_price)
    except ValueError as exc:
        raise HTTPException(status_code=409 if paper_broker.entries_paused else 422, detail=str(exc)) from exc
    return order


@app.get("/api/paper/orders")
def list_paper_orders():
    return paper_broker.list_orders()
