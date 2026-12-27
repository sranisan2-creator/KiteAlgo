"""SQLite persistence for market data and audit records."""

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from market_data.models import Candle, Tick


class SQLiteStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=15)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS ticks (
                id INTEGER PRIMARY KEY AUTOINCREMENT, instrument TEXT NOT NULL,
                event_time TEXT NOT NULL, received_at TEXT NOT NULL, last_price REAL NOT NULL,
                payload TEXT NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS ix_ticks_instrument_time ON ticks(instrument,event_time)")
            db.execute("""CREATE TABLE IF NOT EXISTS candles (
                instrument TEXT NOT NULL, interval_seconds INTEGER NOT NULL, start TEXT NOT NULL,
                open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL, close REAL NOT NULL,
                volume INTEGER NOT NULL, PRIMARY KEY(instrument,interval_seconds,start))""")
            db.execute("""CREATE TABLE IF NOT EXISTS journal (
                id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL,
                category TEXT NOT NULL, strategy_id TEXT, payload TEXT NOT NULL)""")

    def save_tick(self, tick: Tick) -> None:
        row = tick.to_dict()
        with self._connect() as db:
            db.execute("INSERT INTO ticks(instrument,event_time,received_at,last_price,payload) VALUES(?,?,?,?,?)",
                       (tick.instrument, tick.timestamp.isoformat(), tick.received_at.isoformat(),
                        tick.last_price, json.dumps(row, default=str)))

    def save_candle(self, candle: Candle) -> None:
        with self._connect() as db:
            db.execute("""INSERT OR REPLACE INTO candles
                (instrument,interval_seconds,start,open,high,low,close,volume) VALUES(?,?,?,?,?,?,?,?)""",
                       (candle.instrument, candle.interval_seconds, candle.start.isoformat(),
                        candle.open, candle.high, candle.low, candle.close, candle.volume))

    def candles(self, instrument: str, interval_seconds: int = 60, limit: int = 1000) -> list[dict]:
        with self._connect() as db:
            rows = db.execute("""SELECT * FROM candles WHERE instrument=? AND interval_seconds=?
                ORDER BY start DESC LIMIT ?""", (instrument, interval_seconds, limit)).fetchall()
        return [dict(row) for row in reversed(rows)]

    def latest_ticks(self, limit: int = 100) -> list[dict]:
        with self._connect() as db:
            rows = db.execute("SELECT payload FROM ticks ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [json.loads(row["payload"]) for row in reversed(rows)]

    def save_event(self, category: str, payload: dict[str, Any], strategy_id: str | None = None) -> None:
        with self._connect() as db:
            db.execute("INSERT INTO journal(created_at,category,strategy_id,payload) VALUES(?,?,?,?)",
                       (datetime.now(timezone.utc).isoformat(), category, strategy_id,
                        json.dumps(payload, default=str)))

    def events(self, category: str | None = None, limit: int = 500) -> list[dict]:
        sql = "SELECT * FROM journal"
        params: tuple = ()
        if category:
            sql += " WHERE category=?"
            params = (category,)
        sql += " ORDER BY id DESC LIMIT ?"
        params += (limit,)
        with self._connect() as db:
            rows = db.execute(sql, params).fetchall()
        return [{**dict(row), "payload": json.loads(row["payload"])} for row in rows]
