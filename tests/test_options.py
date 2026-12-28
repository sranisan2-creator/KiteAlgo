import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from database.store import SQLiteStore
from options.spreads import OptionLegQuote, OptionsPaperEngine, plan_credit_spread
from risk.manager import RiskLimits, RiskManager


def quote(symbol, strike, bid, ask, right="CE", age_seconds=0, bid_quantity=100, ask_quantity=100):
    return OptionLegQuote(
        underlying="NIFTY", symbol=symbol, right=right, expiry="2027-01-28",
        strike=strike, lot_size=50, bid=bid, ask=ask, bid_quantity=bid_quantity,
        ask_quantity=ask_quantity,
        timestamp=datetime.now(timezone.utc) - timedelta(seconds=age_seconds),
    )


class CreditSpreadTests(unittest.TestCase):
    def test_call_credit_spread_is_defined_risk_and_sized_in_lots(self):
        short = quote("NFO:CALL_SHORT", 100, 10, 10.2)
        long = quote("NFO:CALL_LONG", 110, 2, 2.2)
        plan = plan_credit_spread(short, long, lots=1, max_loss_budget=500)
        self.assertEqual(plan.quantity, 50)
        self.assertGreater(plan.max_profit, 0)
        self.assertGreater(plan.max_loss, 0)
        self.assertLessEqual(plan.max_loss, 500)

    def test_max_loss_includes_estimated_closing_fees(self):
        plan = plan_credit_spread(
            quote("NFO:CALL_SHORT", 100, 10, 10.2),
            quote("NFO:CALL_LONG", 110, 2, 2.2),
            lots=1, max_loss_budget=500, slippage_bps=0,
            fee_per_leg=1, transaction_cost_bps=0,
        )
        self.assertAlmostEqual(plan.net_credit, 388)
        self.assertAlmostEqual(plan.max_loss, 114)

    def test_put_spread_requires_long_lower_strike(self):
        short = quote("NFO:PUT_SHORT", 100, 10, 10.2, right="PE")
        long = quote("NFO:PUT_LONG", 90, 2, 2.2, right="PE")
        self.assertEqual(plan_credit_spread(short, long, 1, 500).right, "PE")
        with self.assertRaisesRegex(ValueError, "farther out"):
            plan_credit_spread(long, short, 1, 500)

    def test_spread_blocks_stale_or_unliquid_quotes(self):
        short = quote("NFO:CALL_SHORT", 100, 10, 10.2, age_seconds=20)
        long = quote("NFO:CALL_LONG", 110, 2, 2.2)
        with self.assertRaisesRegex(ValueError, "stale"):
            plan_credit_spread(short, long, 1, 500)
        short = quote("NFO:CALL_SHORT", 100, 10, 10.2, bid_quantity=10)
        with self.assertRaisesRegex(ValueError, "Displayed size"):
            plan_credit_spread(short, long, 1, 500)

    def test_spread_open_close_and_restart_persist(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStore(Path(directory) / "options.sqlite3")
            engine = OptionsPaperEngine(RiskManager(RiskLimits(max_open_positions=3)), store,
                                        initial_cash=10000, slippage_bps=0,
                                        fee_per_leg=1, transaction_cost_bps=0)
            opened = engine.open_credit_spread(
                "spread-test", quote("NFO:CALL_SHORT", 100, 10, 10.2),
                quote("NFO:CALL_LONG", 110, 2, 2.2), 1, 500,
            )
            self.assertIn(opened.position_id, engine.positions)
            restored = OptionsPaperEngine(RiskManager(RiskLimits(max_open_positions=3)), store,
                                          initial_cash=10000, slippage_bps=0,
                                          fee_per_leg=1, transaction_cost_bps=0)
            self.assertIn(opened.position_id, restored.positions)
            pnl = restored.close_credit_spread(
                opened.position_id, quote("NFO:CALL_SHORT", 100, 5, 5.2),
                quote("NFO:CALL_LONG", 110, 1, 1.2),
            )
            self.assertGreater(pnl, 0)
            self.assertNotIn(opened.position_id, restored.positions)


if __name__ == "__main__":
    unittest.main()
