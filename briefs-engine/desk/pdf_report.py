"""Print-ready (A4) PDF version of the daily position brief, one per account.
Styled to match finingale.com (palette and fonts from the site theme)."""
from __future__ import annotations

import datetime as dt
import html
import json

from .classify import cluster
from .sources import IST
from .style import tidy

e = html.escape
RANK = {"high": 0, "medium": 1, "low": 2}
COL = {"high": "#c62828", "medium": "#d98a06", "low": "#a3b3aa"}
UP, DOWN = "#1E7A4C", "#B42318"
TYPE_NAME = {"high": "High", "medium": "Medium", "low": "Routine"}

CSS = """
@import url('https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:opsz,wght@12..96,600;12..96,700&family=Instrument+Sans:wght@400;500;600&display=swap');
@page { size: A4; margin: 16mm 15mm 18mm 15mm; }
* { box-sizing: border-box; }
body { margin: 0; color: #0F3D2E; font: 9.6pt/1.45 "Instrument Sans", "Segoe UI", Roboto, Arial, "Liberation Sans", sans-serif;
       -webkit-print-color-adjust: exact; print-color-adjust: exact; }
a { color: #0F3D2E; text-decoration: none; }
.band { display: flex; justify-content: space-between; align-items: baseline; border-bottom: 2px solid #1E7A4C;
        padding-bottom: 6px; margin-bottom: 14px; }
.wordmark { font: 700 11pt "Bricolage Grotesque", "Segoe UI", sans-serif; letter-spacing: .02em; color: #0F3D2E; }
.wordmark i { display: inline-block; width: 9px; height: 9px; border-radius: 3px; background: #1E7A4C; margin-right: 6px; vertical-align: 0; }
.wordmark span { font: 500 9.5pt "Instrument Sans", sans-serif; color: #4A6358; margin-left: 8px; }
.date { color: #4A6358; font-size: 9pt; }
h1 { font: 700 21pt/1.15 "Bricolage Grotesque", "Segoe UI", sans-serif; margin: 0 0 3px; letter-spacing: -.01em; }
.period { color: #4A6358; font-size: 9.5pt; margin-bottom: 14px; }
.tiles { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin-bottom: 16px; }
.tile { background: #E3F4E8; border-radius: 8px; padding: 9px 10px; }
.tile b { display: block; font: 700 16pt/1.1 "Bricolage Grotesque", "Segoe UI", sans-serif; }
.tile span { color: #4A6358; font-size: 8.5pt; }
h2 { font: 700 12.5pt "Bricolage Grotesque", "Segoe UI", sans-serif; margin: 18px 0 6px; color: #0F3D2E; break-after: avoid; }
h2 small { font: 400 9pt "Instrument Sans", sans-serif; color: #4A6358; margin-left: 6px; }
h3 { font-size: 11pt; margin: 14px 0 4px; break-after: avoid; }
h3 small { font-weight: 400; color: #4A6358; font-size: 9pt; margin-left: 6px; }
table { width: 100%; border-collapse: collapse; }
th { text-align: left; font-weight: 600; color: #4A6358; font-size: 8.3pt; border-bottom: 1px solid #A8DDB9; padding: 4px 6px; }
td { border-bottom: 1px solid #E3EEE7; padding: 5px 6px; vertical-align: top; }
tr { break-inside: avoid; }
td.t { white-space: nowrap; color: #4A6358; width: 70px; font-size: 9pt; }
td.k { white-space: nowrap; width: 112px; font-size: 9pt; }
td.s { color: #4A6358; font-size: 8.5pt; width: 120px; }
.lv { display: inline-block; width: 7px; height: 7px; border-radius: 50%; margin-right: 5px; vertical-align: 1px; }
.sum { color: #24493b; font-size: 9pt; margin-top: 2px; border-left: 2px solid #1E7A4C; padding-left: 6px; }
.sym { font-weight: 700; }
.chart { break-inside: avoid; margin-bottom: 4px; }
.legend { color: #4A6358; font-size: 8.5pt; margin: 2px 0 0; }
.legend i { display: inline-block; width: 9px; height: 9px; border-radius: 2px; margin: 0 4px 0 10px; vertical-align: -1px; }
.muted { color: #4A6358; }
.note { color: #4A6358; font-size: 8.2pt; line-height: 1.45; margin-top: 22px; border-top: 1px solid #A8DDB9; padding-top: 8px; }
.snap td { vertical-align: middle; }
.snap td.n { text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums; }
.snap th.n { text-align: right; }
.tag { display: inline-block; font-size: 7.8pt; border-radius: 4px; padding: 1px 5px; background: #E3F4E8; color: #145C38; margin: 1px 2px 1px 0; white-space: nowrap; }
.tag.warn { background: #FDF1D6; color: #7a5300; }
.size { color: #4A6358; font-size: 8pt; }
.empty { color: #4A6358; padding: 6px 0; }
.sample { background: #fff4e0; border: 1px solid #f1c27d; border-radius: 6px; padding: 6px 10px; margin-bottom: 12px; font-size: 9pt; }
"""


def _syms(r):
    return json.loads(r["symbols"])


def _when(r):
    return dt.datetime.fromisoformat(r["published"]).astimezone(IST)


def _rows_table(groups, show_holding=False, apos=None):
    head = ("<tr><th>Time (IST)</th>" + ("<th>Holding</th>" if show_holding else "")
            + "<th>Type</th><th>Item</th><th>Source</th></tr>")
    body = []
    for r, dupes in groups:
        subj = e(tidy(r["subject"]))
        if r["url"]:
            subj = f'<a href="{e(r["url"])}">{subj}</a>'
        summ = f'<div class="sum">{e(tidy(r["summary"]))}</div>' if r["summary"] else ""
        src = e(r["feed"].split(" · ")[-1]) + (f"<br>+{len(dupes)} similar" if dupes else "")
        hold = ""
        if show_holding:
            hold = f'<td class="sym">{e(", ".join(s for s in _syms(r) if s in (apos or {})))}</td>'
        body.append(f'<tr><td class="t">{_when(r):%d %b %H:%M}</td>{hold}'
                    f'<td class="k"><span class="lv" style="background:{COL[r["level"]]}"></span>{e(r["label"])}</td>'
                    f'<td>{subj}{summ}</td><td class="s">{src}</td></tr>')
    return f"<table>{head}{''.join(body)}</table>"


def _chart(apos, stock_rows):
    """Horizontal stacked bars: filings and news per holding, split by importance."""
    counts = []
    for sym in apos:
        mine = [r for r in stock_rows if sym in _syms(r)]
        c = {lv: sum(r["level"] == lv for r in mine) for lv in ("high", "medium", "low")}
        if sum(c.values()):
            counts.append((sym, c))
    if not counts:
        return ""
    counts.sort(key=lambda x: (-x[1]["high"], -sum(x[1].values()), x[0]))
    counts = counts[:15]
    peak = max(sum(c.values()) for _, c in counts)
    label_w, bar_w, row_h, w = 92, 330, 20, 600
    h = row_h * len(counts) + 6
    parts = [f'<svg viewBox="0 0 {w} {h}" width="100%" role="img" aria-label="Filings and news by holding">']
    for i, (sym, c) in enumerate(counts):
        y = 3 + i * row_h
        parts.append(f'<text x="0" y="{y + 13}" font-size="10" font-weight="700" fill="#0F3D2E">{e(sym)}</text>')
        x = label_w
        for lv in ("high", "medium", "low"):
            if c[lv]:
                seg = bar_w * c[lv] / peak
                parts.append(f'<rect x="{x:.1f}" y="{y + 3}" width="{max(seg - 1.5, 1):.1f}" height="12" rx="2" fill="{COL[lv]}"/>')
                x += seg
        total = sum(c.values())
        detail = ", ".join(f"{c[lv]} {TYPE_NAME[lv].lower()}" for lv in ("high", "medium", "low") if c[lv])
        parts.append(f'<text x="{x + 6:.1f}" y="{y + 13}" font-size="9" fill="#4A6358">{total} ({detail})</text>')
    parts.append("</svg>")
    return ('<div class="chart">' + "".join(parts) +
            '<div class="legend">Importance:<i style="background:#c62828"></i>High'
            '<i style="background:#d98a06"></i>Medium<i style="background:#a3b3aa"></i>Routine</div></div>')


def _pct(v):
    if v is None:
        return "<span class='muted'>n/a</span>"
    col = UP if v > 0 else DOWN if v < 0 else "#4A6358"
    sign = "+" if v > 0 else "-" if v < 0 else ""
    return f'<span style="color:{col};font-weight:600">{sign}{abs(v):.1f}%</span>'


def _range_bar(ctx):
    """20-day low to high, with a dot where the last close sits."""
    x = 4 + 82 * max(0.0, min(1.0, ctx["pos20"]))
    return (f'<svg width="92" height="14" viewBox="0 0 92 14" role="img" aria-label="Position in 20-day range">'
            f'<rect x="4" y="5.5" width="82" height="3" rx="1.5" fill="#CFE5D6"/>'
            f'<circle cx="{x:.1f}" cy="7" r="4" fill="#1E7A4C"/></svg>'
            f'<div class="size">{ctx["lo20"]:,.0f} to {ctx["hi20"]:,.0f}</div>')


def _snapshot(apos, stock_rows, prices, amfi):
    head = ("<tr><th>Holding</th><th class='n'>Close (Rs)</th><th class='n'>1 day</th><th class='n'>1 month</th>"
            "<th>20-day range</th><th class='n'>RSI 14</th><th>Scanner setup</th><th class='n'>Items</th></tr>")
    body = []
    for q in sorted(apos.values(), key=lambda q: q.symbol):
        c = prices.get(q.symbol)
        a = amfi.get(q.symbol) or {}
        mine = [r for r in stock_rows if q.symbol in _syms(r)]
        hi = sum(r["level"] == "high" for r in mine)
        items = f"{len(mine)}" + (f' <span style="color:{COL["high"]};font-weight:700">({hi} high)</span>' if hi else "")
        size = f'<div class="size">{e(a["size"])}</div>' if a.get("size") else ""
        if c:
            tags = "".join(f'<span class="tag{" warn" if "versold" in t else ""}">{e(t)}</span>' for t in c["setups"]) \
                or "<span class='muted'>None</span>"
            cells = (f"<td class='n'>{c['close']:,.2f}</td><td class='n'>{_pct(c['d1_pct'])}</td>"
                     f"<td class='n'>{_pct(c['m1_pct'])}</td><td>{_range_bar(c)}</td>"
                     f"<td class='n'>{c['rsi'] if c['rsi'] is not None else 'n/a'}</td><td>{tags}</td>")
        else:
            cells = "<td class='n muted' colspan='6' style='text-align:left'>Price not available</td>"
        body.append(f"<tr><td><span class='sym'>{e(q.symbol)}</span>{size}</td>{cells}<td class='n'>{items}</td></tr>")
    return f'<table class="snap">{head}{"".join(body)}</table>'


def build_pdf_html(account, apos, rows, events, now, since, sample=False, prices=None, amfi=None):
    prices, amfi = prices or {}, amfi or {}
    stock_rows = [r for r in rows if set(_syms(r)) & set(apos)]
    high = [r for r in stock_rows if r["level"] == "high"]
    with_news = {s for r in stock_rows for s in _syms(r) if s in apos}
    p = []
    p.append(f'<div class="band"><div class="wordmark"><i></i>Finingale<span>Daily Position Brief</span></div>'
             f'<div class="date">{now:%A %d %B %Y}</div></div>')
    if sample:
        p.append('<div class="sample">Sample data: illustrative filings and headlines for testing only.</div>')
    p.append(f"<h1>{e(account)}</h1>")
    p.append(f'<div class="period">Filings and market news from {since.astimezone(IST):%d %b %Y, %H:%M} '
             f'to {now:%d %b %Y, %H:%M} IST, matched to {len(apos)} holding{"s" if len(apos) != 1 else ""}.</div>')
    tiles = [(len(high), "High-importance items"), (len(stock_rows), "Items on holdings"),
             (f"{len(with_news)} of {len(apos)}", "Holdings with news"), (len(events), "Upcoming events (14 days)")]
    p.append('<div class="tiles">' + "".join(f'<div class="tile"><b>{v}</b><span>{l}</span></div>' for v, l in tiles) + "</div>")

    if prices:
        as_of = max((c.get("as_of") or "") for c in prices.values())
        p.append(f"<h2>Holdings snapshot<small>Closing prices to {e(as_of)}; setups use the Finingale "
                 "daily scanner's rules</small></h2>" + _snapshot(apos, stock_rows, prices, amfi))

    chart = _chart(apos, stock_rows)
    if chart:
        p.append("<h2>Activity by holding</h2>" + chart)

    p.append("<h2>Key items<small>High importance, all holdings</small></h2>")
    p.append(_rows_table(cluster(sorted(high, key=lambda r: r["published"], reverse=True)), True, apos)
             if high else '<div class="empty">No high-importance items in this period.</div>')

    order = sorted(apos.values(), key=lambda q: (
        min([RANK[r["level"]] for r in stock_rows if q.symbol in _syms(r)] or [9]), q.symbol))
    quiet = []
    shown = False
    for q in order:
        mine = sorted([r for r in stock_rows if q.symbol in _syms(r)], key=lambda r: (RANK[r["level"]], r["published"]))
        if not mine:
            quiet.append(q.symbol)
            continue
        if not shown:
            p.append("<h2>Holdings</h2>")
            shown = True
        routine = [r for r in mine if r["level"] == "low"]
        main = cluster([r for r in mine if r["level"] != "low"])
        sub = e(q.company) + (f" · {e(q.label)}" if q.label else "")
        p.append(f"<h3>{e(q.symbol)}<small>{sub}</small></h3>")
        if main:
            p.append(_rows_table(main))
        if routine:
            p.append(f'<div class="muted" style="font-size:9pt;margin-top:3px">Routine filings: {len(routine)} '
                     f'({e(", ".join(sorted({r["label"] for r in routine})))})</div>')

    books = sorted({q.book for q in apos.values() if q.book})
    for b in books:
        sec = [r for r in rows if f"@SECTOR:{b}" in _syms(r)]
        if sec:
            p.append(f"<h2>Sector news<small>{e(b)}</small></h2>")
            p.append(_rows_table(cluster(sorted(sec, key=lambda r: r["published"], reverse=True))[:12]))
    mkt = [r for r in rows if "@MARKET" in _syms(r)]
    if mkt:
        p.append("<h2>Market news</h2>")
        p.append(_rows_table(cluster(sorted(mkt, key=lambda r: r["published"], reverse=True))[:15]))

    p.append("<h2>Upcoming events<small>Next 14 days</small></h2>")
    if events:
        p.append("<table><tr><th>Date</th><th>Holding</th><th>Event</th><th>Detail</th></tr>" + "".join(
            f'<tr><td class="t">{dt.date.fromisoformat(r["event_date"]):%a %d %b}</td>'
            f'<td class="sym">{e(", ".join(s for s in _syms(r) if s in apos))}</td>'
            f'<td class="k">{e(r["label"])}</td><td>{e(tidy(r["subject"])[:220])}</td></tr>' for r in events) + "</table>")
    else:
        p.append('<div class="empty">No board meetings or record dates announced for these holdings.</div>')

    if quiet:
        p.append(f'<h2>No new filings or news</h2><div>{e(", ".join(quiet))}</div>')

    p.append('<div class="note"><b>Method.</b> Filings are taken from NSE corporate announcement feeds; news from '
             'Indian business publications and market-news services. Items are matched to holdings by NSE symbol and '
             'company name, ranked by type, and repeated coverage of one story is shown once. Times are IST. '
             'Prices are Yahoo Finance daily closes, which are unofficial and may be delayed; company size follows '
             'the AMFI market capitalisation list (top 100 large cap, 101 to 250 mid cap).<br>'
             '<b>Disclaimer.</b> This brief summarises published information. It is not investment advice or a '
             f'recommendation to trade. Prepared by Finingale on {now:%d %b %Y} at {now:%H:%M} IST.</div>')

    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{e(account)}: Daily Position Brief '
            f'{now:%d %b %Y}</title><style>{CSS}</style></head><body>{"".join(p)}</body></html>')


def render_pdfs(jobs: list[tuple[str, str, str]]) -> list[str]:
    """jobs: [(html, pdf_path, footer_label)]. Uses the Chrome or Edge already
    installed (GitHub runners and most office PCs have one), falling back to
    Playwright's own Chromium. Returns a list of problems (empty if all made)."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return ["PDFs skipped: install the 'playwright' package"]
    problems = []
    with sync_playwright() as pw:
        browser = None
        for kw in ({"channel": "chrome"}, {"channel": "msedge"}, {}):
            try:
                browser = pw.chromium.launch(**kw)
                break
            except Exception:
                continue
        if browser is None:
            return ["PDFs skipped: no Chrome, Edge or Chromium found"]
        page = browser.new_page()
        for doc, out, label in jobs:
            try:
                try:
                    page.set_content(doc, wait_until="networkidle", timeout=15000)  # lets the web fonts load
                except Exception:
                    page.set_content(doc, wait_until="load")
                page.pdf(path=out, format="A4", print_background=True, prefer_css_page_size=True,
                         display_header_footer=True, header_template="<div></div>",
                         footer_template=(
                             '<div style="width:100%;font-size:7.5pt;color:#7a848e;padding:0 15mm;'
                             'font-family:Segoe UI,Roboto,Arial,sans-serif;display:flex;justify-content:space-between">'
                             f'<span>Finingale · Daily Position Brief · {e(label)}</span>'
                             '<span>Page <span class="pageNumber"></span> of <span class="totalPages"></span></span></div>'))
            except Exception as ex:
                problems.append(f"PDF failed for {label}: {ex}")
        browser.close()
    return problems
