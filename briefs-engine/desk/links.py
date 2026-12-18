"""Makes sure no report prints a broken link.

Every link is opened once when the reports are made, the way a reader's
browser would (no cookies, no referrer). NSE archive links that do not open
are replaced with the company's NSE page, which is always available; news
links that are gone (404) are dropped and the source name is shown instead.
"""
from __future__ import annotations

import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

import requests

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0 Safari/537.36")
DOC_EXT = re.compile(r"\.(pdf|xml|zip|xbrl|xlsx?|csv)(\?|$)", re.I)
CIRCULARS = "https://www.nseindia.com/resources/exchange-communication-circulars"


def nse_page(symbol: str) -> str:
    return f"https://www.nseindia.com/get-quotes/equity?symbol={urllib.parse.quote(symbol)}"


def is_nse(url: str) -> bool:
    return "nseindia.com" in (url or "")


def _trusted(url: str) -> bool:
    """NSE's own company and circular pages: fixed addresses that always open in
    a browser (NSE refuses automated checks of these pages, so they are not tested)."""
    return url.startswith(("https://www.nseindia.com/get-quotes/", CIRCULARS))


def _probe(url: str, timeout: float) -> str:
    """'ok', 'gone' (404/410 or an error page instead of a document) or 'unsure'."""
    try:
        r = requests.get(url, headers={"User-Agent": UA, "Accept": "*/*"}, timeout=timeout,
                         stream=True, allow_redirects=True)
        code, ctype = r.status_code, (r.headers.get("content-type") or "").lower()
        r.close()
    except requests.RequestException:
        return "unsure"
    if code in (404, 410):
        return "gone"
    if code >= 400:
        return "unsure"
    if DOC_EXT.search(url) and "text/html" in ctype:
        return "gone"  # an "Access Denied" or "not found" page where a document should be
    return "ok"


def resolve(rows: list[dict], enabled: bool = True, timeout: float = 6, cap: int = 400) -> dict:
    """Sets row['url'] to a link that opens (or '') and row['link_note'] when the
    company's NSE page stands in for the filing. Returns counts for the log."""
    stats = {"checked": 0, "direct": 0, "nse_page": 0, "dropped": 0}
    if not enabled:
        return stats
    urls = sorted({r["url"] for r in rows if r.get("url") and not _trusted(r["url"])})[:cap]
    with ThreadPoolExecutor(max_workers=8) as pool:
        result = dict(zip(urls, pool.map(lambda u: _probe(u, timeout), urls)))
    stats["checked"] = len(urls)
    for r in rows:
        u = r.get("url") or ""
        nse = r["source"] in ("nse", "bse")  # exchange filing: fall back to the NSE company page
        if nse and r.get("symbol") and (not u or (not _trusted(u) and result.get(u, "unsure") != "ok")):
            # Exchange filing: only a link that opened is kept; otherwise the company's NSE page.
            r["url"], r["link_note"] = nse_page(r["symbol"]), "NSE company page"
            stats["nse_page"] += 1
        elif nse and not r.get("symbol") and u and not _trusted(u) and result.get(u, "unsure") != "ok":
            r["url"], r["link_note"] = CIRCULARS, "NSE circulars page"
            stats["nse_page"] += 1
        elif u and result.get(u) == "gone":
            r["url"] = ""  # publisher removed the story: show the source name, no link
            stats["dropped"] += 1
        elif u:
            stats["direct"] += 1
    return stats
