"""Keeps every item seen in a small local SQLite database, so nothing is
alerted twice and the dashboard can show history."""
from __future__ import annotations

import datetime as dt
import json
import sqlite3

from .sources import Item

UTC = dt.timezone.utc


def _u(t: dt.datetime) -> str:
    """All times are stored in UTC so they sort and compare correctly."""
    return t.astimezone(UTC).isoformat()

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
  id TEXT PRIMARY KEY, seen_at TEXT, published TEXT, source TEXT, feed TEXT,
  category TEXT, symbol TEXT, company TEXT, subject TEXT, text TEXT, url TEXT,
  level TEXT, label TEXT, symbols TEXT, event_date TEXT, summary TEXT,
  alerted INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_pub ON items(published);
CREATE TABLE IF NOT EXISTS state (k TEXT PRIMARY KEY, v TEXT);
"""


class Store:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def add(self, item: Item, level: str, label: str, symbols: list[str],
            event_date: dt.date | None, now: dt.datetime) -> bool:
        cur = self.db.execute(
            "INSERT OR IGNORE INTO items (id, seen_at, published, source, feed, category, symbol,"
            " company, subject, text, url, level, label, symbols, event_date)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (item.id, _u(now), _u(item.published), item.source, item.feed,
             item.category, item.symbol, item.company, item.subject, item.text, item.url,
             level, label, json.dumps(symbols), event_date.isoformat() if event_date else None))
        return cur.rowcount == 1

    def rematch(self, symbols_for) -> None:
        """When the positions sheet changes, re-match stored news to the new book."""
        rows = self.db.execute("SELECT id, symbol, subject, text, source FROM items").fetchall()
        for r in rows:
            self.db.execute("UPDATE items SET symbols=? WHERE id=?", (json.dumps(symbols_for(r)), r["id"]))

    def recent(self, since: dt.datetime) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM items WHERE published >= ? AND symbols != '[]'"
                               " ORDER BY published DESC", (_u(since),)).fetchall()

    def upcoming(self, today: dt.date, days: int = 14) -> list[sqlite3.Row]:
        end = (today + dt.timedelta(days=days)).isoformat()
        return self.db.execute("SELECT * FROM items WHERE event_date BETWEEN ? AND ? AND symbols != '[]'"
                               " ORDER BY event_date", (today.isoformat(), end)).fetchall()

    def unalerted(self, levels: list[str]) -> list[sqlite3.Row]:
        q = ",".join("?" * len(levels))
        return self.db.execute(f"SELECT * FROM items WHERE alerted=0 AND symbols != '[]' AND level IN ({q})"
                               " ORDER BY published", levels).fetchall()

    def mark_alerted(self, ids: list[str]) -> None:
        self.db.executemany("UPDATE items SET alerted=1 WHERE id=?", [(i,) for i in ids])

    def needs_summary(self, limit: int) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM items WHERE level='high' AND summary IS NULL AND source IN ('nse','bse')"
                               " AND symbols != '[]' ORDER BY published DESC LIMIT ?", (limit,)).fetchall()

    def set_summary(self, item_id: str, summary: str) -> None:
        self.db.execute("UPDATE items SET summary=? WHERE id=?", (summary, item_id))

    def get_state(self, k: str, default: str = "") -> str:
        r = self.db.execute("SELECT v FROM state WHERE k=?", (k,)).fetchone()
        return r["v"] if r else default

    def set_state(self, k: str, v: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO state (k, v) VALUES (?,?)", (k, v))

    def prune(self, before: dt.datetime) -> None:
        self.db.execute("DELETE FROM items WHERE published < ? AND (event_date IS NULL OR event_date < ?)",
                        (_u(before), before.date().isoformat()))

    def forget_matches(self) -> None:
        """Hidden-positions mode: after the reports are written, remove every
        trace of which stocks matched, so the stored data reveals no holdings."""
        self.db.execute("UPDATE items SET symbols='[]', alerted=0")
        self.db.execute("DELETE FROM state WHERE k LIKE 'positions_hash' OR k LIKE 'last_daily_%' OR k LIKE 'brief_%'")
        self.db.commit()
        self.db.execute("VACUUM")

    def commit(self) -> None:
        self.db.commit()
