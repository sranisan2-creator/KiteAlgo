"""Historical candle retrieval and normalization for supported Kite CLI output."""

from datetime import datetime
import re

from config.settings import SETTINGS
from database.store import SQLiteStore
from market_data.models import Candle
from market_data.service import MarketData

INTERVAL_SECONDS = {
    "minute": 60, "3minute": 180, "5minute": 300, "10minute": 600,
    "15minute": 900, "30minute": 1800, "60minute": 3600, "day": 86400,
}


def normalize_historical_row(instrument: str, interval: str, row) -> Candle:
    if isinstance(row, dict):
        raw_time = row.get("date", row.get("timestamp", row.get("time")))
        values = [raw_time, row.get("open"), row.get("high"), row.get("low"),
                  row.get("close"), row.get("volume", 0)]
    elif isinstance(row, (list, tuple)) and len(row) >= 5:
        values = list(row) + [0] * max(0, 6 - len(row))
    else:
        raise ValueError("Historical candle row must be a timestamped list or object")
    raw_time = values[0]
    if isinstance(raw_time, datetime):
        start = raw_time
    else:
        timestamp = str(raw_time)
        timestamp = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", timestamp)
        start = datetime.fromisoformat(timestamp)
    if start.tzinfo is None:
        raise ValueError("Historical candle timestamp must include a timezone")
    return Candle(instrument, INTERVAL_SECONDS[interval], start, float(values[1]), float(values[2]),
                  float(values[3]), float(values[4]), int(values[5] or 0))


class HistoricalData:
    def __init__(self, store: SQLiteStore, market_data: MarketData | None = None):
        self.store = store
        self.market_data = market_data or MarketData()

    def fetch_and_store(self, underlying: str, interval: str,
                        start: datetime, end: datetime) -> int:
        if interval not in INTERVAL_SECONDS:
            raise ValueError(f"Unsupported candle interval: {interval}")
        instrument = SETTINGS.instruments[underlying]
        rows = self.market_data.kite.historical_candles(instrument.token, interval, start, end)
        candles = [normalize_historical_row(instrument.exchange_symbol, interval, row) for row in rows]
        for candle in candles:
            self.store.save_candle(candle)
        return len(candles)
