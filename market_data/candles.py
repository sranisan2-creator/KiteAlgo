"""Small UTC candle builder for normalized ticks."""

from datetime import datetime, timezone

from market_data.models import Candle, Tick


class CandleBuilder:
    def __init__(self, interval_seconds: int = 60):
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be positive")
        self.interval_seconds = interval_seconds
        self._current: dict[str, dict] = {}
        self._last_volume: dict[str, int] = {}

    def update(self, tick: Tick) -> Candle | None:
        epoch = int(tick.timestamp.timestamp())
        bucket_epoch = epoch - epoch % self.interval_seconds
        bucket = datetime.fromtimestamp(bucket_epoch, timezone.utc)
        current = self._current.get(tick.instrument)
        if current is not None and bucket < current["start"]:
            return None
        previous_volume = self._last_volume.get(tick.instrument)
        # Kite's quote volume is session-cumulative; the first observed value is
        # not a candle delta, so start from zero and accumulate subsequent changes.
        volume_delta = max(0, tick.volume - previous_volume) if previous_volume is not None else 0
        self._last_volume[tick.instrument] = tick.volume
        if current is None:
            self._current[tick.instrument] = self._new(tick, bucket, volume_delta)
            return None
        if bucket == current["start"]:
            current["high"] = max(current["high"], tick.last_price)
            current["low"] = min(current["low"], tick.last_price)
            current["close"] = tick.last_price
            current["volume"] += volume_delta
            return None
        completed = self._as_candle(tick.instrument, current)
        self._current[tick.instrument] = self._new(tick, bucket, volume_delta)
        return completed

    def snapshot(self, instrument: str) -> Candle | None:
        current = self._current.get(instrument)
        return self._as_candle(instrument, current) if current else None

    def _new(self, tick: Tick, start: datetime, volume: int) -> dict:
        return {"start": start, "open": tick.last_price, "high": tick.last_price,
                "low": tick.last_price, "close": tick.last_price, "volume": volume}

    def _as_candle(self, instrument: str, values: dict) -> Candle:
        return Candle(instrument, self.interval_seconds, values["start"], values["open"],
                      values["high"], values["low"], values["close"], values["volume"])
