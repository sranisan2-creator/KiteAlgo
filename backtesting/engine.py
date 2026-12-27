"""Deterministic close-to-close research backtester for underlying/futures data."""

from dataclasses import asdict, dataclass
from math import sqrt
from statistics import mean, pstdev

from strategies.engine import EmaRsiStrategy


@dataclass(frozen=True)
class BacktestResult:
    instrument: str
    bars: int
    total_return: float
    max_drawdown: float
    win_rate: float
    expectancy: float
    profit_factor: float | None
    sharpe_like: float
    trades: int
    equity_curve: list[float]
    note: str

    def to_dict(self) -> dict:
        return asdict(self)


class BacktestEngine:
    def run(self, candles: list[dict], strategy: EmaRsiStrategy,
            initial_capital: float = 100000.0, cost_bps: float = 5.0,
            periods_per_year: int = 252 * 375) -> BacktestResult:
        closes = [float(row["close"]) for row in candles]
        if initial_capital <= 0 or cost_bps < 0:
            raise ValueError("initial_capital must be positive and cost_bps non-negative")
        if len(closes) < max(strategy.slow_period, strategy.rsi_period) + 2:
            raise ValueError("Not enough candles for the selected strategy warm-up")
        if any(price <= 0 for price in closes):
            raise ValueError("Candle closes must be positive")

        equity = initial_capital
        curve = [equity]
        bar_returns: list[float] = []
        trade_returns: list[float] = []
        position = 0
        trade_start_equity: float | None = None
        changes = 0
        for next_index in range(1, len(closes)):
            # The signal only sees bars through next_index-1. The new position earns
            # the following close-to-close return, so no current-bar close leaks in.
            signal = strategy.evaluate(closes[:next_index])
            next_position = 1 if signal.action == "LONG" else -1 if signal.action == "SHORT" else 0
            if next_position != position:
                changes += 1
                if position != 0 and trade_start_equity is not None:
                    trade_returns.append(equity / trade_start_equity - 1)
                    trade_start_equity = None
                if next_position != 0:
                    trade_start_equity = equity
                turnover = abs(next_position - position)
                equity *= max(0.0, 1.0 - turnover * cost_bps / 10000.0)
                position = next_position
            bar_return = (closes[next_index] / closes[next_index - 1] - 1.0) * position
            equity *= 1.0 + bar_return
            bar_returns.append(bar_return)
            curve.append(equity)
        if position != 0 and trade_start_equity is not None:
            trade_returns.append(equity / trade_start_equity - 1)

        peak = curve[0]
        max_drawdown = 0.0
        for value in curve:
            peak = max(peak, value)
            max_drawdown = max(max_drawdown, (peak - value) / peak if peak else 0.0)
        wins = [value for value in trade_returns if value > 0]
        losses = [value for value in trade_returns if value < 0]
        gross_loss = abs(sum(losses))
        profit_factor = sum(wins) / gross_loss if gross_loss else (None if wins else 0.0)
        volatility = pstdev(bar_returns) if len(bar_returns) > 1 else 0.0
        sharpe_like = (mean(bar_returns) / volatility * sqrt(periods_per_year)) if volatility else 0.0
        return BacktestResult(
            instrument=strategy.instrument, bars=len(closes),
            total_return=equity / initial_capital - 1, max_drawdown=max_drawdown,
            win_rate=len(wins) / len(trade_returns) if trade_returns else 0.0,
            expectancy=mean(trade_returns) if trade_returns else 0.0,
            profit_factor=profit_factor, sharpe_like=sharpe_like,
            trades=changes // 2 + (1 if position else 0), equity_curve=curve,
            note="Underlying/futures close-to-close research only; costs and execution assumptions are configurable.",
        )
