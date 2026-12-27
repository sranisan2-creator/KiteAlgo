"""Pre-trade guardrails used by all paper orders."""

from dataclasses import dataclass, field
from datetime import date, datetime
from zoneinfo import ZoneInfo

from config.settings import SETTINGS


@dataclass(frozen=True)
class RiskLimits:
    max_daily_loss: float = SETTINGS.max_daily_loss
    max_strategy_loss: float = SETTINGS.max_strategy_loss
    max_open_positions: int = SETTINGS.max_open_positions
    max_orders_per_day: int = SETTINGS.max_orders_per_day
    max_position_quantity: int = SETTINGS.max_position_quantity
    max_tick_age_seconds: int = SETTINGS.max_tick_age_seconds


@dataclass
class RiskState:
    day: date | None = None
    daily_realized: float = 0.0
    strategy_realized: dict[str, float] = field(default_factory=dict)
    orders_today: int = 0
    kill_switch: bool = False


@dataclass(frozen=True)
class RiskDecision:
    allowed: bool
    reason: str


class RiskManager:
    def __init__(self, limits: RiskLimits | None = None, state: RiskState | None = None):
        self.limits = limits or RiskLimits()
        self.state = state or RiskState()
        self.reset_day_if_needed()

    def reset_day_if_needed(self) -> None:
        today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
        if self.state.day != today:
            self.state.day = today
            self.state.daily_realized = 0.0
            self.state.strategy_realized.clear()
            self.state.orders_today = 0

    def set_kill_switch(self, enabled: bool) -> None:
        self.state.kill_switch = enabled

    def check(self, strategy_id: str, instrument: str, side: str, quantity: int,
              price: float, open_positions: dict[str, dict], cash: float,
              tick_age_seconds: float | None = None,
              total_open_positions: int | None = None) -> RiskDecision:
        self.reset_day_if_needed()
        if side not in {"BUY", "SELL"} or quantity <= 0 or price <= 0:
            return RiskDecision(False, "Order side, quantity, or price is invalid.")
        is_exit = (side == "SELL" and instrument in open_positions and
                   quantity <= open_positions[instrument].get("quantity", 0))
        if self.state.kill_switch and not is_exit:
            return RiskDecision(False, "Global kill switch is active.")
        if quantity > self.limits.max_position_quantity:
            return RiskDecision(False, "Quantity exceeds the configured position limit.")
        existing_quantity = open_positions.get(instrument, {}).get("quantity", 0)
        if side == "BUY" and existing_quantity + quantity > self.limits.max_position_quantity:
            return RiskDecision(False, "Order would exceed the strategy position quantity limit.")
        existing_quantity = open_positions.get(instrument, {}).get("quantity", 0)
        if side == "BUY" and existing_quantity + quantity > self.limits.max_position_quantity:
            return RiskDecision(False, "Order would exceed the strategy position quantity limit.")
        if tick_age_seconds is None:
            return RiskDecision(False, "Market-data age is required before an order.")
        if tick_age_seconds > self.limits.max_tick_age_seconds:
            return RiskDecision(False, "Market data is stale; order blocked.")
        if self.state.daily_realized <= -abs(self.limits.max_daily_loss) and not is_exit:
            return RiskDecision(False, "Maximum daily loss reached.")
        if self.state.strategy_realized.get(strategy_id, 0.0) <= -abs(self.limits.max_strategy_loss) and not is_exit:
            return RiskDecision(False, "Maximum strategy loss reached.")
        if self.state.orders_today >= self.limits.max_orders_per_day and not is_exit:
            return RiskDecision(False, "Maximum orders per day reached.")
        position_count = len(open_positions) if total_open_positions is None else total_open_positions
        if instrument not in open_positions and position_count >= self.limits.max_open_positions:
            return RiskDecision(False, "Maximum open positions reached.")
        if side == "BUY" and quantity * price > cash:
            return RiskDecision(False, "Insufficient paper cash for this order.")
        if side == "SELL" and (instrument not in open_positions or
                                open_positions[instrument]["quantity"] < quantity):
            return RiskDecision(False, "Short selling is disabled; sell quantity must close a long position.")
        return RiskDecision(True, "Risk checks passed.")

    def record_order(self) -> None:
        self.reset_day_if_needed()
        self.state.orders_today += 1

    def record_realized(self, strategy_id: str, amount: float) -> None:
        self.state.daily_realized += amount
        self.state.strategy_realized[strategy_id] = self.state.strategy_realized.get(strategy_id, 0.0) + amount
