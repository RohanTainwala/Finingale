"""Downloads and parses the public feeds. Every request here is for a
whole-market feed; in private mode no stock name ever leaves your machine."""
from __future__ import annotations

import datetime as dt
import email.utils
import hashlib
import os
import re
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from zoneinfo import ZoneInfo

import requests

IST = ZoneInfo("Asia/Kolkata")
EXCHANGES = ("nse", "bse")   # filings that carry the company's NSE symbol
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) FiningaleDeskMonitor/1.0",
    "Accept": "application/rss+xml, application/xml, text/xml, text/csv, */*",
    "Accept-Language": "en-IN,en;q=0.9",
}


@dataclass
class Item:
    id: str
    source: str            # nse | press | google
    feed: str
    category: str
    symbol: str            # set for exchange filings; "" for press until matched
    company: str
    subject: str
    text: str
    url: str
    published: dt.datetime


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


class Fetcher:
    """Fetches URLs, or reads saved copies from a folder in fixture mode."""

    def __init__(self, fixture_dir: str | None = None):
        self.fixture_dir = fixture_dir
        self.session = requests.Session()
        self.session.headers.update(HEADERS)

    def get(self, url: str, name: str, headers: dict | None = None, timeout: float = 25) -> bytes:
        if self.fixture_dir:
            for ext in (".xml", ".csv", ".json"):
                p = os.path.join(self.fixture_dir, slug(name) + ext)
                if os.path.exists(p):
                    return open(p, "rb").read()
            raise FileNotFoundError(f"no fixture for {name}")
        if "nseindia.com" in url and not getattr(self, "_nse_warm", False):
            # NSE serves files more reliably once a session cookie is set.
            try:
                self.session.get("https://www.nseindia.com", timeout=15)
            except requests.RequestException:
                pass
            self._nse_warm = True
        r = self.session.get(url, timeout=timeout, headers=headers or {})
        r.raise_for_status()
        return r.content


def _parse_date(s: str) -> dt.datetime:
    s = (s or "").strip()
    for fmt in ("%d-%b-%Y %H:%M:%S", "%d-%b-%Y %H:%M", "%d-%b-%Y"):
        try:
            return dt.datetime.strptime(s, fmt).replace(tzinfo=IST)
        except ValueError:
            pass
    try:
        d = email.utils.parsedate_to_datetime(s)
        return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
    except (TypeError, ValueError):
        return dt.datetime.now(IST)


def _id(*parts: str) -> str:
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:16]


def _strip_html(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or "")).strip()


SYMBOL_PREFIX = re.compile(r"^\s*([A-Z0-9][A-Z0-9&\-]{0,19})\s*:\s*(.*)$", re.S)


def parse_nse(raw: bytes, feed: dict) -> list[Item]:
    """NSE RSS: <title> = company, <description> = 'SYMBOL : text'."""
    root = ET.fromstring(raw)
    out = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        desc = _strip_html(it.findtext("description") or "")
        link = (it.findtext("link") or "").strip()
        pub = _parse_date(it.findtext("pubDate") or "")
        sym, body = "", desc
        m = SYMBOL_PREFIX.match(desc)
        if m:
            sym, body = m.group(1), m.group(2).strip()
        subject = body
        sm = re.search(r"\bsubject\s*[:\-]\s*(.+)$", body, re.I)
        if sm:
            subject = sm.group(1).strip()
        subject = re.sub(r"^.*?has (informed|submitted to) the Exchange\s*(regarding|about|that)?\s*", "",
                         subject, flags=re.I) or subject
        subject = (subject[:1].upper() + subject[1:])[:240]
        if feed.get("source") == "nse_circular":
            sym = ""  # market-wide circular: match on the stocks it names, e.g. F&O ban lists
            link = link or "https://www.nseindia.com/resources/exchange-communication-circulars"
        elif not link and sym:
            link = f"https://www.nseindia.com/get-quotes/equity?symbol={urllib.parse.quote(sym)}"
        out.append(Item(id=_id(feed["name"], title, desc, pub.isoformat()), source="nse",
                        feed=feed["name"], category=feed["category"], symbol=sym,
                        company=title, subject=subject, text=body, url=link, published=pub))
    return out


def parse_press(raw: bytes, feed: dict) -> list[Item]:
    import feedparser
    parsed = feedparser.parse(raw)
    out = []
    for e in parsed.entries:
        pub = None
        for k in ("published_parsed", "updated_parsed"):
            if getattr(e, k, None):
                pub = dt.datetime(*getattr(e, k)[:6], tzinfo=dt.timezone.utc)
                break
        pub = pub or dt.datetime.now(dt.timezone.utc)
        title = _strip_html(getattr(e, "title", ""))
        summary = _strip_html(getattr(e, "summary", ""))[:400]
        out.append(Item(id=_id(feed["name"], title, getattr(e, "link", "")), source="press",
                        feed=feed["name"], category=feed.get("category", "news"), symbol="", company="",
                        subject=title, text=summary, url=getattr(e, "link", ""), published=pub))
    return out


BSE_API = ("https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w?pageno={page}&strCat=-1"
           "&strPrevDate={d}&strScrip=&strSearch=P&strToDate={d}&strType=C&subcategory=-1")
BSE_HEADERS = {"Referer": "https://www.bseindia.com/", "Origin": "https://www.bseindia.com",
               "Accept": "application/json, text/plain, */*"}
BSE_ATTACH = "https://www.bseindia.com/xml-data/corpfiling/AttachLive/"
BSE_CATEGORY = [("board meeting", "board_meeting"), ("result", "results"), ("corp. action", "corporate_action"),
                ("corporate action", "corporate_action"), ("insider", "insider")]


BSE_SCRIPS = ("https://api.bseindia.com/BseIndiaAPI/api/ListofScripData/w?Group=&Scripcode=&industry="
              "&segment=Equity&status=Active")
BSE_SLUG = re.compile(r"/stock-share-price/[^/]+/([^/]+)/(\d{5,6})/?", re.I)


def bse_code_map(fetcher: Fetcher, nse_master: dict[str, dict], cache_path: str | None = None) -> dict[str, str]:
    """BSE scrip code -> NSE symbol, matched exactly on ISIN (BSE's company list
    against NSE's). Cached for a week; returns {} if BSE's list can't be read."""
    import json as _json
    import time as _time
    rows = None
    if cache_path and os.path.exists(cache_path) and _time.time() - os.path.getmtime(cache_path) < 7 * 86400:
        try:
            rows = _json.load(open(cache_path))
        except ValueError:
            rows = None
    if rows is None:
        try:
            rows = _json.loads(fetcher.get(BSE_SCRIPS, "bse scrips", headers=BSE_HEADERS, timeout=30))
            if isinstance(rows, dict):
                rows = rows.get("Table") or []
            if cache_path and isinstance(rows, list) and len(rows) > 500:
                _json.dump(rows, open(cache_path, "w"))
        except Exception:
            rows = []
    by_isin = {str(v.get("isin") or "").strip().upper(): sym for sym, v in nse_master.items() if v.get("isin")}
    out = {}
    for r in rows if isinstance(rows, list) else []:
        r = {str(k).upper(): v for k, v in r.items()} if isinstance(r, dict) else {}
        code, isin = str(r.get("SCRIP_CD") or "").strip(), str(r.get("ISIN_NUMBER") or "").strip().upper()
        if code and isin in by_isin:
            out[code] = by_isin[isin]
    return out


def parse_bse(raw: bytes, bse_map: dict[str, str], slug_map: dict[str, str] | None = None) -> list[Item]:
    """BSE announcements (JSON). Only companies also listed on NSE are kept, with
    their NSE symbol, so they match holdings exactly like NSE filings."""
    import json as _json
    data = _json.loads(raw)
    table = data.get("Table") if isinstance(data, dict) else None
    if not isinstance(table, list):
        raise ValueError("unexpected BSE response")
    out = []
    for a in table:
        a = {str(k).upper(): v for k, v in a.items()} if isinstance(a, dict) else {}
        code = str(a.get("SCRIP_CD") or "").strip()
        sym = bse_map.get(code)
        if not sym and slug_map:
            # Backup: the BSE ticker in the filing's stock-page link, via the AMFI list
            m = BSE_SLUG.search(str(a.get("NSURL") or ""))
            if m and m.group(2) == code:
                sym = slug_map.get(m.group(1).upper())
        subj = _strip_html(str(a.get("NEWSSUB") or ""))
        head = _strip_html(str(a.get("HEADLINE") or ""))
        if not (sym and (subj or head)):
            continue
        # "Company Ltd - 500180 - Subject" -> "Subject"
        parts = [x.strip() for x in subj.split(" - ")]
        if len(parts) >= 3 and parts[1].isdigit():
            subj = " - ".join(parts[2:])
        when = str(a.get("NEWS_DT") or a.get("DT_TM") or "")
        try:
            pub = dt.datetime.fromisoformat(when[:19]).replace(tzinfo=IST)
        except ValueError:
            pub = dt.datetime.now(IST)
        cat_name = str(a.get("CATEGORYNAME") or "").lower()
        cat = next((c for k, c in BSE_CATEGORY if k in cat_name), "announcement")
        att = str(a.get("ATTACHMENTNAME") or "").strip()
        out.append(Item(id=_id("BSE", str(a.get("NEWSID") or ""), code, subj, when), source="bse",
                        feed="BSE announcements", category=cat, symbol=sym,
                        company=str(a.get("SLONGNAME") or "").strip(), subject=(subj or head)[:240],
                        text=head or subj, url=(BSE_ATTACH + urllib.parse.quote(att)) if att else "",
                        published=pub))
    return out


def bse_announcements(fetcher: Fetcher, cfg: dict, maps: tuple[dict, dict]) -> list[Item]:
    today = dt.datetime.now(IST)
    out = []
    for page in range(1, int(cfg.get("pages", 3)) + 1):
        try:
            raw = fetcher.get(BSE_API.format(page=page, d=f"{today:%Y%m%d}"), f"bse announcements {page}",
                              headers=BSE_HEADERS, timeout=20)
            got = parse_bse(raw, *maps)
        except Exception:
            if page == 1:
                raise           # reported as a failing source
            break               # later pages are optional

        out += got
        if not got and page > 1:
            break
    return out


def google_news(fetcher: Fetcher, query: str) -> list[Item]:
    """Only used when private_mode is false: reveals the query to Google."""
    url = ("https://news.google.com/rss/search?q=" + urllib.parse.quote(f'"{query}" when:1d')
           + "&hl=en-IN&gl=IN&ceid=IN:en")
    return parse_press(fetcher.get(url, f"google {query}"), {"name": "Google News"})


def marketaux(fetcher: Fetcher, api: dict, symbols: list[str], since: dt.datetime) -> list[Item]:
    """Marketaux news API: articles tagged with NSE tickers (HDFCBANK.NS).
    Note: this sends your symbols to Marketaux, a vendor you contract with."""
    token = os.environ.get(api.get("key_env", "MARKETAUX_API_KEY"), "")
    if fetcher.fixture_dir:
        raw = fetcher.get("", api["name"])
    else:
        if not token:
            raise RuntimeError("no API key")
        raw = b""
    import json as _json
    out = []
    batches = [symbols[i:i + 20] for i in range(0, len(symbols), 20)] if not fetcher.fixture_dir else [[]]
    for batch in batches:
        if not fetcher.fixture_dir:
            params = {"symbols": ",".join(f"{s}.NS" for s in batch), "filter_entities": "true",
                      "language": "en", "limit": api.get("limit", 50), "api_token": token,
                      "published_after": since.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M")}
            r = fetcher.session.get("https://api.marketaux.com/v1/news/all", params=params, timeout=25)
            r.raise_for_status()
            raw = r.content
        for a in _json.loads(raw).get("data", []):
            tagged = sorted({e["symbol"].split(".")[0] for e in a.get("entities", [])
                             if str(e.get("symbol", "")).endswith(".NS")
                             and float(e.get("match_score") or 0) >= api.get("min_match_score", 10)})
            pub = _parse_date(a.get("published_at", ""))
            if "T" in (a.get("published_at") or ""):
                pub = dt.datetime.fromisoformat(a["published_at"].replace("Z", "+00:00"))
            out.append(Item(id=_id("marketaux", a.get("uuid", a.get("url", ""))), source="api",
                            feed=f"{api['name']} · {a.get('source', '')}", category="news",
                            symbol=",".join(tagged), company="", subject=_strip_html(a.get("title", "")),
                            text=_strip_html(a.get("description") or a.get("snippet") or "")[:400],
                            url=a.get("url", ""), published=pub))
    return out


def collect(cfg: dict, fetcher: Fetcher, company_queries: list[str],
            symbols: list[str] | None = None, bse_maps: tuple[dict, dict] | None = None) -> tuple[list[Item], dict]:
    """Fetches every source in parallel. Returns (items, health), where
    health maps source name → 'ok', 'ok (n items)' or the error."""
    from concurrent.futures import ThreadPoolExecutor

    jobs = [(f["name"], lambda f=f: parse_nse(fetcher.get(f["url"], f["name"]), f))
            for f in cfg.get("feeds", [])]
    jobs += [(f["name"], lambda f=f: parse_press(fetcher.get(f["url"], f["name"]), f))
             for f in cfg.get("press_feeds", [])]
    if (cfg.get("bse") or {}).get("enabled") and bse_maps and (bse_maps[0] or bse_maps[1]):
        jobs.append(("BSE announcements", lambda: bse_announcements(fetcher, cfg["bse"], bse_maps)))
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=26)
    for api in cfg.get("news_apis", []):
        if api.get("enabled") and api.get("type") == "marketaux" and symbols:
            jobs.append((api["name"], lambda api=api: marketaux(fetcher, api, symbols, since)))
    if not cfg.get("private_mode", True):
        for q in company_queries:
            jobs.append((f"Google News: {q}", lambda q=q: google_news(fetcher, q)))

    items, health = [], {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {name: pool.submit(fn) for name, fn in jobs}
        for name, fut in futures.items():
            try:
                got = fut.result()
                items += got
                health[name] = f"ok ({len(got)} items)"
            except Exception as e:
                health[name] = f"failed: {type(e).__name__}: {str(e)[:80]}"
    return items, health
