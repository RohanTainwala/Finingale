"""Matches items to positions and decides how important each one is."""
from __future__ import annotations

import datetime as dt
import json
import re

from .positions import Position, clean_name
from .sources import EXCHANGES, Item, IST

# ---------------------------------------------------------------- matching
class Matcher:
    """Exchange filings carry the NSE symbol, so they match exactly.
    News headlines are matched on company names and the team's aliases."""

    def __init__(self, positions: list[Position]):
        self.by_symbol = {p.symbol: p for p in positions}
        self.patterns: list[tuple[re.Pattern, str]] = []
        for p in positions:
            # Symbols and short all-caps aliases (ITC, RIL) match case-sensitively;
            # company names and longer aliases match in any case.
            exact = {p.symbol} | {a for a in p.aliases if a.isupper() and len(a) <= 5}
            loose = {clean_name(p.company)} | {a for a in p.aliases if a not in exact}
            for n, flags in [(n, 0) for n in exact] + [(n, re.I) for n in loose]:
                n = n.strip()
                if len(n) < 3:
                    continue
                self.patterns.append((re.compile(rf"(?<![\w&]){re.escape(n)}(?![\w&])", flags), p.symbol))

    def match(self, item: Item) -> list[str]:
        if item.symbol and item.source in EXCHANGES:
            return [item.symbol] if item.symbol in self.by_symbol else []
        hay = f"{item.subject} {item.text}"
        # News APIs tag articles with tickers; keep the tags that are in the book.
        hits = [s for s in (item.symbol or "").split(",") if s in self.by_symbol]
        for pat, sym in self.patterns:
            if sym not in hits and pat.search(hay):
                hits.append(sym)
        return hits


# ---------------------------------------------------------------- importance
# (pattern, level, label). First match wins; LOW rules are checked first so
# routine compliance filings never trigger alerts.
LOW_RULES = [
    (r"newspaper (publication|advertisement)", "Newspaper notice"),
    (r"trading window", "Trading window"),
    (r"74\s*\(5\)", "Reg 74(5) certificate"),
    (r"(loss|duplicate|issue) of (share )?certificate", "Share certificate"),
    (r"compliance certificate|certificate under reg", "Compliance certificate"),
    (r"closure of (register|book)", "Record-keeping"),
    (r"change in (registered office|rta|registrar)", "Admin change"),
]
HIGH_RULES = [
    (r"financial results?|quarterly results?|\bresults for\b|unaudited|audited", "Results"),
    (r"outcome of (the )?board meeting", "Board outcome"),
    (r"\bdividend\b", "Dividend"),
    (r"\bbonus\b", "Bonus issue"),
    (r"(stock |sub-?division|\bsplit\b)", "Split"),
    (r"buy-?back", "Buyback"),
    (r"rights issue|\bqip\b|preferential issue|fund ?rais|raising of funds", "Fund raise"),
    (r"acquisition|acquire|merger|amalgamation|demerger|scheme of arrangement|takeover", "M&A"),
    (r"order (win|received|inflow)|bags? .*order|award of (contract|order)|letter of award", "Order win"),
    (r"credit rating|rating (upgrade|downgrade|action)|downgrad|upgrad", "Rating"),
    (r"resign\w*.*\b(ceo|cfo|md|managing director|auditor|chairman|company secretary)\b|"
     r"\b(ceo|cfo|auditor)\b.*resign", "Key resignation"),
    (r"\bfraud\b|\bdefault\b|insolvency|\bnclt\b|\bibc\b|winding up", "Default / insolvency"),
    (r"penalty|show cause|sebi order|\braid\b|search and seizure|enforcement directorate|litigation|"
     r"adjudication order|settlement order|interim order|confirmatory order|\bdebar|restrain", "Regulatory / legal"),
    (r"pledge|encumbrance", "Pledge"),
    (r"block deal|bulk deal", "Block / bulk deal"),
    (r"ban period|f&o ban|securities in ban", "F&O ban"),
    (r"guidance|profit warning|plant (shut|fire)|strike|force majeure", "Material update"),
]
MEDIUM_RULES = [
    (r"board meeting", "Board meeting"),
    (r"analyst|investor (meet|presentation|call)|con\.? ?call|earnings call", "Investor meet"),
    (r"press release|media release", "Press release"),
    (r"allotment", "Allotment"),
    (r"(annual )?general meeting|\begm\b|\bagm\b|postal ballot", "Shareholder meeting"),
    (r"insider|reg(ulation)? 7\(2\)|pit", "Insider trade"),
    (r"record date|ex-?date", "Corporate action"),
]
CATEGORY_DEFAULT = {
    "results": ("high", "Results"),
    "stake_change": ("high", "Stake change (SAST 29)"),
    "pledge": ("high", "Pledge"),
    "board_meeting": ("medium", "Board meeting"),
    "corporate_action": ("medium", "Corporate action"),
    "insider": ("medium", "Insider trade"),
    "circular": ("medium", "Exchange circular"),
    "news": ("medium", "News"),
    "announcement": ("medium", "Announcement"),
}

LEVEL_RANK = {"low": 0, "medium": 1, "high": 2}


def classify(item: Item) -> tuple[str, str]:
    hay = f"{item.subject} {item.text}".lower()
    if item.source in EXCHANGES:
        for pat, label in LOW_RULES:
            if re.search(pat, hay):
                return "low", label
    for pat, label in HIGH_RULES:
        if re.search(pat, hay):
            # A board meeting *intimation* about results is an upcoming event, not news yet.
            if item.category == "board_meeting" and label in ("Results", "Dividend", "Fund raise"):
                return "medium", f"Board meeting: {label.lower()}"
            return "high", label
    for pat, label in MEDIUM_RULES:
        if re.search(pat, hay):
            return "medium", label
    return CATEGORY_DEFAULT.get(item.category, ("medium", "Update"))


# ---------------------------------------------------------------- dates of upcoming events
MONTHS = "jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec"
DATE_RES = [
    (re.compile(rf"\b(\d{{1,2}})[-/ ]({MONTHS})[a-z]*[-/ ,]+(\d{{4}})\b", re.I), "dmy_text"),
    (re.compile(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})\b"), "dmy_num"),
]


def event_date(item: Item) -> dt.date | None:
    """For board meetings and corporate actions: the date the event happens
    (the first date in the text that is after the filing date)."""
    if item.category not in ("board_meeting", "corporate_action"):
        return None
    filed = item.published.astimezone(IST).date()
    for rx, kind in DATE_RES:
        for m in rx.finditer(item.text):
            try:
                if kind == "dmy_text":
                    d = dt.datetime.strptime(f"{m.group(1)} {m.group(2)[:3]} {m.group(3)}", "%d %b %Y").date()
                else:
                    d = dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
            except ValueError:
                continue
            if d >= filed:
                return d
    return None


# ---------------------------------------------------------------- market & sector news
def _kw_patterns(words):
    pats = []
    for w in words:
        w = str(w).strip()
        if len(w) < 2:
            continue
        flags = 0 if (w.isupper() and len(w) <= 5) else re.I
        pats.append(re.compile(rf"(?<![\w&]){re.escape(w)}(?![\w&])", flags))
    return pats


class Topics:
    """Tags news that isn't about one of your stocks but matters to the book:
    market-wide news (RBI, FII flows, rupee...) and news on each book's sector."""

    def __init__(self, cfg: dict, books: set[str]):
        m = cfg.get("market_news", {}) or {}
        self.market = _kw_patterns(m.get("keywords", [])) if m.get("enabled", True) else []
        self.sectors = {b: _kw_patterns(k) for b, k in (cfg.get("sectors") or {}).items() if b in books}

    def tag(self, item: Item) -> list[str]:
        if item.source in EXCHANGES or item.category == "regulator":
            return []  # SEBI orders are matched to holdings only, never tagged as market news
        hay = f"{item.subject} {item.text}"
        tags = [f"@SECTOR:{b}" for b, pats in self.sectors.items() if any(p.search(hay) for p in pats)]
        if any(p.search(hay) for p in self.market):
            tags.append("@MARKET")
        return tags


# ---------------------------------------------------------------- de-duplication
STOP = set("a an the of to in on for and or as at by with from is are was were be has have its it "
           "after over amid ahead says said shares stock stocks share price sample".split())


def _tokens(title: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", title.lower()) if w not in STOP and len(w) > 1}


def cluster(rows: list) -> list[tuple[object, list]]:
    """Groups near-identical stories (same tags, similar headline, within 12h).
    Returns [(first_row, [duplicate rows...])], preserving input order."""
    out: list[tuple[object, list, set, set, dt.datetime]] = []
    for r in rows:
        toks = _tokens(r["subject"])
        tags = set(json.loads(r["symbols"]))
        t = dt.datetime.fromisoformat(r["published"])
        for c in out:
            if (c[3] & tags and toks and c[2]
                    and len(toks & c[2]) / len(toks | c[2]) >= 0.5 and abs((t - c[4]).total_seconds()) < 43200):
                c[1].append(r)
                break
        else:
            out.append((r, [], toks, tags, t))
    return [(c[0], c[1]) for c in out]


def drop_cross_listed(rows: list) -> list:
    """Most companies file the same document on NSE and BSE. Keep the NSE copy
    and drop a BSE filing for the same stock with a similar subject within 12 hours,
    or the same type of filing for the same stock on the same day."""
    nse = [r for r in rows if r["source"] == "nse" and r["symbol"]]
    out = []
    for r in rows:
        if r["source"] == "bse":
            t = dt.datetime.fromisoformat(r["published"])
            toks = _tokens(r["subject"])
            dup = False
            for n in nse:
                if n["symbol"] != r["symbol"]:
                    continue
                tn = dt.datetime.fromisoformat(n["published"])
                if abs((t - tn).total_seconds()) > 43200:
                    continue
                nt = _tokens(n["subject"])
                if (toks and nt and len(toks & nt) / len(toks | nt) >= 0.4) or (
                        n["category"] == r["category"] != "announcement" and tn.date() == t.date()):
                    dup = True
                    break
                if r["event_date"] and r["event_date"] == n["event_date"]:
                    dup = True
                    break
            if dup:
                continue
        out.append(r)
    return out
