"""Defined-risk credit spreads with paired legs and no broker write path."""

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo

from database.store import SQLiteStore
from risk.manager import RiskManager


@dataclass(frozen=True)
class OptionLegQuote:
    underlying: str
    symbol: str
    right: str
    expiry: str
    strike: float
    lot_size: int
    bid: float
    ask: float
    bid_quantity: int
    ask_quantity: int
    timestamp: datetime

    def age_seconds(self, now: datetime | None = None) -> float:
        now = now or datetime.now(timezone.utc)
        stamp = self.timestamp
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=ZoneInfo("Asia/Kolkata"))
        return max(0.0, (now - stamp.astimezone(timezone.utc)).total_seconds())


@dataclass(frozen=True)
class CreditSpreadPlan:
    underlying: str
    right: str
    expiry: str
    short_symbol: str
    long_symbol: str
    short_strike: float
    long_strike: float
    quantity: int
    lot_size: int
    lots: int
    short_fill: float
    long_fill: float
    net_credit: float
    max_profit: float
    max_loss: float
    width: float


@dataclass(frozen=True)
class CreditSpreadPosition:
    position_id: str
    strategy_id: str
    plan: CreditSpreadPlan
    opened_at: str


def plan_credit_spread(short_leg: OptionLegQuote, long_leg: OptionLegQuote, lots: int,
                       max_loss_budget: float, slippage_bps: float = 5.0,
                       fee_per_leg: float = 20.0, transaction_cost_bps: float = 5.0,
                       max_quote_age_seconds: float = 15.0,
                       now: datetime | None = None) -> CreditSpreadPlan:
    if lots < 1 or max_loss_budget <= 0:
        raise ValueError("Lots and max-loss budget must be positive.")
    if min(slippage_bps, fee_per_leg, transaction_cost_bps) < 0:
        raise ValueError("Spread costs cannot be negative.")
    if (short_leg.underlying != long_leg.underlying or short_leg.right.upper() != long_leg.right.upper()
            or short_leg.expiry != long_leg.expiry or short_leg.lot_size != long_leg.lot_size):
        raise ValueError("Spread legs must share underlying, option type, expiry, and lot size.")
    right = short_leg.right.upper()
    if right not in {"CE", "PE"}:
        raise ValueError("Option type must be CE or PE.")
    correct_wing = (long_leg.strike > short_leg.strike if right == "CE"
                    else long_leg.strike < short_leg.strike)
    if not correct_wing:
        raise ValueError("The long protective leg must be farther out of the money than the short leg.")
    if short_leg.age_seconds(now) > max_quote_age_seconds or long_leg.age_seconds(now) > max_quote_age_seconds:
        raise ValueError("Spread quote is stale; refresh both option quotes.")
    quantity = lots * short_leg.lot_size
    if short_leg.bid <= 0 or long_leg.ask <= 0:
        raise ValueError("Both legs need valid bid and ask prices.")
    if short_leg.bid_quantity < quantity or long_leg.ask_quantity < quantity:
        raise ValueError("Displayed size is too small to fill both spread legs.")
    slip = slippage_bps / 10000.0
    short_fill = short_leg.bid * (1 - slip)
    long_fill = long_leg.ask * (1 + slip)
    gross_credit = (short_fill - long_fill) * quantity
    gross_notional = (short_fill + long_fill) * quantity
    width = abs(short_leg.strike - long_leg.strike)
    opening_costs = 2 * fee_per_leg + gross_notional * transaction_cost_bps / 10000.0
    closing_costs_at_max_loss = (2 * fee_per_leg + width * quantity *
                                 transaction_cost_bps / 10000.0)
    net_credit = gross_credit - opening_costs
    max_loss = width * quantity - net_credit + closing_costs_at_max_loss
    if net_credit <= 0:
        raise ValueError("Spread has no positive credit after estimated costs.")
    if max_loss <= 0 or max_loss > max_loss_budget:
        raise ValueError(f"Defined max loss {max_loss:.2f} exceeds budget {max_loss_budget:.2f}.")
    return CreditSpreadPlan(short_leg.underlying, right, short_leg.expiry,
                            short_leg.symbol, long_leg.symbol, short_leg.strike,
                            long_leg.strike, quantity, short_leg.lot_size, lots,
                            short_fill, long_fill, net_credit,
                            max(0.0, net_credit - closing_costs_at_max_loss), max_loss, width)


class OptionsPaperEngine:
    """Paired-leg paper spread book. It never calls Kite order commands."""

    def __init__(self, risk: RiskManager, store: SQLiteStore | None = None,
                 initial_cash: float = 100000.0, slippage_bps: float = 5.0,
                 fee_per_leg: float = 20.0, transaction_cost_bps: float = 5.0,
                 max_quote_age_seconds: float = 15.0):
        self.risk = risk
        self.store = store
        self.cash = float(initial_cash)
        self.reserved_risk = 0.0
        self.slippage_bps = slippage_bps
        self.fee_per_leg = fee_per_leg
        self.transaction_cost_bps = transaction_cost_bps
        self.max_quote_age_seconds = max_quote_age_seconds
        self.positions: dict[str, CreditSpreadPosition] = {}
        if store:
            self._restore()

    def _restore(self) -> None:
        events = self.store.events(limit=100000)
        for event in reversed(events):
            category, payload = event["category"], event["payload"]
            if category == "option_spread_open":
                plan = CreditSpreadPlan(**payload["plan"])
                position = CreditSpreadPosition(payload["position_id"], payload["strategy_id"],
                                                plan, payload["opened_at"])
                self.positions[position.position_id] = position
                self.cash += plan.net_credit
                self.reserved_risk += plan.max_loss
                self._restore_order_count(payload["opened_at"])
            elif category == "option_spread_close":
                position = self.positions.pop(payload["position_id"], None)
                if position:
                    self.cash += float(payload["cash_delta"])
                    self.reserved_risk = max(0.0, self.reserved_risk - position.plan.max_loss)
                    close_time = payload["closed_at"]
                    if self._is_today(close_time):
                        self.risk.record_order()
                        self.risk.record_realized(position.strategy_id, float(payload["realized_pnl"]))

    def _is_today(self, value: str) -> bool:
        return datetime.fromisoformat(value).astimezone(ZoneInfo("Asia/Kolkata")).date() == self.risk.state.day

    def _restore_order_count(self, value: str) -> None:
        if self._is_today(value):
            self.risk.record_order()

    def open_credit_spread(self, strategy_id: str, short_leg: OptionLegQuote,
                           long_leg: OptionLegQuote, lots: int,
                           max_loss_budget: float) -> CreditSpreadPosition:
        plan = plan_credit_spread(short_leg, long_leg, lots, max_loss_budget,
                                  self.slippage_bps, self.fee_per_leg,
                                  self.transaction_cost_bps, self.max_quote_age_seconds)
        position_id = uuid4().hex[:12]
        age = max(short_leg.age_seconds(), long_leg.age_seconds())
        portfolio = {key: {"quantity": 1} for key in self.positions}
        decision = self.risk.check(strategy_id, position_id, "BUY", 1, plan.max_loss,
                                   portfolio, self.cash - self.reserved_risk, age,
                                   total_open_positions=len(self.positions))
        if not decision.allowed:
            raise ValueError(f"Spread blocked by risk control: {decision.reason}")
        self.risk.record_order()
        position = CreditSpreadPosition(position_id, strategy_id, plan,
                                        datetime.now(timezone.utc).isoformat())
        self.positions[position_id] = position
        self.cash += plan.net_credit
        self.reserved_risk += plan.max_loss
        self._event("option_spread_open", {"position_id": position_id, "strategy_id": strategy_id,
                                           "plan": asdict(plan), "opened_at": position.opened_at})
        return position

    def close_credit_spread(self, position_id: str, short_leg: OptionLegQuote,
                            long_leg: OptionLegQuote) -> float:
        position = self.positions.get(position_id)
        if not position:
            raise ValueError("Paper spread position was not found.")
        plan = position.plan
        if short_leg.symbol != plan.short_symbol or long_leg.symbol != plan.long_symbol:
            raise ValueError("Closing quotes must match both open spread legs.")
        if max(short_leg.age_seconds(), long_leg.age_seconds()) > self.max_quote_age_seconds:
            raise ValueError("Spread close quote is stale; refresh both option quotes.")
        if short_leg.ask_quantity < plan.quantity or long_leg.bid_quantity < plan.quantity:
            raise ValueError("Displayed size is too small to close both spread legs.")
        portfolio = {key: {"quantity": 1} for key in self.positions}
        decision = self.risk.check(position.strategy_id, position_id, "SELL", 1, 1.0,
                                   portfolio, self.cash, max(short_leg.age_seconds(), long_leg.age_seconds()),
                                   total_open_positions=len(self.positions))
        if not decision.allowed:
            raise ValueError(f"Spread close blocked by risk control: {decision.reason}")
        slip = self.slippage_bps / 10000.0
        debit_per_unit = short_leg.ask * (1 + slip) - long_leg.bid * (1 - slip)
        debit = debit_per_unit * plan.quantity
        close_costs = 2 * self.fee_per_leg + max(0.0, debit) * self.transaction_cost_bps / 10000.0
        cash_delta = -debit - close_costs
        realized = plan.net_credit + cash_delta
        self.cash += cash_delta
        self.reserved_risk = max(0.0, self.reserved_risk - plan.max_loss)
        del self.positions[position_id]
        self.risk.record_order()
        self.risk.record_realized(position.strategy_id, realized)
        closed_at = datetime.now(timezone.utc).isoformat()
        self._event("option_spread_close", {"position_id": position_id, "closed_at": closed_at,
                                            "cash_delta": cash_delta, "realized_pnl": realized})
        return realized

    def _event(self, category: str, payload: dict) -> None:
        if self.store:
            self.store.save_event(category, payload, payload.get("strategy_id"))
