"""Kite CLI market data snapshots and normalized tick windows."""

from threading import Event

from broker.kite_cli import KiteCLI
from config.settings import SETTINGS
from market_data.models import Tick


class MarketData:
    def __init__(self, kite: KiteCLI | None = None):
        self.kite = kite or KiteCLI(SETTINGS.cli_timeout_seconds)

    def snapshot(self, underlying: str = "NIFTY") -> dict:
        instrument = SETTINGS.instruments[underlying]
        prices = self.kite.ltp([instrument.exchange_symbol])
        chain = self.kite.option_chain(underlying, SETTINGS.option_strikes_each_side)
        quote = prices.get(instrument.exchange_symbol, {})
        spot = quote.get("last_price")
        if spot is None:
            raise ValueError(f"No LTP for {instrument.exchange_symbol}; verify with `kite market resolve`.")
        return {"underlying": underlying, "instrument": instrument.exchange_symbol,
                "spot": float(spot), "ltp": prices, "chain": chain}

    def stream_window(self, underlyings: list[str], stop_event: Event | None = None) -> list[Tick]:
        instruments = [SETTINGS.instruments[key] for key in underlyings]
        rows = self.kite.stream_window(
            [item.exchange_symbol for item in instruments], mode="full",
            limit=SETTINGS.stream_window_ticks,
            timeout_seconds=SETTINGS.stream_window_seconds,
            stop_event=stop_event,
        )
        by_token = {item.token: item.exchange_symbol for item in instruments}
        ticks = []
        for row in rows:
            token = row.get("instrument_token")
            symbol = by_token.get(token)
            if symbol is None and len(instruments) == 1:
                symbol = instruments[0].exchange_symbol
            if symbol:
                try:
                    ticks.append(Tick.from_cli(symbol, row))
                except (TypeError, ValueError):
                    continue
        return ticks

    def quote(self, instrument: str) -> dict:
        return self.kite.quote([instrument])
