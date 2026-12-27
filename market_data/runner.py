"""Cancellable background market-data collector with bounded CLI windows."""

import logging
import threading
from datetime import datetime, timezone
from typing import Callable

from broker.kite_cli import KiteCLIError
from config.settings import SETTINGS
from database.store import SQLiteStore
from market_data.candles import CandleBuilder
from market_data.models import Tick
from market_data.service import MarketData

logger = logging.getLogger(__name__)


class MarketDataRunner:
    def __init__(self, underlyings: list[str], store: SQLiteStore,
                 on_candle: Callable | None = None, service: MarketData | None = None):
        self.underlyings = underlyings
        self.store = store
        self.on_candle = on_candle
        self.service = service or MarketData()
        self.builder = CandleBuilder(SETTINGS.candle_interval_seconds)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.status = {"state": "stopped", "last_tick": None, "last_market_time": None, "ticks": 0,
                       "errors": 0, "last_error": None, "last_window": None}

    def start(self) -> bool:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return False
            self._stop.clear()
            self.status.update(state="starting", last_error=None)
            self._thread = threading.Thread(target=self._run, name="kite-market-data", daemon=True)
            self._thread.start()
            return True

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout)
        if not thread or not thread.is_alive():
            self.status["state"] = "stopped"

    def snapshot_status(self) -> dict:
        return dict(self.status)

    def _run(self) -> None:
        delay = 1.0
        while not self._stop.is_set():
            self.status["state"] = "connecting"
            try:
                ticks = self.service.stream_window(self.underlyings, self._stop)
                self.status["last_window"] = datetime.now(timezone.utc).isoformat()
                if ticks:
                    for tick in ticks:
                        self._accept(tick)
                    last_time = datetime.fromisoformat(self.status["last_market_time"])
                    age = (datetime.now(timezone.utc) - last_time).total_seconds()
                    self.status["state"] = "connected" if age <= SETTINGS.max_tick_age_seconds else "stale"
                    self.status["last_error"] = None
                    delay = 1.0
                else:
                    self.status["state"] = "waiting for ticks"
                    delay = min(5.0, delay + 0.5)
            except KiteCLIError as exc:
                if self._stop.is_set():
                    break
                self.status["state"] = "retrying"
                self.status["errors"] += 1
                self.status["last_error"] = str(exc)
                logger.warning("Kite stream window failed: %s", exc)
                delay = min(30.0, delay * 2)
            except Exception as exc:  # isolate feed failures so Streamlit remains usable
                self.status["state"] = "retrying"
                self.status["errors"] += 1
                self.status["last_error"] = str(exc)
                logger.exception("Unexpected market-data runner failure")
                delay = min(30.0, delay * 2)
            self._stop.wait(delay)
        self.status["state"] = "stopped"

    def _accept(self, tick: Tick) -> None:
        self.store.save_tick(tick)
        age = (datetime.now(timezone.utc) - tick.timestamp).total_seconds()
        self.status["last_market_time"] = tick.timestamp.isoformat()
        self.status["last_tick"] = tick.received_at.isoformat()
        self.status["ticks"] += 1
        if age > SETTINGS.max_tick_age_seconds:
            self.status["state"] = "stale"
            return
        candle = self.builder.update(tick)
        if candle:
            self.store.save_candle(candle)
            if self.on_candle:
                self.on_candle(candle)
