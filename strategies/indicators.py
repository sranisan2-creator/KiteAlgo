import numpy as np
import pandas as pd


def _series(values) -> pd.Series:
    result = pd.Series(values, dtype="float64")
    if result.empty or not np.isfinite(result.to_numpy()).all():
        raise ValueError("indicator input must contain finite prices")
    return result


def ema(values, period: int) -> pd.Series:
    if period < 1:
        raise ValueError("period must be positive")
    return _series(values).ewm(span=period, adjust=False, min_periods=period).mean()


def rsi(values, period: int = 14) -> pd.Series:
    if period < 1:
        raise ValueError("period must be positive")
    s = _series(values)
    delta = s.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    result = 100 - (100 / (1 + gain / loss.replace(0, np.nan)))
    result = result.where(loss.ne(0), 100.0)
    result = result.where(gain.ne(0) | loss.ne(0), 50.0)
    return result
