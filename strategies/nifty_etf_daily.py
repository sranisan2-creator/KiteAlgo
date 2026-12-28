"""Long-only NIFTY 50 ETF daily trend strategy and risk-based share sizing."""

from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from math import floor, isfinite
from statistics import mean
from zoneinfo import ZoneInfo


STRATEGY_ID = "NIFTY_ETF_DAILY_TREND"
ETF_INSTRUMENT = "NSE:NIFTYBEES"
INDEX_INSTRUMENT = "NSE:NIFTY 50"


@dataclass(frozen=True)
class DailyDecision:
    strategy_id: str
    action: str
    session_date: str | None
    reason: str
    index_close: float | None = None
    index_sma200: float | None = None
    etf_close: float | None = None
    etf_sma50: float | None = None
    etf_sma200: float | None = None
    atr14: float | None = None
    stop_price: float | None = None
    suggested_exit_price: float | None = None
    estimated_shares: int = 0
    timestamp: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def size_position(capital: float, entry_price: float, atr14: float,
                  risk_fraction: float = 0.005, exposure_fraction: float = 0.25,
                  stop_multiple: float = 2.0) -> tuple[int, float]:
    """Return whole shares and initial stop under both risk and exposure caps."""
    if capital <= 0 or entry_price <= 0 or atr14 <= 0:
        return 0, 0.0
    if not 0 < risk_fraction <= 1 or not 0 < exposure_fraction <= 1 or stop_multiple <= 0:
        raise ValueError("Risk, exposure, and stop settings must be positive and bounded")
    stop = entry_price - stop_multiple * atr14
    if stop <= 0:
        return 0, 0.0
    risk_shares = floor(capital * risk_fraction / (entry_price - stop))
    exposure_shares = floor(capital * exposure_fraction / entry_price)
    return max(0, min(risk_shares, exposure_shares)), stop


def _session(row: dict) -> str:
    value = row.get("start", row.get("date", row.get("timestamp")))
    if hasattr(value, "date"):
        return value.date().isoformat()
    text = str(value)
    return text[:10]


def align_daily(index_candles: list[dict], etf_candles: list[dict]) -> list[tuple[str, dict, dict]]:
    index_by_day = {_session(row): row for row in index_candles}
    etf_by_day = {_session(row): row for row in etf_candles}
    return [(day, index_by_day[day], etf_by_day[day]) for day in sorted(index_by_day.keys() & etf_by_day.keys())]


def completed_sessions_since(session_day: str, today: date | None = None) -> int:
    """Count weekdays after a completed candle, conservatively treating holidays as sessions."""
    start = date.fromisoformat(session_day)
    end = today or datetime.now(ZoneInfo("Asia/Kolkata")).date()
    if end <= start:
        return 0
    count = 0
    cursor = start
    while cursor < end:
        cursor = date.fromordinal(cursor.toordinal() + 1)
        if cursor.weekday() < 5:
            count += 1
    return count


def _indicators(aligned: list[tuple[str, dict, dict]], atr_period: int) -> dict | None:
    if len(aligned) < max(200, atr_period + 1):
        return None
    index_closes = [float(item[1]["close"]) for item in aligned]
    etf_closes = [float(item[2]["close"]) for item in aligned]
    index_sma200 = mean(index_closes[-200:])
    etf_sma50 = mean(etf_closes[-50:])
    etf_sma200 = mean(etf_closes[-200:])
    true_ranges = []
    start = len(aligned) - atr_period
    for idx in range(start, len(aligned)):
        current = aligned[idx][2]
        previous_close = float(aligned[idx - 1][2]["close"])
        high, low = float(current["high"]), float(current["low"])
        true_ranges.append(max(high - low, abs(high - previous_close), abs(low - previous_close)))
    return {"index_close": index_closes[-1], "index_sma200": index_sma200,
            "etf_close": etf_closes[-1], "etf_sma50": etf_sma50,
            "etf_sma200": etf_sma200, "atr14": mean(true_ranges)}


class NiftyEtfDailyTrend:
    """Daily long-only rules. Signals are evaluated on completed candles."""

    def __init__(self, risk_fraction: float = 0.005, exposure_fraction: float = 0.25,
                 atr_period: int = 14, stop_multiple: float = 2.0):
        if atr_period < 1:
            raise ValueError("ATR period must be positive")
        self.risk_fraction = risk_fraction
        self.exposure_fraction = exposure_fraction
        self.atr_period = atr_period
        self.stop_multiple = stop_multiple

    def evaluate(self, index_candles: list[dict], etf_candles: list[dict], capital: float,
                 position: dict | None = None, require_recent_data: bool = True) -> DailyDecision:
        aligned = align_daily(index_candles, etf_candles)
        now = datetime.now(timezone.utc).isoformat()
        day = aligned[-1][0] if aligned else None
        if day and require_recent_data:
            if completed_sessions_since(day) > 1:
                return DailyDecision(STRATEGY_ID, "WAIT", day,
                                     "Latest common candle is more than one weekday old; refresh daily data before acting.",
                                     timestamp=now)
        try:
            for _, index_bar, etf_bar in aligned[-200:]:
                row_values = [float(index_bar[key]) for key in ("open", "high", "low", "close")]
                row_values += [float(etf_bar[key]) for key in ("open", "high", "low", "close")]
                if any(not isfinite(value) or value <= 0 for value in row_values):
                    raise ValueError
                if (row_values[1] < max(row_values[0], row_values[3]) or
                        row_values[2] > min(row_values[0], row_values[3]) or
                        row_values[5] < max(row_values[4], row_values[7]) or
                        row_values[6] > min(row_values[4], row_values[7])):
                    raise ValueError
        except (KeyError, TypeError, ValueError):
            return DailyDecision(STRATEGY_ID, "WAIT", day,
                                 "Recent daily candles are incomplete or have invalid OHLC values.",
                                 timestamp=now)
        indicators = _indicators(aligned, self.atr_period)
        if indicators is None:
            count = len(aligned)
            required = max(200, self.atr_period + 1)
            return DailyDecision(STRATEGY_ID, "WAIT", day,
                                 f"Need {required} complete sessions for daily averages and ATR; have {count}.",
                                 timestamp=now)
        data = aligned[-1][2]
        values = indicators
        required = [values["index_close"], values["index_sma200"], values["etf_close"],
                    values["etf_sma50"], values["etf_sma200"], values["atr14"],
                    float(data.get("open", 0)), float(data.get("high", 0)), float(data.get("low", 0))]
        if any(not isfinite(value) or value <= 0 for value in required):
            return DailyDecision(STRATEGY_ID, "WAIT", day,
                                 "Daily candles contain missing or non-positive OHLC data.",
                                 timestamp=now)
        if position:
            stop = float(position["stop_price"])
            open_price = float(data.get("open", values["etf_close"]))
            low = float(data.get("low", values["etf_close"]))
            if low <= stop:
                exit_price = open_price if open_price < stop else stop
                return DailyDecision(STRATEGY_ID, "EXIT_STOP", day,
                                     f"Daily low touched the initial 2 x ATR stop ({stop:.2f}); paper exit review required.",
                                     **values, stop_price=stop, suggested_exit_price=exit_price, timestamp=now)
            if values["etf_close"] < values["etf_sma50"]:
                return DailyDecision(STRATEGY_ID, "EXIT_NEXT_SESSION", day,
                                     "ETF closed below its 50-day average; exit next session.",
                                     **values, stop_price=stop, timestamp=now)
            return DailyDecision(STRATEGY_ID, "HOLD", day,
                                 "Trend conditions remain valid; keep the original stop unchanged.",
                                 **values, stop_price=stop, timestamp=now)

        conditions = {
            "NIFTY close above 200-day average": values["index_close"] > values["index_sma200"],
            "ETF close above 50-day average": values["etf_close"] > values["etf_sma50"],
            "ETF 50-day average above 200-day average": values["etf_sma50"] > values["etf_sma200"],
        }
        if not all(conditions.values()):
            failed = [label for label, passed in conditions.items() if not passed]
            return DailyDecision(STRATEGY_ID, "WAIT", day, "Entry filters not met: " + "; ".join(failed) + ".",
                                 **values, timestamp=now)
        shares, stop = size_position(capital, values["etf_close"], values["atr14"],
                                     self.risk_fraction, self.exposure_fraction, self.stop_multiple)
        if shares < 1:
            return DailyDecision(STRATEGY_ID, "WAIT", day,
                                 "Entry filters passed, but risk/exposure sizing is below one ETF share.",
                                 **values, timestamp=now)
        return DailyDecision(STRATEGY_ID, "BUY_NEXT_SESSION", day,
                             "All three daily trend filters passed. Buy only on the next session; no leverage.",
                             **values, stop_price=stop, estimated_shares=shares, timestamp=now)
