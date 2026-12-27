# KiteAlgo research and paper trading

KiteAlgo is a local Windows research dashboard that uses the authenticated Kite CLI for
read-only market data. It persists ticks, candles, and journal events in SQLite; runs
independent EMA/RSI research strategies; imports historical underlying candles; and offers
a deterministic backtest and quote-aware paper execution engine. It has no broker order
placement code.

## Confirmed instruments and CLI

The CLI resolve command returned these index instruments:

| Underlying | Exchange symbol | Instrument token |
| --- | --- | ---: |
| NIFTY | `NSE:NIFTY 50` | 256265 |
| BANKNIFTY | `NSE:NIFTY BANK` | 260105 |

The bare `BANKNIFTY` search returned ETF matches, so the app uses the qualified index symbol.
Historical candles were verified as `{"candles": [[timestamp, open, high, low, close, volume], ...]}`.

## Install and run

```powershell
cd D:\KiteAlgo
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
kite doctor
streamlit run app.py
```

The dashboard opens at the local URL printed by Streamlit, usually `http://localhost:8501`.
Use **Start** in the sidebar for bounded full-mode stream windows and **Stop** to cancel the
collector. Start with market open; the app rejects stale exchange timestamps for candle
building and paper fills. Snapshot and historical requests are manually triggered.

## Tests

```powershell
cd D:\KiteAlgo
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Tests mock the CLI and cover JSON/error handling, data normalization and persistence,
strategy isolation, risk blocks, paper fills and restart restore, and a look-ahead regression.

## Current limits

- The stream collector restarts bounded CLI stream windows; live cadence and reconnect
  behavior still need verification during market hours. This is not yet a validated scalper feed.
- The example EMA/RSI strategy is research scaffolding and has no evidence of profitability.
- Backtests use underlying candle closes and configurable basis-point costs. Historical
  options data has not been verified, so option backtests are not included.
- Paper fills require fresh bid/ask prices and displayed size. The index feed may not provide
  an executable book, so the paper broker can reject orders when depth is absent.
- SELL orders only close an existing paper long. Naked short orders, multi-leg credit spreads,
  and option margin simulation are not implemented yet.
- Risk and fee defaults are provisional configuration values, not broker-calculated charges.
- This version cannot place live orders. Do not add `--confirm` or broker write methods.
- The application never reads Kite config directly and does not print credentials. Keep tokens,
  TOTP codes, API keys, and full config files out of source control and chat.
