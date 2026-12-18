"""NSE's public data API (the JSON behind nseindia.com pages):

  - surveillance lists (ASM and GSM): stocks under extra trading restrictions
  - the forward corporate-actions calendar: ex-dates announced weeks ahead
  - FII and DII net buying for the last session

Each result is checked against the shape it should have; anything unexpected
is skipped, so a change at NSE can only remove these extras, never put wrong
data in a report. Whole-market requests: no holdings are sent."""
from __future__ import annotations

import datetime as dt
import json
import re

from .sources import IST, Item, _id

URLS = {
    "asm": "https://www.nseindia.com/api/reportASM",
    "gsm": "https://www.nseindia.com/api/reportGSM",
    "corp_actions": "https://www.nseindia.com/api/corporates-corporateActions?index=equities",
    "fii_dii": "https://www.nseindia.com/api/fiidiiTradeReact",
}
HEADERS = {"Referer": "https://www.nseindia.com/", "Accept": "application/json, text/plain, */*",
           "X-Requested-With": "XMLHttpRequest"}
CAL_FEED = "NSE corporate actions calendar"
SYM = re.compile(r"^[A-Z0-9&\-]{1,20}$")


def _get(fetcher, key):
    raw = fetcher.get(URLS[key], f"nse api {key}", headers=HEADERS, timeout=20)
    if raw.lstrip()[:1] not in (b"{", b"["):
        raise ValueError("not JSON")
    return json.loads(raw)


def _symbols_with_path(node, path=()):
    """Every {symbol: ...} record in a JSON tree, with the keys leading to it."""
    if isinstance(node, dict):
        low = {str(k).lower(): v for k, v in node.items()}
        if isinstance(low.get("symbol"), str):
            yield path, low
        for k, v in node.items():
            if isinstance(v, (dict, list)):
                yield from _symbols_with_path(v, path + (str(k).lower(),))
    elif isinstance(node, list):
        for v in node:
            yield from _symbols_with_path(v, path)


def parse_surveillance(data, kind: str) -> dict[str, str]:
    """{SYMBOL: 'ASM long-term stage 2'}. Rejected if the list looks implausible."""
    out = {}
    for path, rec in _symbols_with_path(data):
        sym = rec["symbol"].strip().upper()
        if not SYM.match(sym):
            continue
        term = next(("long-term" if "long" in p else "short-term" for p in path if "long" in p or "short" in p), "")
        stage = next((str(v).strip() for k, v in rec.items() if "stage" in k and str(v).strip()), "")
        stage = re.sub(r"(?i)^stage\s*", "", stage)
        if not re.fullmatch(r"[0-9IVX]{1,4}", stage or "-"):
            stage = ""
        out[sym] = kind.upper() + (f" {term}" if term else "") + (f", stage {stage}" if stage else "")
    if not 1 <= len(out) <= 1500:
        raise ValueError(f"implausible {kind} list ({len(out)} stocks)")
    return out


def parse_corp_actions(data, now: dt.datetime) -> list[Item]:
    """Forward calendar -> items that the calendar and record-date rules understand."""
    if not isinstance(data, list):
        raise ValueError("unexpected corporate actions response")
    out = []
    for r in data:
        if not isinstance(r, dict):
            continue
        low = {str(k).lower(): v for k, v in r.items()}
        sym = str(low.get("symbol") or "").strip().upper()
        subj = str(low.get("subject") or "").strip()
        ex, rec = str(low.get("exdate") or "").strip(), str(low.get("recdate") or "").strip()
        if str(low.get("series") or "EQ").strip().upper() not in ("EQ", "BE") or not (SYM.match(sym) and subj and (ex or rec)):
            continue
        if ex in ("-", "") and rec in ("-", ""):
            continue
        text = subj + (f". Ex-date {ex}" if ex not in ("", "-") else "") + (f". Record date {rec}" if rec not in ("", "-") else "") + "."
        out.append(Item(id=_id("nsecal", sym, subj, ex, rec), source="nse", feed=CAL_FEED, category="corporate_action",
                        symbol=sym, company=str(low.get("comp") or "").strip(), subject=subj[:240], text=text,
                        url=f"https://www.nseindia.com/get-quotes/equity?symbol={sym}", published=now))
    return out


def parse_fii_dii(data) -> dict | None:
    """{'date': '17-Dec-2026', 'fii': -1234.5, 'dii': 2345.6} in Rs crore, or None."""
    if not isinstance(data, list):
        raise ValueError("unexpected FII/DII response")
    out = {}
    for r in data:
        if not isinstance(r, dict):
            continue
        low = {str(k).lower(): v for k, v in r.items()}
        cat = str(low.get("category") or "").upper()
        try:
            net = float(str(low.get("netvalue")).replace(",", ""))
        except (TypeError, ValueError):
            continue
        key = "fii" if "FII" in cat or "FPI" in cat else "dii" if "DII" in cat else None
        if key:
            out[key] = net
            out["date"] = str(low.get("date") or "").strip()
    if "fii" not in out or "dii" not in out:
        raise ValueError("FII/DII figures missing")
    return out


def fetch(fetcher, cfg: dict, now: dt.datetime) -> dict:
    """All extras in one go. Each part fails on its own without affecting the others."""
    res = {"surveillance": {}, "calendar": [], "flows": None, "health": {}}
    if (cfg.get("nse_api") or {}).get("enabled", True) is False:
        return res
    for kind in ("asm", "gsm"):
        try:
            got = parse_surveillance(_get(fetcher, kind), kind)
            for s, lab in got.items():
                res["surveillance"].setdefault(s, lab)
            res["health"][kind] = f"ok ({len(got)})"
        except Exception as e:
            res["health"][kind] = f"failed: {type(e).__name__}"
    try:
        res["calendar"] = parse_corp_actions(_get(fetcher, "corp_actions"), now)
        res["health"]["corp_actions"] = f"ok ({len(res['calendar'])})"
    except Exception as e:
        res["health"]["corp_actions"] = f"failed: {type(e).__name__}"
    try:
        res["flows"] = parse_fii_dii(_get(fetcher, "fii_dii"))
        res["health"]["fii_dii"] = "ok"
    except Exception as e:
        res["health"]["fii_dii"] = f"failed: {type(e).__name__}"
    return res
