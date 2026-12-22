"""Non-overlapping background refresh for validated market-quality inputs."""
from __future__ import annotations
import asyncio
from datetime import date, datetime, timezone
from time import monotonic
from typing import Callable

class MarketQualityRefreshWorker:
    """Sequentially refreshes bounded batches and exposes honest cycle status."""
    def __init__(self, *, refresh_batch: Callable[[list[str], date, date], dict],
                 interval_seconds: float = 15.0, batch_size: int = 50) -> None:
        if not callable(refresh_batch):
            raise ValueError("refresh_batch must be callable")
        if isinstance(interval_seconds, bool) or not isinstance(interval_seconds, (int, float)) or interval_seconds <= 0:
            raise ValueError("interval_seconds must be positive")
        if isinstance(batch_size, bool) or not isinstance(batch_size, int) or not 1 <= batch_size <= 50:
            raise ValueError("batch_size must be between 1 and 50")
        self._refresh_batch = refresh_batch
        self.interval_seconds = float(interval_seconds)
        self.batch_size = batch_size
        self._keys: tuple[str, ...] = ()
        self._from_date: date | None = None
        self._to_date: date | None = None
        self._task: asyncio.Task | None = None
        self._stop_event: asyncio.Event | None = None
        self._cycle_lock = asyncio.Lock()
        self._status = {
            "running": False, "cycle_running": False,
            "last_cycle_started_at": None, "last_cycle_finished_at": None,
            "last_cycle_duration_seconds": None, "last_cycle_requested": 0,
            "last_cycle_ready": 0, "last_cycle_complete": False,
            "last_full_cycle_at": None, "last_error": None,
        }

    def start(self, *, keys: list[str], turnover_from_date: date, turnover_to_date: date) -> bool:
        if not keys or len(set(keys)) != len(keys):
            raise ValueError("worker requires a non-empty unique instrument list")
        if len(keys) > 3000:
            raise ValueError("worker instrument list exceeds the Kotak feed limit")
        if type(turnover_from_date) is not date or type(turnover_to_date) is not date or turnover_to_date < turnover_from_date:
            raise ValueError("worker turnover date range is invalid")
        if self._task is not None and not self._task.done():
            return False
        self._keys = tuple(keys)
        self._from_date, self._to_date = turnover_from_date, turnover_to_date
        self._stop_event = asyncio.Event()
        self._status["running"] = True
        self._task = asyncio.create_task(self._run(), name="market-quality-refresh")
        return True

    async def stop(self) -> None:
        task = self._task
        if task is None:
            self._status["running"] = False
            return
        if self._stop_event is not None:
            self._stop_event.set()
        # Do not cancel an in-flight asyncio.to_thread call: cancellation would
        # leave its network worker running after this task appeared stopped.
        try:
            await task
        except asyncio.CancelledError:
            pass
        self._task = None
        self._status["running"] = False
        self._status["cycle_running"] = False

    async def _run(self) -> None:
        try:
            while self._stop_event is not None and not self._stop_event.is_set():
                await self.run_cycle()
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=self.interval_seconds)
                except asyncio.TimeoutError:
                    continue
        except asyncio.CancelledError:
            raise
        finally:
            self._status["running"] = False
            self._status["cycle_running"] = False

    async def run_cycle(self) -> dict:
        async with self._cycle_lock:
            started, clock = datetime.now(timezone.utc), monotonic()
            requested, ready, failed = len(self._keys), 0, False
            self._status.update({
                "cycle_running": True, "last_cycle_started_at": started.isoformat(),
                "last_cycle_requested": requested, "last_cycle_ready": 0,
                "last_cycle_complete": False, "last_error": None,
            })
            try:
                for offset in range(0, requested, self.batch_size):
                    batch = list(self._keys[offset:offset + self.batch_size])
                    if self._from_date is None or self._to_date is None:
                        raise RuntimeError("worker date range is not initialized")
                    result = await asyncio.to_thread(self._refresh_batch, batch, self._from_date, self._to_date)
                    if not isinstance(result, dict):
                        raise RuntimeError("refresh callback returned an invalid result")
                    batch_ready = result.get("ready")
                    if isinstance(batch_ready, bool) or not isinstance(batch_ready, int):
                        raise RuntimeError("refresh callback omitted a valid ready count")
                    ready += max(0, min(batch_ready, len(batch)))
                    if batch_ready != len(batch):
                        failed = True
            except asyncio.CancelledError:
                raise
            except Exception:
                failed = True
                self._status["last_error"] = "One or more market-quality batches failed."
            finally:
                finished = datetime.now(timezone.utc)
                complete = not failed and requested > 0 and ready == requested
                self._status.update({
                    "cycle_running": False, "last_cycle_finished_at": finished.isoformat(),
                    "last_cycle_duration_seconds": round(monotonic() - clock, 3),
                    "last_cycle_ready": ready, "last_cycle_complete": complete,
                })
                if complete:
                    self._status["last_full_cycle_at"] = finished.isoformat()
            return self.status()

    def status(self) -> dict:
        return {**self._status, "batch_size": self.batch_size,
                "interval_seconds": self.interval_seconds, "universe_count": len(self._keys),
                "live_execution_enabled": False, "orders_placed": 0}
