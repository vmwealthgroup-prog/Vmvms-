import asyncio
from datetime import date
from threading import Lock
from time import sleep
import pytest
from backend.app.market_data.quality_refresh_worker import MarketQualityRefreshWorker

def test_worker_refreshes_batches_sequentially_and_marks_complete():
    calls = []
    worker = MarketQualityRefreshWorker(refresh_batch=lambda keys, start, end: (calls.append(list(keys)) or {"ready": len(keys)}), batch_size=2)
    worker._keys=("NSE:1","NSE:2","NSE:3")
    worker._from_date=date(2026,11,1); worker._to_date=date(2026,12,1)
    status=asyncio.run(worker.run_cycle())
    assert calls == [["NSE:1","NSE:2"],["NSE:3"]]
    assert status["last_cycle_complete"] is True and status["last_cycle_ready"] == 3
    assert status["last_full_cycle_at"] is not None
    assert status["orders_placed"] == 0 and status["live_execution_enabled"] is False

def test_worker_never_overlaps_cycles():
    guard=Lock(); active=0; maximum=0
    def refresh(keys,start,end):
        nonlocal active,maximum
        with guard: active+=1; maximum=max(maximum,active)
        sleep(0.03)
        with guard: active-=1
        return {"ready":len(keys)}
    worker=MarketQualityRefreshWorker(refresh_batch=refresh,batch_size=1)
    worker._keys=("NSE:1",); worker._from_date=date(2026,11,1); worker._to_date=date(2026,12,1)
    async def run(): await asyncio.gather(worker.run_cycle(),worker.run_cycle())
    asyncio.run(run())
    assert maximum == 1

def test_worker_reports_partial_cycle_without_overwriting_last_full_time():
    calls=0
    def refresh(keys,start,end):
        nonlocal calls
        calls+=1
        return {"ready":len(keys) if calls == 1 else 0}
    worker=MarketQualityRefreshWorker(refresh_batch=refresh,batch_size=1)
    worker._keys=("NSE:1",); worker._from_date=date(2026,11,1); worker._to_date=date(2026,12,1)
    first=asyncio.run(worker.run_cycle()); full_at=first["last_full_cycle_at"]
    second=asyncio.run(worker.run_cycle())
    assert second["last_cycle_complete"] is False and second["last_cycle_ready"] == 0
    assert second["last_full_cycle_at"] == full_at

def test_worker_start_stop_and_duplicate_start():
    worker=MarketQualityRefreshWorker(refresh_batch=lambda keys,start,end: {"ready":len(keys)},interval_seconds=60)
    async def run():
        assert worker.start(keys=["NSE:1"],turnover_from_date=date(2026,11,1),turnover_to_date=date(2026,12,1))
        assert not worker.start(keys=["NSE:1"],turnover_from_date=date(2026,11,1),turnover_to_date=date(2026,12,1))
        await asyncio.sleep(0.02); await worker.stop()
        assert worker.status()["running"] is False and worker.status()["cycle_running"] is False
    asyncio.run(run())

def test_worker_rejects_invalid_batches_and_dates():
    worker=MarketQualityRefreshWorker(refresh_batch=lambda *args: {"ready":0})
    with pytest.raises(ValueError):
        worker.start(keys=["NSE:1","NSE:1"],turnover_from_date=date(2026,1,1),turnover_to_date=date(2026,1,2))
    with pytest.raises(ValueError):
        MarketQualityRefreshWorker(refresh_batch=lambda *args: {},batch_size=51)
