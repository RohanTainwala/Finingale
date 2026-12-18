"""NSE's free daily desk lists: securities in the F&O ban period, and the
previous session's bulk and block deals. Whole-market files: no holdings are
sent anywhere; matching to accounts happens in memory."""
from __future__ import annotations

import csv
import io
import re

from .rules import _date

DEFAULT = {
    "fo_ban": "https://nsearchives.nseindia.com/content/fo/fo_secban.csv",
    "bulk_deals": "https://nsearchives.nseindia.com/content/equities/bulk.csv",
    "block_deals": "https://nsearchives.nseindia.com/content/equities/block.csv",
}


def parse_ban(raw: bytes) -> tuple[set[str], str]:
    """'Securities in Ban For Trade Date 18-DEC-2026:' then '1,SYMBOL' lines."""
    text = raw.decode("utf-8-sig", "replace")
    day = _date(text.splitlines()[0] if text.strip() else "")
    syms = set()
    for line in text.splitlines()[1:]:
        parts = [p.strip().strip('"') for p in line.split(",")]
        if len(parts) >= 2 and parts[0].isdigit() and re.fullmatch(r"[A-Z0-9&\-]{1,20}", parts[1]):
            syms.add(parts[1])
    return syms, (f"{day:%d %b %Y}" if day else "")


def _col(keys, *words):
    for k in keys:
        if all(w in k for w in words):
            return k
    return None


def parse_deals(raw: bytes, kind: str) -> list[dict]:
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig", "replace"))))
    if not rows:
        return []
    keys = {k: re.sub(r"\s+", " ", (k or "").strip().lower()) for k in rows[0].keys()}
    norm = [{keys[k]: (v or "").strip() for k, v in r.items() if k in keys} for r in rows]
    ks = list(keys.values())
    c_sym, c_client = _col(ks, "symbol"), _col(ks, "client")
    c_side, c_qty = _col(ks, "buy") or _col(ks, "sell"), _col(ks, "quantity")
    c_px, c_date = _col(ks, "price"), _col(ks, "date")
    if not c_sym:
        return []
    out = []
    for r in norm:
        sym = r.get(c_sym, "").upper()
        if not sym:
            continue
        try:
            qty = int(float(r.get(c_qty, "0").replace(",", "")))
        except ValueError:
            qty = 0
        try:
            px = float(r.get(c_px, "").replace(",", ""))
        except ValueError:
            px = None
        side = r.get(c_side, "").upper()
        out.append({"kind": kind, "symbol": sym, "client": r.get(c_client, ""), "qty": qty, "price": px,
                    "side": "Buy" if side.startswith("B") else "Sell" if side.startswith("S") else side.title(),
                    "date": r.get(c_date, ""), "value_cr": round(qty * px / 1e7, 2) if px and qty else None})
    return out


def fetch(fetcher, cfg: dict) -> dict:
    urls = {**DEFAULT, **((cfg.get("desk_lists") or {}).get("urls") or {})}
    out = {"ban": set(), "ban_date": "", "deals": [], "health": {}}
    if (cfg.get("desk_lists") or {}).get("enabled", True) is False:
        return out
    for name, url in urls.items():
        try:
            raw = fetcher.get(url, name)
            if name == "fo_ban":
                out["ban"], out["ban_date"] = parse_ban(raw)
                out["health"][name] = f"ok ({len(out['ban'])})"
            else:
                d = parse_deals(raw, "Bulk" if name.startswith("bulk") else "Block")
                out["deals"] += d
                out["health"][name] = f"ok ({len(d)})"
        except Exception as e:
            out["health"][name] = f"failed: {type(e).__name__}"
    return out
