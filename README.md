# KiteAlgo

KiteAlgo is a local Streamlit research and paper-trading app. Kite CLI is used for read-only market data. The app has no live order-placement path.

## Main strategy

`NIFTY_ETF_DAILY_TREND` is a long-only daily strategy for `NSE:NIFTYBEES`:

- Entry after a completed session when NIFTY is above its 200-day average, NIFTYBEES is above its 50-day average, and its 50-day average is above its 200-day average. The simulated entry is on the next weekday session.
- Exit when the initial 2 x ATR(14) stop is touched, or after a completed daily close below the ETF 50-day average.
- Risk sizing is capped at 0.5% of allocated capital; exposure is capped at 25%; one ETF position; no averaging down.
- A stale or invalid daily bar blocks a signal. ETF trading is cash only; options and leverage are not used by this strategy.

These are rules to research, not evidence that the strategy is profitable. A stop can fill worse after a gap.

## Install and run

```powershell
cd D:\KiteAlgo
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
kite doctor
streamlit run app.py
```

Open the local URL Streamlit prints, normally `http://localhost:8501`. The Kite CLI must already be installed and authenticated in that PowerShell session. Do not paste or commit CLI credentials.

## Basic app procedure

1. Open **Strategy settings** and set the paper capital and caps you want to study. The defaults are INR 100,000 capital, 0.5% risk, and 25% maximum ETF exposure.
2. Click **Update daily data**. Kite CLI history is requested for up to five years, where available. The app stores NIFTY and NIFTYBEES daily bars in local SQLite under `data/`.
3. Click **Check strategy signal**. Fewer than 200 common valid sessions, stale history, or invalid OHLC data produces **WAIT**.
4. To simulate an entry, wait until the next weekday session, click **Refresh NIFTYBEES quote**, inspect the bid/ask and quote age, then use **Paper buy next session** only if the entry signal is still valid. The app sizes whole shares under risk, exposure, and paper-cash limits. Small displayed size can result in a partial paper fill.
5. Review the initial stop and position. Each session, update daily bars and check the signal. Refresh a fresh quote before paper closing. The app does not send automatic orders or guarantee stop execution.
6. Run **Run daily backtest** on the loaded data. Check return against the same-exposure ETF buy-and-hold benchmark, maximum drawdown, win rate, expectancy, profit factor, Sharpe-like statistic, costs, and calendar-year slices. Calendar years are not a substitute for a verified bull/bear/sideways regime study.
7. Review **Paper journal** and keep paper trading for months before considering any separate live-system design.

The optional market feed in the sidebar collects bounded Kite CLI stream windows with retries. Verify its cadence and timestamps during market hours; do not assume a connected status means a complete trading feed.

## Modules and current phase status

- **Foundation / Phase 1:** Read-only Kite CLI wrapper, timeouts, JSON/error handling, verified NIFTY, BANKNIFTY index, and NIFTYBEES symbols, SQLite storage, and unit coverage.
- **Market data / Phase 2:** Tick normalization, bounded stream-window retry loop, stale-tick rejection for candles, local minute candles, and historical candle import. A continuously connected WebSocket service and market-hours reliability are not proven.
- **Strategy architecture / Phase 3:** Independent strategy IDs, concurrent research evaluation, separate strategy positions, and per-strategy risk accounting. The visible production-style workflow currently focuses on one ETF strategy.
- **Options / Phase 4:** A separate defined-risk credit-spread paper engine checks matched legs, expiry, wing direction, quote age and size, max loss, and estimated round-trip costs; spread positions persist in the paper journal. Options strategies are not enabled in the main dashboard, there is no options historical backtest, and the installed Kite CLI history was not verified for expired option contracts. Long option strategy rules and a full options workflow remain incomplete.
- **Paper / Phase 5:** Bid/ask-aware simulated fills, slippage, configured per-order fees, partial fills, rejects, positions, P&L, and journal persistence. Charges are estimates, not a broker fee calculator.
- **Risk / Phase 6:** Paper orders check stale data, quantity, cash, daily and strategy loss, open positions, order count, and the global entry pause. Full margin checks and an exchange calendar are not implemented.
- **Dashboard / Phase 7:** A simplified local dashboard for data, signal, one paper position, backtest, journal, quote, and global entry pause. Options remain read-only in the UI.
- **Backtesting / Phase 8:** Daily ETF next-session backtest with no-look-ahead design, a same-exposure buy-and-hold comparison, drawdown and performance metrics, configurable costs, tracking-cost assumptions, and calendar-year slices. A verified options backtest and complete market-regime validation are not available.

## Tests

```powershell
cd D:\KiteAlgo
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Tests mock Kite CLI calls and cover data normalization, persistence, strategy and risk behavior, paper fills, spread checks, and backtest look-ahead behavior.

## Before any future live trading

This repository cannot trade live. Do not add a live path casually. First verify account-specific Zerodha and exchange requirements, legal applicability, broker-supported APIs, static-IP and algo-tagging requirements, order types, rate limits, and current charges. Confirm the exact Kite CLI/API route and obtain qualified compliance guidance. Then, in a separately reviewed design, validate multiple market regimes, data quality, realistic costs, outages, gap behavior, and months of paper results against a benchmark. The current output is research only.

SEBI's FY26 individual equity-derivatives study reported high loss rates in F&O; that statistic is a warning about derivatives and is not a forecast for this ETF strategy. Current requirements can change, so check the official SEBI circular and broker guidance before designing any live API execution.
