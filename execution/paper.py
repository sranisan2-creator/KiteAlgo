"""Deterministic quote-aware paper execution; there are no broker write calls."""

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo

from config.settings import SETTINGS
from database.store import SQLiteStore
from risk.manager import RiskManager


@dataclass(frozen=True)
class PaperOrder:
    order_id: str
    strategy_id: str
    instrument: str
    side: str
    quantity: int
    order_type: str
    limit_price: float | None = None


@dataclass(frozen=True)
class PaperFill:
    order_id: str
    instrument: str
    strategy_id: str
    side: str
    quantity: int
    price: float
    fee: float
    timestamp: str
    status: str


class PaperBroker:
    def __init__(self, risk: RiskManager, store: SQLiteStore | None = None,
                 initial_cash: float = SETTINGS.paper_initial_cash,
                 slippage_bps: float = SETTINGS.paper_slippage_bps,
                 fee_per_order: float = SETTINGS.paper_fee_per_order):
        self.risk = risk
        self.store = store
        self.cash = float(initial_cash)
        self.slippage_bps = float(slippage_bps)
        self.fee_per_order = float(fee_per_order)
        self.positions: dict[str, dict] = {}
        self.fills: list[PaperFill] = []
        if self.store:
            self._restore()

    def _restore(self) -> None:
        persisted = self.store.events(limit=100000)
        for event in reversed(persisted):
            if event["category"] not in {"paper_fill", "paper_reject"}:
                continue
            payload = event["payload"]
            event_day = datetime.fromisoformat(payload["timestamp"]).astimezone(
                ZoneInfo("Asia/Kolkata")).date()
            if event_day == self.risk.state.day:
                self.risk.record_order()
            if event["category"] == "paper_reject":
                continue
            order = PaperOrder(payload["order_id"], payload["strategy_id"], payload["instrument"],
                               payload["side"], int(payload["quantity"]), "MARKET")
            realized = self._apply_fill(order, int(payload["quantity"]),
                                        float(payload["price"]), float(payload["fee"]))
            if event_day == self.risk.state.day:
                if order.side == "SELL":
                    self.risk.record_realized(order.strategy_id, realized)
            self.fills.append(PaperFill(**{key: payload[key] for key in PaperFill.__dataclass_fields__}))

    def place_order(self, strategy_id: str, instrument: str, side: str, quantity: int,
                    bid: float | None, ask: float | None, bid_quantity: int = 0,
                    ask_quantity: int = 0, order_type: str = "MARKET",
                    limit_price: float | None = None,
                    tick_age_seconds: float | None = None) -> PaperFill:
        side = side.upper()
        order_type = order_type.upper()
        self.risk.record_order()
        reference = ask if side == "BUY" else bid
        if reference is None or reference <= 0:
            self._reject(strategy_id, instrument, side, quantity, "Paper fill rejected: valid bid/ask quote is required.")
        if order_type not in {"MARKET", "LIMIT"}:
            self._reject(strategy_id, instrument, side, quantity, "Paper execution supports MARKET and LIMIT orders.")
        if order_type == "LIMIT" and (limit_price is None or limit_price <= 0):
            self._reject(strategy_id, instrument, side, quantity, "A positive limit_price is required for a LIMIT order.")
        raw_price = reference
        if order_type == "LIMIT":
            if side == "BUY" and reference > limit_price:
                self._reject(strategy_id, instrument, side, quantity, "Limit order did not cross the current ask.")
            if side == "SELL" and reference < limit_price:
                self._reject(strategy_id, instrument, side, quantity, "Limit order did not cross the current bid.")
            raw_price = min(reference, limit_price) if side == "BUY" else max(reference, limit_price)
        strategy_positions = {symbol: pos for (owner, symbol), pos in self.positions.items()
                              if owner == strategy_id}
        decision = self.risk.check(strategy_id, instrument, side, quantity, raw_price,
                                   strategy_positions, self.cash, tick_age_seconds,
                                   total_open_positions=len(self.positions))
        if not decision.allowed:
            self._reject(strategy_id, instrument, side, quantity, f"Paper order blocked: {decision.reason}")
        available = ask_quantity if side == "BUY" else bid_quantity
        fill_quantity = min(quantity, available) if available > 0 else 0
        if fill_quantity == 0:
            self._reject(strategy_id, instrument, side, quantity,
                         "Paper fill rejected: no displayed quantity at the best quote.")
        slip = self.slippage_bps / 10000.0
        price = raw_price if order_type == "LIMIT" else raw_price * (1 + slip if side == "BUY" else 1 - slip)
        fee = self.fee_per_order
        if side == "BUY" and quantity * price + fee > self.cash:
            self._reject(strategy_id, instrument, side, quantity,
                         "Paper order blocked: cash does not cover the requested quantity and fee.")
        order = PaperOrder(uuid4().hex[:12], strategy_id, instrument, side, quantity, order_type, limit_price)
        realized = self._apply_fill(order, fill_quantity, price, fee)
        self.risk.record_realized(strategy_id, realized)
        fill = PaperFill(order.order_id, instrument, strategy_id, side, fill_quantity, price, fee,
                         datetime.now(timezone.utc).isoformat(),
                         "FILLED" if fill_quantity == quantity else "PARTIAL")
        self.fills.append(fill)
        self._event("paper_fill", {**asdict(fill), "requested_quantity": quantity,
                                    "realized_pnl": realized})
        return fill

    def _apply_fill(self, order: PaperOrder, quantity: int, price: float, fee: float) -> float:
        position_key = (order.strategy_id, order.instrument)
        pos = self.positions.get(position_key)
        if order.side == "BUY":
            total_cost = quantity * price + fee
            self.cash -= total_cost
            old_qty = pos["quantity"] if pos else 0
            old_avg = pos["average_price"] if pos else 0.0
            new_qty = old_qty + quantity
            self.positions[position_key] = {
                "quantity": new_qty,
                "average_price": ((old_qty * old_avg) + quantity * price + fee) / new_qty,
                "strategy_id": order.strategy_id,
                "instrument": order.instrument,
            }
            return 0.0
        if not pos or pos["quantity"] < quantity:
            raise ValueError("Paper broker only permits SELL to close an existing long position.")
        realized = (price - pos["average_price"]) * quantity - fee
        self.cash += quantity * price - fee
        remaining = pos["quantity"] - quantity
        if remaining:
            pos["quantity"] = remaining
        else:
            del self.positions[position_key]
        return realized

    def unrealized_pnl(self, marks: dict[str, float]) -> float:
        return sum((marks.get(pos["instrument"], pos["average_price"]) - pos["average_price"]) * pos["quantity"]
                   for pos in self.positions.values())

    def _event(self, category: str, payload: dict) -> None:
        if self.store:
            self.store.save_event(category, payload, payload.get("strategy_id"))

    def _reject(self, strategy_id: str, instrument: str, side: str,
                quantity: int, reason: str) -> None:
        self._event("paper_reject", {
            "strategy_id": strategy_id, "instrument": instrument, "side": side,
            "quantity": quantity, "reason": reason,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
        raise ValueError(reason)
