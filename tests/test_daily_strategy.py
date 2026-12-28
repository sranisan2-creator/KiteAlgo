import unittest
from datetime import date, datetime, timedelta, timezone

from backtesting.nifty_etf_daily import NiftyEtfDailyBacktester
from strategies.nifty_etf_daily import NiftyEtfDailyTrend, completed_sessions_since, size_position


def daily_rows(count=230, etf_adjust=None):
    days = []
    current = date.today() - timedelta(days=1)
    while len(days) < count:
        if current.weekday() < 5:
            days.append(current)
        current -= timedelta(days=1)
    days.reverse()
    index_rows, etf_rows = [], []
    for idx, session in enumerate(days):
        index_close = 18000 + idx * 4.0
        etf_close = 200 + idx * 0.4
        if etf_adjust:
            etf_close = etf_adjust(idx, etf_close)
        start = datetime.combine(session, datetime.min.time(), timezone.utc).isoformat()
        index_rows.append({"start": start, "open": index_close - 1, "high": index_close + 2,
                           "low": index_close - 2, "close": index_close, "volume": 0})
        etf_rows.append({"start": start, "open": etf_close - 0.2, "high": etf_close + 1,
                         "low": etf_close - 1, "close": etf_close, "volume": 1000 + idx})
    return index_rows, etf_rows


class DailyTrendTests(unittest.TestCase):
    def test_entry_filters_and_position_size(self):
        index_rows, etf_rows = daily_rows()
        decision = NiftyEtfDailyTrend().evaluate(index_rows, etf_rows, 100000)
        self.assertEqual(decision.action, "BUY_NEXT_SESSION")
        self.assertGreaterEqual(decision.estimated_shares, 1)
        self.assertLessEqual(decision.estimated_shares * decision.etf_close, 25000)
        self.assertAlmostEqual(decision.stop_price, decision.etf_close - 2 * decision.atr14)

    def test_waits_for_200_sessions_and_does_not_short(self):
        index_rows, etf_rows = daily_rows(199)
        self.assertEqual(NiftyEtfDailyTrend().evaluate(index_rows, etf_rows, 100000).action, "WAIT")
        index_rows, etf_rows = daily_rows(etf_adjust=lambda idx, close: close if idx < 229 else close - 100)
        decision = NiftyEtfDailyTrend().evaluate(index_rows, etf_rows, 100000)
        self.assertIn(decision.action, {"WAIT", "BUY_NEXT_SESSION"})
        self.assertNotIn(decision.action, {"SHORT", "SELL_SHORT"})

    def test_stop_touch_has_priority_for_open_paper_position(self):
        index_rows, etf_rows = daily_rows()
        etf_rows[-1]["low"] = 150
        position = {"stop_price": 160}
        decision = NiftyEtfDailyTrend().evaluate(index_rows, etf_rows, 100000, position)
        self.assertEqual(decision.action, "EXIT_STOP")
        self.assertEqual(decision.suggested_exit_price, 160)

    def test_sizing_respects_both_caps(self):
        shares, stop = size_position(100000, 200, 5, 0.005, 0.25, 2)
        self.assertEqual(stop, 190)
        self.assertLessEqual(shares * 200, 25000)
        self.assertLessEqual(shares * 10, 500)

    def test_entry_window_counts_weekdays_and_rejects_missed_next_session(self):
        self.assertEqual(completed_sessions_since("2026-12-21", date(2026, 12, 22)), 1)
        self.assertEqual(completed_sessions_since("2026-12-21", date(2026, 12, 23)), 2)

    def test_invalid_recent_ohlc_blocks_signal(self):
        index_rows, etf_rows = daily_rows()
        etf_rows[-1]["low"] = etf_rows[-1]["close"] + 1
        decision = NiftyEtfDailyTrend().evaluate(index_rows, etf_rows, 100000)
        self.assertEqual(decision.action, "WAIT")

    def test_backtest_compares_benchmark_and_uses_next_open(self):
        index_rows, etf_rows = daily_rows(240)
        result = NiftyEtfDailyBacktester().run(index_rows, etf_rows)
        self.assertGreater(result.trades, 0)
        self.assertEqual(result.bars, 40)
        self.assertEqual(result.equity_curve[0]["date"], etf_rows[200]["start"][:10])
        self.assertIn("buy_and_hold_return", result.to_dict())
        self.assertIn("profit_factor", result.to_dict())
        self.assertTrue(result.period_returns)
        self.assertGreaterEqual(result.brokerage_inr, 40)

    def test_backtest_prior_equity_is_not_affected_by_later_bars(self):
        index_rows, etf_rows = daily_rows(240)
        changed = [dict(row) for row in etf_rows]
        for row in changed[220:]:
            row["open"] *= 0.65
            row["high"] *= 0.65
            row["low"] *= 0.65
            row["close"] *= 0.65
        engine = NiftyEtfDailyBacktester()
        first = engine.run(index_rows, etf_rows)
        second = engine.run(index_rows, changed)
        self.assertEqual(first.equity_curve[:19], second.equity_curve[:19])


if __name__ == "__main__":
    unittest.main()
