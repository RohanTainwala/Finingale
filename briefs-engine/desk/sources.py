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

    def get(self, url: str, name: str) -> bytes:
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
        r = self.session.get(url, timeout=25)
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
                        feed=feed["name"], category="news", symbol="", company="",
                        subject=title, text=summary, url=getattr(e, "link", ""), published=pub))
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
            symbols: list[str] | None = None) -> tuple[list[Item], dict]:
    """Fetches every source in parallel. Returns (items, health), where
    health maps source name → 'ok', 'ok (n items)' or the error."""
    from concurrent.futures import ThreadPoolExecutor

    jobs = [(f["name"], lambda f=f: parse_nse(fetcher.get(f["url"], f["name"]), f))
            for f in cfg.get("feeds", [])]
    jobs += [(f["name"], lambda f=f: parse_press(fetcher.get(f["url"], f["name"]), f))
             for f in cfg.get("press_feeds", [])]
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
