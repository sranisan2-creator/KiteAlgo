"""Application settings. No broker credentials are stored here."""

import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Instrument:
    key: str
    exchange_symbol: str
    token: int


@dataclass(frozen=True)
class Settings:
    instruments: dict[str, Instrument] = field(default_factory=lambda: {
        "NIFTY": Instrument("NIFTY", "NSE:NIFTY 50", 256265),
        "BANKNIFTY": Instrument("BANKNIFTY", "NSE:NIFTY BANK", 260105),
        "NIFTYBEES": Instrument("NIFTYBEES", "NSE:NIFTYBEES", 2707457),
    })
    option_strikes_each_side: int = 5
    cli_timeout_seconds: int = 20
    stream_window_seconds: int = 8
    stream_window_ticks: int = 0
    max_history_points: int = 300
    candle_interval_seconds: int = 60
    data_dir: Path = field(default_factory=lambda: Path(os.environ.get(
        "KITEALGO_DATA_DIR", str(Path(__file__).resolve().parents[1] / "data")
    )))
    paper_initial_cash: float = 100000.0
    paper_slippage_bps: float = 5.0
    paper_fee_per_order: float = 20.0
    max_daily_loss: float = 5000.0
    max_strategy_loss: float = 2500.0
    max_open_positions: int = 5
    max_orders_per_day: int = 30
    max_position_quantity: int = 1000
    max_tick_age_seconds: int = 15

    @property
    def database_path(self) -> Path:
        return self.data_dir / "kitealgo.sqlite3"


SETTINGS = Settings()
