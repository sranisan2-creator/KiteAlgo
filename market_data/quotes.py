"""Best displayed quote extraction used by paper execution."""

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class BestBook:
    instrument: str
    bid: float | None
    ask: float | None
    bid_quantity: int
    ask_quantity: int
    last_price: float | None
    timestamp: datetime | None

    def age_seconds(self, now: datetime | None = None) -> float | None:
        if self.timestamp is None:
            return None
        now = now or datetime.now(timezone.utc)
        return max(0.0, (now - self.timestamp.astimezone(timezone.utc)).total_seconds())


def _price(row: dict[str, Any] | None) -> float | None:
    if not row:
        return None
    try:
        result = float(row.get("price"))
    except (TypeError, ValueError):
        return None
    return result if result > 0 else None


def normalize_book(instrument: str, payload: dict[str, Any]) -> BestBook:
    quote = payload.get(instrument, payload)
    depth = quote.get("depth") or {}
    buys, sells = depth.get("buy") or [], depth.get("sell") or []
    buy = buys[0] if buys else {}
    sell = sells[0] if sells else {}
    raw_time = quote.get("exchange_time", quote.get("exchange_timestamp",
                              quote.get("timestamp", quote.get("last_trade_time"))))
    stamp = None
    if isinstance(raw_time, (int, float)):
        try:
            stamp = datetime.fromtimestamp(raw_time, timezone.utc)
        except (OSError, ValueError):
            stamp = None
    elif raw_time:
        try:
            stamp = datetime.fromisoformat(str(raw_time).replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=ZoneInfo("Asia/Kolkata"))
        except ValueError:
            stamp = None
    last = quote.get("last_price")
    try:
        last = float(last) if last is not None and float(last) > 0 else None
    except (TypeError, ValueError):
        last = None
    return BestBook(instrument, _price(buy), _price(sell), int(buy.get("quantity") or 0),
                    int(sell.get("quantity") or 0), last, stamp)
