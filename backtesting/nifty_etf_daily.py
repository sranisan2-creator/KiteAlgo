"""Next-session, no-look-ahead backtest for the NIFTY ETF daily trend strategy."""

from dataclasses import asdict, dataclass
from math import floor, sqrt
from statistics import mean, pstdev

from strategies.nifty_etf_daily import DailyDecision, NiftyEtfDailyTrend, align_daily, size_position


@dataclass(frozen=True)
class DailyTrendBacktestResult:
    bars: int
    trades: int
    win_rate: float
    expectancy_inr: float
    profit_factor: float | None
    sharpe_like: float
    strategy_return: float
    buy_and_hold_return: float
    benchmark_curve: list[dict]
    max_drawdown: float
    brokerage_inr: float
    transaction_costs_inr: float
    tracking_costs_inr: float
    equity_curve: list[dict]
    trade_log: list[dict]
    period_returns: list[dict]
    assumptions: dict

    def to_dict(self) -> dict:
        return asdict(self)


def _cost(notional: float, brokerage: float, transaction_bps: float) -> float:
    return brokerage + notional * transaction_bps / 10000.0


class NiftyEtfDailyBacktester:
    def __init__(self, strategy: NiftyEtfDailyTrend | None = None):
        self.strategy = strategy or NiftyEtfDailyTrend()

    def run(self, index_candles: list[dict], etf_candles: list[dict],
            initial_capital: float = 100000.0, risk_fraction: float = 0.005,
            exposure_fraction: float = 0.25, slippage_bps: float = 5.0,
            transaction_cost_bps: float = 5.0, brokerage_per_order: float = 20.0,
            annual_tracking_cost_bps: float = 50.0) -> DailyTrendBacktestResult:
        if initial_capital <= 0 or not 0 < risk_fraction <= 1 or not 0 < exposure_fraction <= 1:
            raise ValueError("Capital must be positive; risk and exposure fractions must be in (0, 1].")
        if min(slippage_bps, transaction_cost_bps, brokerage_per_order,
               annual_tracking_cost_bps) < 0:
            raise ValueError("Backtest costs cannot be negative.")
        aligned = align_daily(index_candles, etf_candles)
        minimum = max(201, self.strategy.atr_period + 2)
        if len(aligned) < minimum:
            raise ValueError(f"Need at least {minimum} common daily candles; found {len(aligned)}.")

        cash = initial_capital
        position: dict | None = None
        trade_log: list[dict] = []
        equity_curve: list[dict] = []
        brokerage_total = 0.0
        transaction_total = 0.0
        tracking_total = 0.0
        peak = initial_capital
        max_drawdown = 0.0

        for idx in range(200, len(aligned)):
            day, index_bar, etf_bar = aligned[idx]
            prior_index = [row[1] for row in aligned[:idx]]
            prior_etf = [row[2] for row in aligned[:idx]]
            decision = self.strategy.evaluate(prior_index, prior_etf, initial_capital, position,
                                              require_recent_data=False)
            opened_today = False

            if position:
                open_price = float(etf_bar.get("open", etf_bar["close"]))
                low_price = float(etf_bar.get("low", etf_bar["close"]))
                exit_reason = None
                raw_exit = None
                if open_price <= position["stop_price"]:
                    raw_exit, exit_reason = open_price, "gap through initial ATR stop"
                elif decision.action == "EXIT_NEXT_SESSION":
                    raw_exit, exit_reason = open_price, "daily close below ETF SMA50"
                elif low_price <= position["stop_price"]:
                    raw_exit, exit_reason = position["stop_price"], "initial ATR stop touched"
                if raw_exit is not None:
                    exit_price = raw_exit * (1 - slippage_bps / 10000.0)
                    notional = position["shares"] * exit_price
                    tx_cost = notional * transaction_cost_bps / 10000.0
                    brokerage_total += brokerage_per_order
                    transaction_total += tx_cost
                    proceeds = notional - brokerage_per_order - tx_cost
                    cash += proceeds
                    pnl = proceeds - position["entry_outlay"] - position["tracking_costs"]
                    trade_log.append({"entry_date": position["entry_date"], "exit_date": day,
                                      "shares": position["shares"], "entry_price": position["entry_price"],
                                      "exit_price": exit_price, "reason": exit_reason,
                                      "net_pnl_inr": pnl})
                    position = None

            if position is None and not opened_today:
                entry_decision = decision if decision.action == "BUY_NEXT_SESSION" else None
                # `decision` above is evaluated on the last completed candle, so any
                # entry executes at today's open, never at the signal day's close.
                if entry_decision:
                    raw_entry = float(etf_bar.get("open", etf_bar["close"]))
                    entry_price = raw_entry * (1 + slippage_bps / 10000.0)
                    shares, stop = size_position(initial_capital, entry_price,
                                                 float(entry_decision.atr14), risk_fraction,
                                                 exposure_fraction, self.strategy.stop_multiple)
                    if shares > 0 and stop > 0:
                        max_affordable = floor(max(0.0, cash - brokerage_per_order) /
                                               (entry_price * (1 + transaction_cost_bps / 10000.0)))
                        shares = min(shares, max_affordable)
                    if shares > 0:
                        notional = shares * entry_price
                        tx_cost = notional * transaction_cost_bps / 10000.0
                        entry_outlay = notional + brokerage_per_order + tx_cost
                        if entry_outlay <= cash:
                            cash -= entry_outlay
                            brokerage_total += brokerage_per_order
                            transaction_total += tx_cost
                            position = {"shares": shares, "entry_price": entry_price,
                                        "entry_date": day, "stop_price": stop,
                                        "entry_outlay": entry_outlay, "tracking_costs": 0.0}
                            opened_today = True
                            low_price = float(etf_bar.get("low", etf_bar["close"]))
                            if low_price <= stop:
                                exit_price = stop * (1 - slippage_bps / 10000.0)
                                exit_notional = shares * exit_price
                                exit_tx = exit_notional * transaction_cost_bps / 10000.0
                                cash += exit_notional - brokerage_per_order - exit_tx
                                brokerage_total += brokerage_per_order
                                transaction_total += exit_tx
                                pnl = (exit_notional - brokerage_per_order - exit_tx
                                       - entry_outlay)
                                trade_log.append({"entry_date": day, "exit_date": day,
                                                  "shares": shares, "entry_price": entry_price,
                                                  "exit_price": exit_price,
                                                  "reason": "initial ATR stop touched after entry",
                                                  "net_pnl_inr": pnl})
                                position = None

            close_price = float(etf_bar["close"])
            if position:
                tracking_cost = (position["shares"] * close_price * annual_tracking_cost_bps /
                                 10000.0 / 252.0)
                cash -= tracking_cost
                position["tracking_costs"] += tracking_cost
                tracking_total += tracking_cost
            equity = cash + (position["shares"] * close_price if position else 0.0)
            peak = max(peak, equity)
            max_drawdown = max(max_drawdown, (peak - equity) / peak if peak else 0.0)
            equity_curve.append({"date": day, "strategy_equity": equity})

        if position:
            day = aligned[-1][0]
            close = float(aligned[-1][2]["close"])
            exit_price = close * (1 - slippage_bps / 10000.0)
            notional = position["shares"] * exit_price
            tx_cost = notional * transaction_cost_bps / 10000.0
            brokerage_total += brokerage_per_order
            transaction_total += tx_cost
            proceeds = notional - brokerage_per_order - tx_cost
            cash += proceeds
            trade_log.append({"entry_date": position["entry_date"], "exit_date": day,
                              "shares": position["shares"], "entry_price": position["entry_price"],
                              "exit_price": exit_price, "reason": "end of test liquidation",
                              "net_pnl_inr": proceeds - position["entry_outlay"] - position["tracking_costs"]})
            position = None
            if equity_curve:
                equity_curve[-1]["strategy_equity"] = cash

        # Same-period buy-and-hold comparator, capped at the strategy's exposure fraction.
        first = aligned[200][2]
        last = aligned[-1][2]
        benchmark_entry = float(first.get("open", first["close"])) * (1 + slippage_bps / 10000.0)
        benchmark_shares = floor(initial_capital * exposure_fraction / benchmark_entry)
        benchmark_notional = benchmark_shares * benchmark_entry
        benchmark_cash = initial_capital - benchmark_notional
        benchmark_cash -= (brokerage_per_order + benchmark_notional * transaction_cost_bps / 10000.0) if benchmark_shares else 0
        benchmark_curve = []
        for day, _, bar in aligned[200:]:
            close = float(bar["close"])
            benchmark_tracking = benchmark_shares * close * annual_tracking_cost_bps / 10000.0 / 252.0
            benchmark_cash -= benchmark_tracking
            benchmark_value = benchmark_cash + benchmark_shares * close
            benchmark_curve.append({"date": day, "benchmark_equity": benchmark_value})
        benchmark_exit = float(last["close"]) * (1 - slippage_bps / 10000.0)
        benchmark_proceeds = benchmark_shares * benchmark_exit
        benchmark_cash += (benchmark_proceeds - brokerage_per_order -
                           benchmark_proceeds * transaction_cost_bps / 10000.0) if benchmark_shares else 0
        if benchmark_curve:
            benchmark_curve[-1]["benchmark_equity"] = benchmark_cash

        peak = initial_capital
        max_drawdown = 0.0
        for point in equity_curve:
            value = point["strategy_equity"]
            peak = max(peak, value)
            max_drawdown = max(max_drawdown, (peak - value) / peak if peak else 0.0)

        trade_pnls = [float(item["net_pnl_inr"]) for item in trade_log]
        wins = [value for value in trade_pnls if value > 0]
        losses = [value for value in trade_pnls if value < 0]
        profit_factor = (sum(wins) / abs(sum(losses)) if losses else
                         (None if wins else 0.0))
        equity_returns = [current["strategy_equity"] / previous["strategy_equity"] - 1.0
                          for previous, current in zip(
                              [{"strategy_equity": initial_capital}, *equity_curve[:-1]], equity_curve)
                          if previous["strategy_equity"] > 0]
        volatility = pstdev(equity_returns) if len(equity_returns) > 1 else 0.0
        sharpe_like = (mean(equity_returns) / volatility * sqrt(252)) if volatility else 0.0
        period_returns = []
        period_year = None
        period_start_strategy = period_start_benchmark = initial_capital
        period_end_strategy = period_end_benchmark = initial_capital
        for strategy_point, benchmark_point in zip(equity_curve, benchmark_curve):
            year = strategy_point["date"][:4]
            if period_year is not None and year != period_year:
                period_returns.append({
                    "year": period_year,
                    "strategy_return": period_end_strategy / period_start_strategy - 1.0,
                    "buy_and_hold_return": period_end_benchmark / period_start_benchmark - 1.0,
                })
                period_start_strategy, period_start_benchmark = period_end_strategy, period_end_benchmark
            if year != period_year:
                period_year = year
            period_end_strategy = strategy_point["strategy_equity"]
            period_end_benchmark = benchmark_point["benchmark_equity"]
        if period_year is not None:
            period_returns.append({
                "year": period_year,
                "strategy_return": period_end_strategy / period_start_strategy - 1.0,
                "buy_and_hold_return": period_end_benchmark / period_start_benchmark - 1.0,
            })
        final_equity = cash
        return DailyTrendBacktestResult(
            bars=len(aligned) - 200, trades=len(trade_log),
            win_rate=len(wins) / len(trade_pnls) if trade_pnls else 0.0,
            expectancy_inr=mean(trade_pnls) if trade_pnls else 0.0,
            profit_factor=profit_factor, sharpe_like=sharpe_like,
            strategy_return=final_equity / initial_capital - 1.0,
            buy_and_hold_return=benchmark_cash / initial_capital - 1.0,
            benchmark_curve=benchmark_curve,
            max_drawdown=max_drawdown, brokerage_inr=brokerage_total,
            transaction_costs_inr=transaction_total,
            tracking_costs_inr=tracking_total,
            equity_curve=equity_curve, trade_log=trade_log, period_returns=period_returns,
            assumptions={"fill": "next session open with configurable adverse slippage",
                         "risk_fraction": risk_fraction, "max_exposure_fraction": exposure_fraction,
                         "stop": f"initial {self.strategy.stop_multiple} x ATR({self.strategy.atr_period})",
                         "brokerage_per_order_inr": brokerage_per_order,
                         "transaction_cost_bps": transaction_cost_bps,
                         "annual_tracking_cost_bps": annual_tracking_cost_bps,
                         "benchmark_exposure_fraction": exposure_fraction,
                         "note": "Cost inputs are provisional; replace with current broker/ETF charges before interpreting results."},
        )
