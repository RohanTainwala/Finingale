"""Price context and company size for each holding, reusing the Finingale
daily scanner's code (desk/vendor/scan.py) and its AMFI company list.

    price_context(["HDFCBANK", "NYKAA"]) -> {"HDFCBANK": {...}, ...}
    amfi_list() -> {"HDFCBANK": {"name", "isin", "bse", "mcap_cr", "rank", "size"}, ...}

Prices are Yahoo Finance daily closes (unofficial, as on the scanner page).
The setup rules are the scanner's own find_setups, on the same 63-day window.
"""
from __future__ import annotations

import csv
import datetime as dt
import importlib.util
import io
import json
import os
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
# The scanner keeps this list in the public Finingale repository (tools/ is not
# served on finingale.com itself), so read it straight from GitHub.
AMFI_URL = "https://raw.githubusercontent.com/RohanTainwala/Finingale/main/tools/scanner/amfi-mcap.csv"
WINDOW = 63  # same as the scanner
SETUP_NAMES = {
    "breakout_20d": "20-day breakout",
    "bull_flag": "Bull flag",
    "reclaim_ma20": "Reclaimed 20-day average",
    "oversold": "Oversold (RSI below 30)",
    "oversold_bounce": "Oversold bounce",
}


def _scan():
    spec = importlib.util.spec_from_file_location("finingale_scan", os.path.join(HERE, "vendor", "scan.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- AMFI company list
def parse_amfi(text: str) -> dict[str, dict]:
    """AMFI CSV (period,isin,name,bse,nse,mcap_cr) -> by NSE symbol, ranked by size.
    SEBI's categories: ranks 1-100 large cap, 101-250 mid cap, the rest small cap."""
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows:
        return {}
    latest = max(r["period"] for r in rows)
    rows = [r for r in rows if r["period"] == latest]

    def mc(r):
        try:
            return float(r["mcap_cr"])
        except (TypeError, ValueError):
            return 0.0
    rows.sort(key=mc, reverse=True)
    out = {}
    for i, r in enumerate(rows, start=1):
        size = "Large cap" if i <= 100 else "Mid cap" if i <= 250 else "Small cap"
        rec = {"name": r["name"].rstrip("."), "isin": r["isin"], "bse": r.get("bse", ""), "nse": r.get("nse", ""),
               "mcap_cr": mc(r), "rank": i, "size": size, "period": latest}
        if r.get("nse"):
            out[r["nse"].upper()] = rec
    return out


def amfi_list(fixture_dir: str | None = None, cache_path: str | None = None) -> dict[str, dict]:
    """Downloads the list the scanner publishes on finingale.com (falls back to a cached copy)."""
    text = ""
    if fixture_dir:
        p = os.path.join(fixture_dir, "amfi-mcap.csv")
        text = open(p, encoding="utf-8").read() if os.path.exists(p) else ""
    else:
        try:
            req = urllib.request.Request(AMFI_URL, headers={"User-Agent": "FiningaleBriefs/1.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                text = r.read().decode("utf-8", "replace")
            if cache_path and text.startswith("period"):
                open(cache_path, "w", encoding="utf-8").write(text)
        except Exception as e:
            print(f"  AMFI list download failed ({e}); using cached copy if any")
            if cache_path and os.path.exists(cache_path):
                text = open(cache_path, encoding="utf-8").read()
    return parse_amfi(text) if text.startswith("period") else {}


def master_from_amfi(amfi: dict[str, dict]) -> dict[str, dict]:
    """The same shape as NSE's company list, for when NSE's file can't be reached."""
    return {sym: {"name": v["name"], "isin": v["isin"]} for sym, v in amfi.items()}


# ---------------------------------------------------------------- prices
def _context(closes: list[float], scan, as_of: str) -> dict | None:
    closes = [float(c) for c in closes if c is not None]
    if len(closes) < 30:
        return None
    last = closes[-1]
    win = closes[-WINDOW:]
    tags, nums = scan.find_setups(win)
    lo20, hi20 = min(closes[-20:]), max(closes[-20:])
    m1 = closes[-22] if len(closes) >= 22 else closes[0]
    return {
        "close": round(last, 2),
        "d1_pct": round((last / closes[-2] - 1) * 100, 2),
        "m1_pct": round((last / m1 - 1) * 100, 2),
        "lo20": round(lo20, 2), "hi20": round(hi20, 2),
        "pos20": round((last - lo20) / (hi20 - lo20), 3) if hi20 > lo20 else 0.5,
        "rsi": round(nums["rsi"], 1) if nums.get("rsi") is not None else None,
        "setups": [SETUP_NAMES.get(t, t) for t in tags],
        "spark": [round(c, 2) for c in closes[-WINDOW:]],  # about 3 months, for the small chart
        "as_of": as_of,
    }


def price_context(symbols: list[str], fixture_dir: str | None = None) -> dict[str, dict]:
    """Daily closes for each NSE symbol (Yahoo .NS), with the scanner's setup rules applied."""
    if not symbols:
        return {}
    scan = _scan()
    if fixture_dir:
        p = os.path.join(fixture_dir, "prices.json")
        if not os.path.exists(p):
            return {}
        raw = json.load(open(p))
        return {s: c for s in symbols if s in raw and (c := _context(raw[s]["closes"], scan, raw[s].get("as_of", "")))}
    out = {}
    yahoo = [f"{s}.NS" for s in symbols]
    for k in range(0, len(yahoo), scan.SPARK_MAX):
        batch = yahoo[k:k + scan.SPARK_MAX]
        if k:
            scan.SLEEP(1.0)
        path = "/v7/finance/spark?symbols=%s&range=6mo&interval=1d" % ",".join(
            urllib.request.quote(s, safe="") for s in batch)
        try:
            data = scan.parse_spark(scan.yahoo_get(path), {s.upper(): s for s in batch})
        except Exception as e:
            print(f"  prices: batch {k // scan.SPARK_MAX + 1} failed ({e})")
            continue
        ist = dt.timezone(dt.timedelta(hours=5, minutes=30))
        now = dt.datetime.now(ist)
        for ysym, series in data.items():
            bars = [(dt.datetime.fromtimestamp(t, ist).date(), c) for t, c in zip(series["t"], series["c"]) if c is not None]
            # During market hours the last bar is today's live price, not a close: drop it.
            if bars and bars[-1][0] == now.date() and now.time() < dt.time(15, 40):
                bars = bars[:-1]
            ctx = _context([c for _, c in bars], scan, bars[-1][0].isoformat() if bars else "")
            if ctx:
                out[ysym[:-3]] = ctx
    return out
