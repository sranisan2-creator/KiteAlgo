import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from threading import Event
from unittest.mock import patch

from backtesting.engine import BacktestEngine
from broker.kite_cli import KiteCLI, KiteCLIError
from database.store import SQLiteStore
from execution.paper import PaperBroker
from market_data.candles import CandleBuilder
from market_data.history import normalize_historical_row
from market_data.models import Tick
from market_data.quotes import normalize_book
from market_data.runner import MarketDataRunner
from risk.manager import RiskLimits, RiskManager, RiskState
from strategies.engine import EmaRsiStrategy, StrategyRunner


class KiteCLITests(unittest.TestCase):
    @patch("broker.kite_cli.subprocess.run")
    def test_ltp_calls_read_only_json_command(self, run):
        run.return_value = __import__("subprocess").CompletedProcess(
            ["kite"], 0, '{"NSE:INFY":{"last_price":10}}', ""
        )
        client = KiteCLI(executable="kite.exe")
        self.assertEqual(client.ltp(["NSE:INFY"])["NSE:INFY"]["last_price"], 10)
        command = run.call_args.args[0]
        self.assertEqual(command, ["kite.exe", "market", "ltp", "NSE:INFY", "--json"])
        self.assertFalse(run.call_args.kwargs["shell"])

    @patch("broker.kite_cli.subprocess.run")
    def test_cli_error_is_reported(self, run):
        run.return_value = __import__("subprocess").CompletedProcess(["kite"], 1, "", "offline")
        with self.assertRaisesRegex(KiteCLIError, "offline"):
            KiteCLI(executable="kite.exe").ltp(["NSE:INFY"])

    @patch("broker.kite_cli.subprocess.run")
    def test_full_quote_uses_read_only_market_quote(self, run):
        run.return_value = __import__("subprocess").CompletedProcess(
            ["kite"], 0, '{"NFO:OPT":{"last_price":10}}', ""
        )
        result = KiteCLI(executable="kite.exe").quote(["NFO:OPT"])
        self.assertEqual(result["NFO:OPT"]["last_price"], 10)
        self.assertEqual(run.call_args.args[0], ["kite.exe", "market", "quote", "NFO:OPT", "--json"])

    @patch("broker.kite_cli.subprocess.run")
    def test_stream_json_parser_ignores_cli_chatter_and_ansi(self, run):
        run.return_value = __import__("subprocess").CompletedProcess(
            ["kite"], 0, "\x1b[32mstream connected\x1b[0m\r\n{\"ticks\":[{\"last_price\":101}]}\r\n", ""
        )
        rows = KiteCLI(executable="kite.exe").stream_window(["NSE:INFY"])
        self.assertEqual(rows, [{"last_price": 101}])

    @patch("broker.kite_cli.subprocess.Popen")
    def test_cancellable_stream_drains_pipes_while_process_runs(self, popen):
        class StreamingProcess:
            returncode = None

            def poll(self):
                return self.returncode

            def communicate(self, timeout=None):
                if timeout is not None:
                    self.returncode = 0
                    return '{"ticks":[{"last_price":101}]}', ""
                return '{"ticks":[{"last_price":101}]}', ""

        popen.return_value = StreamingProcess()
        rows = KiteCLI(executable="kite.exe", timeout=1).stream_window(
            ["NSE:INFY"], stop_event=Event()
        )
        self.assertEqual(rows, [{"last_price": 101}])

    @patch("broker.kite_cli.subprocess.run")
    def test_json_parser_accepts_utf8_bom(self, run):
        run.return_value = __import__("subprocess").CompletedProcess(
            ["kite"], 0, "\ufeff{\"NSE:INFY\":{\"last_price\":10}}", ""
        )
        self.assertEqual(KiteCLI(executable="kite.exe").ltp(["NSE:INFY"])["NSE:INFY"]["last_price"], 10)


class MarketDataTests(unittest.TestCase):
    def test_tick_normalizes_quote_depth_and_stale_exchange_time(self):
        tick = Tick.from_cli("NSE:INFY", {
            "instrument_token": 408065, "exchange_time": 1798113895, "last_price": 1083.5,
            "depth": {"buy": [{"price": 1083.4, "quantity": 3}],
                      "sell": [{"price": 1083.6, "quantity": 4}]},
        })
        self.assertEqual(tick.bid, 1083.4)
        self.assertEqual(tick.ask_quantity, 4)
        self.assertLess(tick.timestamp, tick.received_at)

    def test_candle_builder_aggregates_and_closes_prior_bucket(self):
        builder = CandleBuilder(60)
        base = datetime(2026, 12, 24, 10, 0, tzinfo=timezone.utc)
        def tick(seconds, price, volume):
            return Tick("NSE:INFY", 1, base.replace(second=seconds), base, price, volume=volume)
        self.assertIsNone(builder.update(tick(1, 10, 100)))
        self.assertIsNone(builder.update(tick(30, 12, 115)))
        completed = builder.update(Tick("NSE:INFY", 1, base.replace(minute=1), base, 11, volume=120))
        self.assertEqual((completed.open, completed.high, completed.low, completed.close), (10, 12, 10, 12))
        self.assertEqual(completed.volume, 15)

    def test_historical_cli_array_is_normalized(self):
        candle = normalize_historical_row("NSE:NIFTY 50", "5minute",
                                          ["2026-12-24T09:15:00+0530", 100, 103, 99, 102, 0])
        self.assertEqual(candle.interval_seconds, 300)
        self.assertEqual(candle.close, 102)
        self.assertIsNotNone(candle.start.tzinfo)

    def test_full_quote_depth_and_local_exchange_timestamp(self):
        book = normalize_book("NFO:OPT", {"NFO:OPT": {
            "last_price": 10.5, "timestamp": "2026-12-24 15:00:00",
            "depth": {"buy": [{"price": 10, "quantity": 25}],
                      "sell": [{"price": 11, "quantity": 30}]},
        }})
        self.assertEqual((book.bid, book.ask, book.ask_quantity), (10, 11, 30))
        self.assertEqual(book.timestamp.tzinfo.key, "Asia/Kolkata")

    def test_sqlite_persists_candles_and_events(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStore(Path(directory) / "test.sqlite3")
            candle = normalize_historical_row("NSE:NIFTY 50", "minute",
                                              ["2026-12-24T09:15:00+0530", 100, 103, 99, 102, 0])
            store.save_candle(candle)
            store.save_event("signal", {"action": "LONG"}, "s1")
            self.assertEqual(store.candles("NSE:NIFTY 50", 60)[0]["close"], 102)
            self.assertEqual(store.events("signal")[0]["payload"]["action"], "LONG")

    def test_stale_stream_tick_is_saved_but_not_used_for_candles(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStore(Path(directory) / "feed.sqlite3")
            runner = MarketDataRunner(["NIFTY"], store, service=object())
            tick = Tick("NSE:NIFTY 50", 256265,
                        datetime(2026, 12, 24, 10, 0, tzinfo=timezone.utc),
                        datetime.now(timezone.utc), 25000)
            runner._accept(tick)
            self.assertEqual(runner.status["state"], "stale")
            self.assertEqual(store.candles("NSE:NIFTY 50"), [])
            self.assertEqual(len(store.latest_ticks()), 1)


class StrategyAndBacktestTests(unittest.TestCase):
    def test_strategy_emits_long_short_and_warmup(self):
        strategy = EmaRsiStrategy("trend", "NSE:NIFTY 50")
        self.assertEqual(strategy.evaluate([10, 11]).action, "WAIT")
        rising = [100 + index for index in range(40)]
        falling = [200 - index for index in range(40)]
        self.assertEqual(strategy.evaluate(rising).action, "LONG")
        self.assertEqual(strategy.evaluate(falling).action, "SHORT")

    def test_concurrent_strategies_keep_independent_histories(self):
        nifty = EmaRsiStrategy("up", "NSE:NIFTY 50")
        bank = EmaRsiStrategy("down", "NSE:NIFTY BANK")
        runner = StrategyRunner([nifty, bank])
        signals = runner.evaluate_all({"NSE:NIFTY 50": list(range(100, 140)),
                                       "NSE:NIFTY BANK": list(range(200, 160, -1))})
        self.assertEqual({item.strategy_id: item.action for item in signals},
                         {"down": "SHORT", "up": "LONG"})
        runner.set_enabled("up", False)
        self.assertEqual([item.strategy_id for item in runner.evaluate_all({})], ["down"])

    def test_backtest_does_not_use_future_closes_for_prior_equity(self):
        strategy = EmaRsiStrategy("test", "NSE:NIFTY 50", fast_period=3, slow_period=5, rsi_period=3)
        prefix = [100 + i * 0.2 for i in range(35)]
        first = BacktestEngine().run([{"close": value} for value in prefix], strategy)
        changed_future = prefix[:25] + [prefix[24] * 0.4] * 10
        second = BacktestEngine().run([{"close": value} for value in changed_future], strategy)
        self.assertEqual(first.equity_curve[:25], second.equity_curve[:25])
        self.assertEqual(len(first.equity_curve), len(prefix))


class RiskAndPaperTests(unittest.TestCase):
    def test_stale_data_and_kill_switch_block_orders(self):
        manager = RiskManager(RiskLimits(max_tick_age_seconds=5))
        positions = {}
        self.assertFalse(manager.check("s", "X", "BUY", 1, 10, positions, 100, 6).allowed)
        self.assertFalse(manager.check("s", "X", "BUY", 1, 10, positions, 100).allowed)
        manager.set_kill_switch(True)
        self.assertFalse(manager.check("s", "X", "BUY", 1, 10, positions, 100, 1).allowed)
        self.assertTrue(manager.check("s", "X", "SELL", 1, 10,
                                      {"X": {"quantity": 2}}, 100, 1).allowed)

    def test_position_quantity_limit_applies_to_additions(self):
        manager = RiskManager(RiskLimits(max_position_quantity=5))
        result = manager.check("s", "X", "BUY", 3, 10, {"X": {"quantity": 3}}, 1000, 1)
        self.assertFalse(result.allowed)

    def test_quote_aware_fill_and_pnl(self):
        manager = RiskManager(RiskLimits(max_position_quantity=20))
        broker = PaperBroker(manager, initial_cash=10000, slippage_bps=0, fee_per_order=2)
        buy = broker.place_order("s1", "OPT", "BUY", 3, 100, 101, 5, 3, tick_age_seconds=1)
        self.assertEqual(buy.status, "FILLED")
        sell = broker.place_order("s1", "OPT", "SELL", 3, 110, 111, 3, 5, tick_age_seconds=1)
        self.assertEqual(sell.status, "FILLED")
        self.assertAlmostEqual(manager.state.daily_realized, 23)
        self.assertFalse(broker.positions)

    def test_partial_fill_and_restart_restore(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStore(Path(directory) / "paper.sqlite3")
            broker = PaperBroker(RiskManager(), store, initial_cash=10000, slippage_bps=0, fee_per_order=0)
            fill = broker.place_order("s1", "OPT", "BUY", 5, 100, 101, 4, 3, tick_age_seconds=1)
            self.assertEqual((fill.quantity, fill.status), (3, "PARTIAL"))
            restored = PaperBroker(RiskManager(), store, initial_cash=10000, slippage_bps=0, fee_per_order=0)
            self.assertEqual(restored.positions[("s1", "OPT")]["quantity"], 3)
            self.assertEqual(restored.cash, broker.cash)

    def test_paper_fill_requires_quote_depth(self):
        broker = PaperBroker(RiskManager(), initial_cash=10000)
        with self.assertRaisesRegex(ValueError, "displayed quantity"):
            broker.place_order("s1", "OPT", "BUY", 1, 100, 101, 0, 0, tick_age_seconds=1)

    def test_rejected_paper_order_is_audited(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStore(Path(directory) / "paper.sqlite3")
            broker = PaperBroker(RiskManager(), store)
            with self.assertRaises(ValueError):
                broker.place_order("s1", "OPT", "BUY", 1, 100, 101, 0, 0, tick_age_seconds=1)
            self.assertEqual(len(store.events("paper_reject")), 1)
            restored = PaperBroker(RiskManager(), store)
            self.assertEqual(restored.risk.state.orders_today, 1)


if __name__ == "__main__":
    unittest.main()
