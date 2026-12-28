"""Simple paper-only dashboard for the NIFTY ETF daily trend strategy."""

import logging
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

from backtesting.nifty_etf_daily import NiftyEtfDailyBacktester
from config.settings import SETTINGS
from database.store import SQLiteStore
from execution.paper import PaperBroker
from market_data.history import HistoricalData
from market_data.quotes import normalize_book
from market_data.runner import MarketDataRunner
from market_data.service import MarketData
from risk.manager import RiskManager
from strategies.nifty_etf_daily import (
    ETF_INSTRUMENT,
    INDEX_INSTRUMENT,
    STRATEGY_ID,
    NiftyEtfDailyTrend,
    completed_sessions_since,
    size_position,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
st.set_page_config(page_title="KiteAlgo", layout="wide")


@st.cache_resource
def resources():
    store = SQLiteStore(SETTINGS.database_path)
    risk = RiskManager()
    risk_events = store.events("risk_state", limit=1)
    if risk_events:
        risk.set_kill_switch(bool(risk_events[0]["payload"].get("kill_switch", False)))
    paper = PaperBroker(risk, store)
    feed = MarketDataRunner(["NIFTY", "BANKNIFTY", "NIFTYBEES"], store)
    return store, risk, paper, feed


store, risk, paper, feed = resources()
st.title("KiteAlgo")
st.caption("NIFTY ETF daily trend | paper mode only | no live order placement")
top = st.columns(3)
open_etf_position = paper.positions.get((STRATEGY_ID, ETF_INSTRUMENT))
top[0].metric("Paper cash", f"INR {paper.cash:,.0f}")
top[1].metric("NIFTYBEES shares", open_etf_position["quantity"] if open_etf_position else 0)
top[2].metric("Entry control", "Paused" if risk.state.kill_switch else "Ready")

with st.sidebar:
    st.subheader("Safety")
    st.success("Paper trading")
    st.caption("Options and leverage are disabled for this strategy.")
    kill = st.checkbox("Pause new paper entries", value=risk.state.kill_switch)
    if kill != risk.state.kill_switch:
        risk.set_kill_switch(kill)
        store.save_event("risk_state", {"kill_switch": kill})
    st.divider()
    st.subheader("Optional market feed")
    if st.button("Start feed", use_container_width=True):
        feed.start()
    if st.button("Stop feed", use_container_width=True):
        feed.stop()
    if st.button("Refresh feed status", use_container_width=True):
        st.rerun()
    status = feed.snapshot_status()
    st.metric("Feed", status["state"].upper())
    st.caption(f"Ticks {status['ticks']} | errors {status['errors']}")
    if status["last_error"]:
        st.error(status["last_error"])

with st.expander("Strategy settings", expanded=False):
    c1, c2, c3 = st.columns(3)
    capital = c1.number_input("Allocated paper capital (INR)", min_value=10000.0,
                              value=100000.0, step=10000.0)
    risk_percent = c2.number_input("Risk per trade (%)", min_value=0.1, max_value=2.0,
                                   value=0.5, step=0.1)
    exposure_percent = c3.number_input("Maximum ETF exposure (%)", min_value=5.0, max_value=100.0,
                                       value=25.0, step=5.0)
    st.write("Daily bars | Long only | 50/200-day averages | initial stop = 2 x ATR(14) | one position | no averaging down")


today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
latest_completed_day = today - timedelta(days=1)
index_rows = store.candles(INDEX_INSTRUMENT, 86400, 1000)
etf_rows = store.candles(ETF_INSTRUMENT, 86400, 1000)

st.subheader("1. Daily data")
status_cols = st.columns(3)
status_cols[0].metric("NIFTY sessions saved", len(index_rows))
status_cols[1].metric("NIFTYBEES sessions saved", len(etf_rows))
latest_etf_date = etf_rows[-1]["start"][:10] if etf_rows else "None"
status_cols[2].metric("Latest ETF candle", latest_etf_date)

if st.button("Update daily data", type="primary"):
    start_day = today - timedelta(days=5 * 365 + 2)
    start = datetime.combine(start_day, time(9, 15))
    end = datetime.combine(latest_completed_day, time(15, 30))
    try:
        importer = HistoricalData(store)
        index_count = importer.fetch_and_store("NIFTY", "day", start, end)
        etf_count = importer.fetch_and_store("NIFTYBEES", "day", start, end)
        st.success(f"Saved {index_count} NIFTY and {etf_count} NIFTYBEES daily candles (up to five years, where available).")
        st.rerun()
    except Exception as exc:
        st.error(f"Daily history update failed: {exc}")

st.subheader("2. Daily strategy")
strategy = NiftyEtfDailyTrend(risk_fraction=risk_percent / 100.0,
                              exposure_fraction=exposure_percent / 100.0)
paper_position = paper.positions.get((STRATEGY_ID, ETF_INSTRUMENT))
position_events = store.events("daily_strategy_position", limit=1)
position_meta = position_events[0]["payload"] if position_events else {}
position = None
if paper_position and position_meta.get("active"):
    position = {"stop_price": float(position_meta["stop_price"])}

if st.button("Check strategy signal"):
    decision = strategy.evaluate(index_rows, etf_rows, capital, position)
    st.session_state["daily_decision"] = decision.to_dict()
    store.save_event("daily_strategy_signal", decision.to_dict(), STRATEGY_ID)

decision_data = st.session_state.get("daily_decision")
decision = None
if decision_data:
    from strategies.nifty_etf_daily import DailyDecision
    decision = DailyDecision(**decision_data)
    label = {
        "BUY_NEXT_SESSION": "BUY NEXT SESSION",
        "EXIT_NEXT_SESSION": "EXIT NEXT SESSION",
        "EXIT_STOP": "STOP TOUCHED",
        "HOLD": "HOLD",
        "WAIT": "WAIT",
    }.get(decision.action, decision.action)
    st.info(f"Signal: {label} | {decision.reason}")
    cols = st.columns(4)
    cols[0].metric("NIFTY vs SMA200", "Above" if decision.index_close and decision.index_sma200 and decision.index_close > decision.index_sma200 else "Below")
    cols[1].metric("ETF vs SMA50", "Above" if decision.etf_close and decision.etf_sma50 and decision.etf_close > decision.etf_sma50 else "Below")
    cols[2].metric("ETF SMA50 vs SMA200", "Above" if decision.etf_sma50 and decision.etf_sma200 and decision.etf_sma50 > decision.etf_sma200 else "Below")
    cols[3].metric("ATR14", f"{decision.atr14:.2f}" if decision.atr14 else "Waiting")
    if decision.action == "BUY_NEXT_SESSION":
        st.write(f"Estimated size: {decision.estimated_shares} shares | Estimated stop from signal close: {decision.stop_price:.2f}")
    elif decision.stop_price:
        st.write(f"Initial stop: {decision.stop_price:.2f}")
else:
    st.info("Update daily data, then check the signal. The strategy needs at least 200 complete common sessions.")

st.subheader("3. Paper trade")
st.caption("Paper fills use a fresh Kite quote, displayed size, slippage, and configured fees. Review every order before submitting.")
if st.button("Refresh NIFTYBEES quote"):
    try:
        quote_payload = MarketData().quote(ETF_INSTRUMENT)
        st.session_state["etf_book"] = normalize_book(ETF_INSTRUMENT, quote_payload)
    except Exception as exc:
        st.error(f"Quote request failed: {exc}")

book = st.session_state.get("etf_book")
if book:
    quote_cols = st.columns(4)
    quote_cols[0].metric("Bid", f"{book.bid:.2f}" if book.bid else "Unavailable")
    quote_cols[1].metric("Ask", f"{book.ask:.2f}" if book.ask else "Unavailable")
    quote_cols[2].metric("Ask size", book.ask_quantity)
    age = book.age_seconds()
    quote_cols[3].metric("Quote age", f"{age:.1f}s" if age is not None else "Unknown")

paper_position = paper.positions.get((STRATEGY_ID, ETF_INSTRUMENT))
position_events = store.events("daily_strategy_position", limit=1)
position_meta = position_events[0]["payload"] if position_events else {}
if paper_position:
    st.write(f"Open paper position: {paper_position['quantity']} NIFTYBEES at average {paper_position['average_price']:.2f}")
    stop_price = float(position_meta.get("stop_price", 0.0))
    st.write(f"Initial stop: {stop_price:.2f}" if stop_price else "Initial stop metadata is missing; do not add to this position.")
    quote_stop_hit = bool(book and stop_price and book.last_price and book.last_price <= stop_price)
    signal_exit = bool(decision and decision.action in {"EXIT_STOP", "EXIT_NEXT_SESSION"})
    if quote_stop_hit:
        st.warning("Latest quote is at or below the initial stop. Review the paper exit.")
    if signal_exit:
        st.warning("The daily rule indicates an exit on this session.")
    if book:
        if st.button("Paper close position"):
            try:
                fill = paper.place_order(
                    STRATEGY_ID, ETF_INSTRUMENT, "SELL", int(paper_position["quantity"]),
                    book.bid, book.ask, book.bid_quantity, book.ask_quantity,
                    tick_age_seconds=book.age_seconds(),
                )
                still_open = paper.positions.get((STRATEGY_ID, ETF_INSTRUMENT))
                store.save_event("daily_strategy_position", {
                    "active": bool(still_open),
                    "instrument": ETF_INSTRUMENT,
                    "stop_price": stop_price,
                    "last_order_id": fill.order_id,
                }, STRATEGY_ID)
                st.success(f"Paper exit {fill.status}: {fill.quantity} shares at {fill.price:.2f}.")
                st.rerun()
            except Exception as exc:
                st.error(str(exc))
    else:
        st.info("Refresh the ETF quote to close the paper position. A fresh bid and displayed size are required.")
elif decision and decision.action == "BUY_NEXT_SESSION":
    signal_date = date.fromisoformat(decision.session_date) if decision.session_date else today
    if completed_sessions_since(signal_date, today) != 1:
        st.warning("This entry is valid for the next weekday session only. Refresh daily candles and check the signal again.")
    elif not book:
        st.info("Refresh the ETF quote to size a next-session paper entry.")
    elif st.button("Paper buy next session"):
        try:
            if decision.atr14 is None:
                raise ValueError("ATR is missing; entry is blocked.")
            allocated_capital = min(capital, paper.cash)
            shares, _ = size_position(
                allocated_capital, float(book.ask or 0), decision.atr14,
                risk_percent / 100.0, exposure_percent / 100.0, 2.0,
            )
            if shares < 1:
                raise ValueError("Risk and exposure caps produce less than one ETF share at this quote.")
            fill = paper.place_order(
                STRATEGY_ID, ETF_INSTRUMENT, "BUY", shares, book.bid, book.ask,
                book.bid_quantity, book.ask_quantity, tick_age_seconds=book.age_seconds(),
            )
            stop = fill.price - 2.0 * decision.atr14
            store.save_event("daily_strategy_position", {
                "active": True, "instrument": ETF_INSTRUMENT, "stop_price": stop,
                "atr_at_entry": decision.atr14, "signal_date": decision.session_date,
                "order_id": fill.order_id,
            }, STRATEGY_ID)
            st.success(f"Paper entry {fill.status}: {fill.quantity} shares at {fill.price:.2f}; stop {stop:.2f}.")
            st.rerun()
        except Exception as exc:
            st.error(str(exc))
else:
    if decision and decision.action == "WAIT":
        st.write("No paper entry. Keep options off and wait for all three daily filters.")
    elif not decision:
        st.write("No paper order is available until you check a daily signal.")

st.subheader("4. Backtest")
with st.expander("Backtest costs", expanded=False):
    cost_cols = st.columns(4)
    slip_bps = cost_cols[0].number_input("Slippage (bps)", min_value=0.0, value=5.0)
    transaction_bps = cost_cols[1].number_input("Taxes and exchange costs (bps)", min_value=0.0, value=5.0)
    brokerage = cost_cols[2].number_input("Brokerage per order (INR)", min_value=0.0, value=20.0)
    tracking_bps = cost_cols[3].number_input("ETF tracking cost per year (bps)", min_value=0.0, value=50.0)

if st.button("Run daily backtest"):
    try:
        result = NiftyEtfDailyBacktester(strategy).run(
            index_rows, etf_rows, capital, risk_percent / 100.0,
            exposure_percent / 100.0, slip_bps, transaction_bps, brokerage, tracking_bps,
        )
        st.session_state["daily_backtest"] = result.to_dict()
    except Exception as exc:
        st.error(f"Backtest could not run: {exc}")

backtest_data = st.session_state.get("daily_backtest")
if backtest_data:
    results = backtest_data
    cols = st.columns(5)
    cols[0].metric("Strategy return", f"{results['strategy_return'] * 100:.2f}%")
    cols[1].metric("Buy and hold", f"{results['buy_and_hold_return'] * 100:.2f}%")
    cols[2].metric("Max drawdown", f"{results['max_drawdown'] * 100:.2f}%")
    cols[3].metric("Trades", results["trades"])
    cols[4].metric("Win rate", f"{results['win_rate'] * 100:.1f}%")
    chart = pd.DataFrame(results["equity_curve"]).merge(
        pd.DataFrame(results["benchmark_curve"]), on="date", how="left"
    )
    if not chart.empty:
        st.line_chart(chart.set_index("date")[["strategy_equity", "benchmark_equity"]])
    st.write(f"Average net trade P&L: INR {results['expectancy_inr']:.2f}")
    extra = st.columns(2)
    extra[0].metric("Profit factor", f"{results['profit_factor']:.2f}" if results["profit_factor"] is not None else "No losing trades")
    extra[1].metric("Risk-adjusted (Sharpe-like)", f"{results['sharpe_like']:.2f}")
    st.write(f"Costs: brokerage INR {results['brokerage_inr']:.2f}, transaction INR {results['transaction_costs_inr']:.2f}, tracking INR {results['tracking_costs_inr']:.2f}")
    if results.get("period_returns"):
        st.caption("Calendar-year slices (not labels for bull, bear, or sideways regimes)")
        annual = pd.DataFrame(results["period_returns"])
        annual["strategy_return"] = annual["strategy_return"].map(lambda value: f"{value:.2%}")
        annual["buy_and_hold_return"] = annual["buy_and_hold_return"].map(lambda value: f"{value:.2%}")
        st.dataframe(annual, use_container_width=True, hide_index=True)
    st.caption("Cost assumptions are provisional. Calendar years are not a complete regime study; results are historical simulations, not a profit forecast.")

st.subheader("5. Paper journal")
fill_events = store.events("paper_fill", limit=100)
if fill_events:
    rows = [event["payload"] for event in fill_events]
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
else:
    st.caption("No paper trades recorded yet.")

st.subheader("Read-only option chain")
with st.expander("Open NIFTY or BANKNIFTY chain"):
    option_underlying = st.selectbox("Underlying for chain", ["NIFTY", "BANKNIFTY"])
    if st.button("Fetch option chain"):
        try:
            st.session_state["option_chain"] = MarketData().kite.option_chain(
                option_underlying, SETTINGS.option_strikes_each_side
            )
        except Exception as exc:
            st.error(f"Option-chain request failed: {exc}")
    chain = st.session_state.get("option_chain")
    if chain:
        rows = []
        for item in chain.get("rows", []):
            call, put = item.get("call") or {}, item.get("put") or {}
            rows.append({"CE": call.get("instrument"), "CE LTP": call.get("last_price"),
                         "Strike": item.get("strike"), "PE LTP": put.get("last_price"),
                         "PE": put.get("instrument")})
        if rows:
            st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

st.subheader("Before any live trading")
with st.expander("Required checks before considering live execution", expanded=False):
    st.markdown(
        """
        1. Keep this version in paper mode. It has no live order path.
        2. Verify complete daily history and current ETF quotes. Do not trade on missing or stale data.
        3. Backtest across bull, bear, and sideways periods and compare it with buy-and-hold.
        4. Replace provisional brokerage, taxes, slippage, and tracking-cost assumptions with current figures.
        5. Paper trade for several months, review all losing periods, and confirm the stop and sizing behavior.
        6. Confirm current Zerodha and exchange requirements for your account and exact Kite CLI/API route.
        7. SEBI's retail algo framework and exchange implementation standards apply to API-based algo order flows;
           check broker approval, tagging, static-IP, order-type, and rate-limit requirements before any live work.
        8. Do not add live order placement or a confirmation flag to this development app.
        """
    )
    st.warning("A stop cannot guarantee the maximum loss. Gaps, stale data, and fills can produce larger losses.")
