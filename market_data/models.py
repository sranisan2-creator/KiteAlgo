"""Normalized market-data records shared by the feed, strategies and storage."""

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any


def _positive_number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


@dataclass(frozen=True)
class Tick:
    instrument: str
    instrument_token: int | None
    timestamp: datetime
    received_at: datetime
    last_price: float
    bid: float | None = None
    ask: float | None = None
    bid_quantity: int = 0
    ask_quantity: int = 0
    volume: int = 0
    raw: dict[str, Any] | None = None

    @classmethod
    def from_cli(cls, instrument: str, row: dict[str, Any],
                 received_at: datetime | None = None) -> "Tick":
        timestamp_value = row.get("exchange_time") or row.get("last_trade_time")
        timestamp = datetime.now(timezone.utc)
        if timestamp_value:
            try:
                timestamp = datetime.fromtimestamp(float(timestamp_value), timezone.utc)
            except (TypeError, ValueError, OSError):
                pass
        depth = row.get("depth") or {}
        buys = depth.get("buy") or []
        sells = depth.get("sell") or []
        best_buy = buys[0] if buys else {}
        best_sell = sells[0] if sells else {}
        price = _positive_number(row.get("last_price"))
        if price is None:
            raise ValueError(f"Tick for {instrument} has no positive last_price")
        return cls(
            instrument=instrument,
            instrument_token=int(row["instrument_token"]) if row.get("instrument_token") else None,
            timestamp=timestamp,
            received_at=received_at or datetime.now(timezone.utc),
            last_price=price,
            bid=_positive_number(best_buy.get("price")),
            ask=_positive_number(best_sell.get("price")),
            bid_quantity=int(best_buy.get("quantity") or 0),
            ask_quantity=int(best_sell.get("quantity") or 0),
            volume=int(row.get("volume") or 0),
            raw=row,
        )

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["timestamp"] = self.timestamp.isoformat()
        result["received_at"] = self.received_at.isoformat()
        return result


@dataclass(frozen=True)
class Candle:
    instrument: str
    interval_seconds: int
    start: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int = 0

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["start"] = self.start.isoformat()
        return result
