"""Unusual trading volume and delivery, from NSE's free daily file
(sec_bhavdata_full_DDMMYYYY.csv: every stock's traded quantity and delivery %).

Each run stores the latest file's numbers for every stock (about 2,500 rows a
day, kept 45 days) and compares each holding's last session with its previous
20 sessions. A flag needs at least 10 sessions of history, so nothing is
flagged until the history is there. Any download or format problem means no
flags, never a wrong one."""
from __future__ import annotations

import csv
import datetime as dt
import io
import json

URL = "https://nsearchives.nseindia.com/products/content/sec_bhavdata_full_{d:%d%m%Y}.csv"
SCHEMA = """CREATE TABLE IF NOT EXISTS volumes (
  date TEXT, symbol TEXT, qty INTEGER, deliv_pct REAL, PRIMARY KEY (date, symbol));"""
SERIES = {"EQ", "BE"}


def parse(raw: bytes) -> list[tuple[str, int, float | None]]:
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig", "replace"))))
    if not rows:
        return []
    out = []
    for r in rows:
        r = {(k or "").strip().upper(): (v or "").strip() for k, v in r.items()}
        if "SYMBOL" not in r or "TTL_TRD_QNTY" not in r:
            raise ValueError("unexpected bhavcopy columns")
        if r.get("SERIES") not in SERIES:
            continue
        try:
            qty = int(float(r["TTL_TRD_QNTY"].replace(",", "")))
        except ValueError:
            continue
        try:
            dp = float(r.get("DELIV_PER", ""))
        except ValueError:
            dp = None
        out.append((r["SYMBOL"].upper(), qty, dp))
    return out


def update(store, fetcher, now: dt.datetime, max_fetch: int = 25) -> str:
    """Downloads missing sessions (up to the last 25 weekdays before today).
    Holidays (404) are remembered so they are not tried again. Returns a status."""
    db = store.db
    db.executescript(SCHEMA)
    have = {r[0] for r in db.execute("SELECT DISTINCT date FROM volumes")}
    missing = set(json.loads(store.get_state("vol_missing", "[]") or "[]"))
    want, d = [], now.date() - dt.timedelta(days=1)
    while len(want) < 25:
        if d.weekday() < 5:
            want.append(d)
        d -= dt.timedelta(days=1)
    todo = [x for x in want if x.isoformat() not in have and x.isoformat() not in missing][:max_fetch]
    got, errors = 0, 0
    for day in todo:  # newest first
        try:
            raw = fetcher.get(URL.format(d=day), f"bhavcopy {day:%Y%m%d}", timeout=15)
            rows = parse(raw)
            if not rows:
                raise ValueError("empty")
            db.executemany("INSERT OR REPLACE INTO volumes VALUES (?,?,?,?)",
                           [(day.isoformat(), s, q, p) for s, q, p in rows])
            got += 1
            errors = 0
        except Exception as e:
            if "404" in str(e):
                missing.add(day.isoformat())   # market holiday: no file
                continue
            errors += 1
            if errors >= 3:
                break
    keep = (now.date() - dt.timedelta(days=45)).isoformat()
    db.execute("DELETE FROM volumes WHERE date < ?", (keep,))
    store.set_state("vol_missing", json.dumps(sorted(m for m in missing if m >= keep)))
    n = db.execute("SELECT COUNT(DISTINCT date) FROM volumes").fetchone()[0]
    return f"ok ({got} new, {n} sessions)" if got or n else "failed: no sessions"


def stats(store, symbols, ratio_flag: float = 2.5) -> dict[str, dict]:
    """Per holding: last session's quantity and delivery % against the previous
    20 sessions' averages, plus plain-English flags."""
    db = store.db
    db.executescript(SCHEMA)
    out = {}
    for s in symbols:
        rows = db.execute("SELECT date, qty, deliv_pct FROM volumes WHERE symbol=? ORDER BY date DESC LIMIT 21",
                          (s,)).fetchall()
        if len(rows) < 11:
            continue
        last, prev = rows[0], rows[1:]
        avg = sum(r[1] for r in prev) / len(prev)
        dps = [r[2] for r in prev if r[2] is not None]
        davg = sum(dps) / len(dps) if dps else None
        rec = {"date": last[0], "qty": last[1], "avg": avg, "ratio": (last[1] / avg) if avg else None,
               "deliv": last[2], "deliv_avg": davg, "sessions": len(prev), "flags": []}
        if rec["ratio"] and rec["ratio"] >= ratio_flag:
            rec["flags"].append(f"Volume {rec['ratio']:.1f}x its 20-day average")
        if last[2] is not None and davg is not None and last[2] >= 60 and last[2] - davg >= 20:
            rec["flags"].append(f"Delivery {last[2]:.0f}% against a {davg:.0f}% average")
        out[s] = rec
    return out
