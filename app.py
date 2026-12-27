"""Streamlit research dashboard. All broker access is read-only and execution is paper-only."""

import logging
from datetime import date, datetime, time, timedelta

import pandas as pd
import streamlit as st

from backtesting.engine import BacktestEngine
from config.settings import SETTINGS
from database.store import SQLiteStore
from execution.paper import PaperBroker
from market_data.history import HistoricalData
from market_data.quotes import normalize_book
from market_data.runner import MarketDataRunner
from market_data.service import MarketData
from risk.manager import RiskManager
from strategies.engine import default_runner

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
st.set_page_config(page_title="KiteAlgo", layout="wide")
st.title("KiteAlgo   research and paper mode")
st.caption("Kite CLI read-only market data   simulated execution only   no live order placement")


@st.cache_resource
def resources():
    store = SQLiteStore(SETTINGS.database_path)
    risk = RiskManager()
    risk_events = store.events("risk_state", limit=1)
    if risk_events:
        risk.set_kill_switch(bool(risk_events[0]["payload"].get("kill_switch", False)))
    paper = PaperBroker(risk, store)
    strategies = default_runner()
    feed = MarketDataRunner(["NIFTY", "BANKNIFTY"], store)
    return store, risk, paper, strategies, feed


store, risk, paper, strategies, feed = resources()
with st.sidebar:
    st.subheader("Market feed")
    st.caption("The CLI feed is collected in bounded windows. Validate cadence during market hours.")
    left, right = st.columns(2)
    if left.button("Start", type="primary", use_container_width=True):
        feed.start()
    if right.button("Stop", use_container_width=True):
        feed.stop()
    if st.button("Refresh feed status", use_container_width=True):
        st.rerun()
    status = feed.snapshot_status()
    st.metric("Feed", status["state"].upper(), help="Stale exchange timestamps block candle building and paper fills.")
    st.caption(f"Ticks: {status['ticks']}   Errors: {status['errors']}")
    if status["last_market_time"]:
        st.caption(f"Last exchange tick: {status['last_market_time']}")
    if status["last_error"]:
        st.error(status["last_error"])
    st.divider()
    st.subheader("Strategy controls")
    for strategy_id in ("nifty_ema_rsi", "banknifty_ema_rsi"):
        strategy = strategies.get(strategy_id)
        enabled = st.checkbox(f"Enable {strategy.instrument}", value=strategy.enabled, key=f"enabled_{strategy_id}")
        strategies.set_enabled(strategy_id, enabled)
    kill_switch = st.checkbox("Global paper stop", value=risk.state.kill_switch)
    if kill_switch != risk.state.kill_switch:
        risk.set_kill_switch(kill_switch)
        store.save_event("risk_state", {"kill_switch": kill_switch})
    st.caption(f"Orders today: {risk.state.orders_today}/{risk.limits.max_orders_per_day}")

tabs = st.tabs(["Overview", "Historical data & backtest", "Paper ledger", "Risk"])
with tabs[0]:
    st.subheader("Market snapshot")
    selected = st.selectbox("Underlying", list(SETTINGS.instruments))
    if st.button("Fetch snapshot"):
        try:
            st.session_state["snapshot"] = MarketData().snapshot(selected)
        except Exception as exc:
            st.error(f"Snapshot failed: {exc}")
    snapshot = st.session_state.get("snapshot")
    if snapshot:
        a, b, c = st.columns(3)
        a.metric("Spot", f"{snapshot['spot']:,.2f}")
        b.metric("Option-chain expiry", snapshot["chain"].get("expiry", " "))
        c.metric("Stream state", status["state"].upper())
        st.caption("Snapshot quotes outside market hours may be stale and are not executable prices.")
        table = []
        for row in snapshot["chain"].get("rows", []):
            call, put = row.get("call") or {}, row.get("put") or {}
            table.append({"CE": call.get("instrument"), "CE LTP": call.get("last_price"),
                          "CE OI": call.get("oi"), "Strike": row.get("strike"),
                          "PE LTP": put.get("last_price"), "PE OI": put.get("oi"),
                          "PE": put.get("instrument")})
        if table:
            st.dataframe(pd.DataFrame(table), use_container_width=True, hide_index=True)

    st.subheader("Persisted one-minute candles")
    histories = {}
    for key, instrument in SETTINGS.instruments.items():
        rows = store.candles(instrument.exchange_symbol, SETTINGS.candle_interval_seconds, 500)
        histories[instrument.exchange_symbol] = [float(row["close"]) for row in rows]
        st.write(f"{key}: {len(rows)} candles")
        if rows:
            frame = pd.DataFrame(rows)
            frame["start"] = pd.to_datetime(frame["start"])
            st.line_chart(frame.set_index("start")["close"], height=180)
    signal_rows = [signal.to_dict() for signal in strategies.evaluate_all(histories)]
    st.subheader("Independent strategy signals (research only)")
    st.dataframe(pd.DataFrame(signal_rows), use_container_width=True, hide_index=True)
    if st.button("Record displayed signals"):
        for signal in signal_rows:
            store.save_event("signal", signal, signal["strategy_id"])
        st.success("Signals recorded in the local journal.")

with tabs[1]:
    st.subheader("Import historical candles")
    col1, col2, col3 = st.columns(3)
    hist_underlying = col1.selectbox("Instrument", list(SETTINGS.instruments), key="history_underlying")
    interval = col2.selectbox("Interval", ["minute", "3minute", "5minute", "10minute", "15minute", "30minute", "60minute", "day"], index=2)
    hist_day = col3.date_input("Session date", value=date.today() - timedelta(days=1))
    if st.button("Fetch and save historical candles"):
        try:
            count = HistoricalData(store).fetch_and_store(
                hist_underlying, interval,
                datetime.combine(hist_day, time(9, 15)), datetime.combine(hist_day, time(15, 30)),
            )
            st.success(f"Saved {count} candles for {hist_underlying}.")
        except Exception as exc:
            st.error(f"Historical fetch failed: {exc}")

    st.subheader("Underlying/futures backtest")
    backtest_instrument = st.selectbox("Backtest instrument", list(SETTINGS.instruments), key="backtest_underlying")
    backtest_interval = st.selectbox("Stored interval", ["minute", "3minute", "5minute", "10minute", "15minute", "30minute", "60minute", "day"], index=2, key="backtest_interval")
    initial_capital = st.number_input("Paper capital (INR)", min_value=1000.0, value=SETTINGS.paper_initial_cash, step=10000.0)
    cost_bps = st.number_input("Transaction cost per position change (bps)", min_value=0.0, value=5.0, step=1.0)
    interval_seconds = {"minute": 60, "3minute": 180, "5minute": 300, "10minute": 600,
                        "15minute": 900, "30minute": 1800, "60minute": 3600, "day": 86400}[backtest_interval]
    historical = store.candles(SETTINGS.instruments[backtest_instrument].exchange_symbol,
                               interval_seconds, 20000)
    st.caption(f"Stored bars available: {len(historical)}. Options backtests wait for verified historical option data.")
    if st.button("Run backtest"):
        try:
            strategy = strategies.get(
                "nifty_ema_rsi" if backtest_instrument == "NIFTY" else "banknifty_ema_rsi"
            )
            result = BacktestEngine().run(historical, strategy, initial_capital, cost_bps)
            st.json({key: value for key, value in result.to_dict().items() if key != "equity_curve"})
            st.line_chart(pd.DataFrame({"equity": result.equity_curve}))
        except Exception as exc:
            st.error(f"Backtest could not run: {exc}")

with tabs[2]:
    st.subheader("Paper positions")
    st.caption("Paper quotes come from a read-only full quote request. Fresh displayed size is required to simulate a fill.")
    with st.form("fetch_paper_quote"):
        paper_instrument = st.text_input("Tradable exchange:symbol", placeholder="NFO:exact-option-symbol")
        fetch_quote = st.form_submit_button("Fetch quote")
    if fetch_quote:
        try:
            if ":" not in paper_instrument or not paper_instrument.strip():
                raise ValueError("Enter the exact exchange:symbol returned by Kite, such as NFO:SYMBOL.")
            quote_payload = MarketData().quote(paper_instrument.strip())
            st.session_state["paper_quote"] = normalize_book(paper_instrument.strip(), quote_payload)
        except Exception as exc:
            st.error(f"Quote request failed: {exc}")
    book = st.session_state.get("paper_quote")
    if book:
        st.write({"instrument": book.instrument, "bid": book.bid, "bid_quantity": book.bid_quantity,
                  "ask": book.ask, "ask_quantity": book.ask_quantity, "last_price": book.last_price,
                  "quote_age_seconds": book.age_seconds()})
        with st.form("place_paper_order"):
            side = st.selectbox("Paper side", ["BUY", "SELL"])
            strategy_id = st.selectbox("Strategy owner", ["nifty_ema_rsi", "banknifty_ema_rsi"])
            quantity = st.number_input("Quantity", min_value=1, max_value=risk.limits.max_position_quantity, value=1)
            order_type = st.selectbox("Paper order type", ["MARKET", "LIMIT"])
            limit_price = st.number_input("Limit price", min_value=0.0,
                                          value=float(book.ask if side == "BUY" and book.ask else book.bid or 0.0),
                                          disabled=order_type != "LIMIT")
            place = st.form_submit_button("Simulate paper fill")
        if place:
            try:
                fill = paper.place_order(
                    strategy_id, book.instrument, side, int(quantity), book.bid, book.ask,
                    book.bid_quantity, book.ask_quantity, order_type=order_type,
                    limit_price=limit_price if order_type == "LIMIT" else None,
                    tick_age_seconds=book.age_seconds(),
                )
                st.success(f"{fill.status}: {fill.quantity} at {fill.price:.2f}; fee {fill.fee:.2f} INR")
            except Exception as exc:
                st.error(str(exc))
    positions = [{"strategy": pos["strategy_id"], "instrument": pos["instrument"],
                  "quantity": pos["quantity"], "average_price": pos["average_price"]}
                 for pos in paper.positions.values()]
    st.metric("Paper cash", f" {paper.cash:,.2f}")
    marks = {book.instrument: book.last_price} if book and book.last_price else {}
    st.metric("Unrealized P&L at last fetched marks", f" {paper.unrealized_pnl(marks):,.2f}")
    if positions:
        st.dataframe(pd.DataFrame(positions), use_container_width=True, hide_index=True)
    else:
        st.info("No simulated positions yet. PaperBroker requires fresh bid/ask quotes with displayed size.")
    st.subheader("Paper fills")
    fill_events = store.events("paper_fill", limit=200)
    if fill_events:
        st.dataframe(pd.DataFrame([event["payload"] for event in fill_events]), use_container_width=True, hide_index=True)
    else:
        st.caption("No paper fills recorded.")
    rejected_events = store.events("paper_reject", limit=100)
    if rejected_events:
        st.subheader("Rejected paper orders")
        st.dataframe(pd.DataFrame([event["payload"] for event in rejected_events]),
                     use_container_width=True, hide_index=True)
    st.subheader("Research signal journal")
    signal_events = store.events("signal", limit=200)
    if signal_events:
        st.dataframe(pd.DataFrame([event["payload"] for event in signal_events]), use_container_width=True, hide_index=True)

with tabs[3]:
    st.subheader("Risk controls")
    cols = st.columns(3)
    cols[0].metric("Daily realized", f" {risk.state.daily_realized:,.2f}", f"Limit  {risk.limits.max_daily_loss:,.0f}")
    cols[1].metric("Max strategy loss", f" {risk.limits.max_strategy_loss:,.0f}")
    cols[2].metric("Open positions", f"{len(paper.positions)}/{risk.limits.max_open_positions}")
    st.subheader("Realized P&L by strategy")
    if risk.state.strategy_realized:
        st.dataframe(pd.DataFrame([{"strategy_id": key, "realized_pnl": value}
                                   for key, value in risk.state.strategy_realized.items()]),
                     use_container_width=True, hide_index=True)
    else:
        st.caption("No realized paper P&L recorded today.")
    st.write({"max_position_quantity": risk.limits.max_position_quantity,
              "max_orders_per_day": risk.limits.max_orders_per_day,
              "max_tick_age_seconds": risk.limits.max_tick_age_seconds,
              "kill_switch": risk.state.kill_switch})
    st.warning("All order flow is simulated. No Kite order-placement command is exposed by this app.")
