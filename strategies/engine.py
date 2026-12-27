"""Independent research strategies and concurrent evaluation."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Protocol

from strategies.indicators import ema, rsi


@dataclass(frozen=True)
class Signal:
    strategy_id: str
    instrument: str
    action: str
    reason: str
    timestamp: str
    price: float | None = None

    def to_dict(self) -> dict:
        return asdict(self)


class Strategy(Protocol):
    strategy_id: str
    instrument: str
    enabled: bool

    def evaluate(self, prices: list[float]) -> Signal: ...


@dataclass
class EmaRsiStrategy:
    strategy_id: str
    instrument: str
    fast_period: int = 9
    slow_period: int = 21
    rsi_period: int = 14
    bullish_threshold: float = 52.0
    bearish_threshold: float = 48.0
    enabled: bool = True

    def evaluate(self, prices: list[float]) -> Signal:
        now = datetime.now(timezone.utc).isoformat()
        if len(prices) < max(self.slow_period, self.rsi_period) + 1:
            return Signal(self.strategy_id, self.instrument, "WAIT",
                          f"Warm-up: {len(prices)} prices; need {max(self.slow_period, self.rsi_period) + 1}.",
                          now, prices[-1] if prices else None)
        fast = ema(prices, self.fast_period).iloc[-1]
        slow = ema(prices, self.slow_period).iloc[-1]
        momentum = rsi(prices, self.rsi_period).iloc[-1]
        price = float(prices[-1])
        if fast > slow and momentum >= self.bullish_threshold:
            action = "LONG"
        elif fast < slow and momentum <= self.bearish_threshold:
            action = "SHORT"
        else:
            action = "FLAT"
        return Signal(self.strategy_id, self.instrument, action,
                      f"EMA{self.fast_period}={fast:.2f}; EMA{self.slow_period}={slow:.2f}; RSI={momentum:.1f}.",
                      now, price)


class StrategyRunner:
    """Evaluates enabled strategies concurrently with isolated strategy objects."""

    def __init__(self, strategies: list[Strategy] | None = None, max_workers: int = 4):
        self._strategies: dict[str, Strategy] = {}
        self.max_workers = max_workers
        for strategy in strategies or []:
            self.register(strategy)

    def register(self, strategy: Strategy) -> None:
        if strategy.strategy_id in self._strategies:
            raise ValueError(f"Duplicate strategy id: {strategy.strategy_id}")
        self._strategies[strategy.strategy_id] = strategy

    def get(self, strategy_id: str) -> Strategy:
        return self._strategies[strategy_id]

    def set_enabled(self, strategy_id: str, enabled: bool) -> None:
        self._strategies[strategy_id].enabled = enabled

    def evaluate_all(self, histories: dict[str, list[float]]) -> list[Signal]:
        selected = [s for s in self._strategies.values() if s.enabled]
        results: list[Signal] = []
        with ThreadPoolExecutor(max_workers=min(self.max_workers, max(1, len(selected)))) as pool:
            futures = {pool.submit(s.evaluate, histories.get(s.instrument, [])): s
                       for s in selected}
            for future in as_completed(futures):
                strategy = futures[future]
                try:
                    results.append(future.result())
                except Exception as exc:
                    results.append(Signal(strategy.strategy_id, strategy.instrument, "ERROR",
                                          f"Strategy evaluation failed: {exc}",
                                          datetime.now(timezone.utc).isoformat()))
        return sorted(results, key=lambda item: item.strategy_id)


def default_runner() -> StrategyRunner:
    return StrategyRunner([
        EmaRsiStrategy("nifty_ema_rsi", "NSE:NIFTY 50"),
        EmaRsiStrategy("banknifty_ema_rsi", "NSE:NIFTY BANK"),
    ])
