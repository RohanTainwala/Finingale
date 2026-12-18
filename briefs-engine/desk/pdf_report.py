"""The account report as one HTML document: printed to an A4 PDF, and also
served as the on-screen "View" version. Styled to match finingale.com.

Page 1 is a dashboard (headline numbers, key takeaways, day-move heatmap,
two-week calendar, activity and size charts). Then one card per holding,
then market and sector news, deals, events, and the method note.
Every chart is inline SVG or CSS, so it prints sharply and needs no scripts."""
from __future__ import annotations

import datetime as dt
import html
import json
import math

from .classify import cluster
from .rules import field, fmt_day, inr, summary as rule_summary
from .sources import IST
from .style import tidy

e = html.escape
RANK = {"high": 0, "medium": 1, "low": 2}
COL = {"high": "#C62828", "medium": "#D98A06", "low": "#A3B3AA"}
UP, DOWN, INK, MUTED, FERN, MINT = "#1E7A4C", "#B42318", "#0F3D2E", "#4A6358", "#1E7A4C", "#E3F4E8"
TYPE_NAME = {"high": "High", "medium": "Medium", "low": "Routine"}

CSS = """
@import url('https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:opsz,wght@12..96,600;12..96,700;12..96,800&family=Instrument+Sans:wght@400;500;600;700&display=swap');
@page { size: A4; margin: 14mm 13mm 16mm 13mm; }
* { box-sizing: border-box; }
body { margin: 0; color: #0F3D2E; background: #fff; font: 9.4pt/1.45 "Instrument Sans", "Segoe UI", Roboto, Arial, sans-serif;
       -webkit-print-color-adjust: exact; print-color-adjust: exact; }
@media screen { body { max-width: 860px; margin: 24px auto; padding: 0 16px; background: #F6FAF7; } }
a { color: #0F3D2E; text-decoration: none; }
a:hover { text-decoration: underline; }
.band { display: flex; justify-content: space-between; align-items: center; background: #0F3D2E; color: #fff;
        border-radius: 12px; padding: 10px 14px; margin-bottom: 12px; box-shadow: 0 3px 0 #082a1f; }
.wordmark { font: 700 11.5pt "Bricolage Grotesque", sans-serif; letter-spacing: .02em; }
.wordmark i { display: inline-block; width: 10px; height: 10px; border-radius: 3px; background: #7FD49B; margin-right: 7px; }
.wordmark span { font: 500 9pt "Instrument Sans", sans-serif; color: #BFE6CC; margin-left: 8px; }
.band .date { color: #D6F0DF; font-size: 9pt; }
h1 { font: 800 22pt/1.1 "Bricolage Grotesque", sans-serif; margin: 2px 0 2px; letter-spacing: -.015em; }
.period { color: #4A6358; font-size: 9pt; margin-bottom: 12px; }
h2 { font: 700 12.5pt "Bricolage Grotesque", sans-serif; margin: 16px 0 7px; break-after: avoid; }
h2 small { font: 400 8.8pt "Instrument Sans", sans-serif; color: #4A6358; margin-left: 6px; }
.card { background: #fff; border: 1px solid #D5E8DC; border-radius: 12px; padding: 11px 13px;
        box-shadow: 0 3px 0 #CFE5D6, 0 8px 18px rgba(15,61,46,.07); break-inside: avoid; margin-bottom: 11px; }
.card h3 { font: 700 10.5pt "Bricolage Grotesque", sans-serif; margin: 0 0 7px; }
.card h3 small { font: 400 8.5pt "Instrument Sans", sans-serif; color: #4A6358; margin-left: 5px; }
.kpis { display: grid; grid-template-columns: repeat(4, 1fr); gap: 9px; margin-bottom: 11px; }
.kpi { border-radius: 12px; padding: 10px 12px 9px; background: linear-gradient(160deg, #EAF7EE 0%, #FFFFFF 75%);
       border: 1px solid #CFE5D6; box-shadow: 0 3px 0 #BFDCC9; }
.kpi b { display: block; font: 800 19pt/1.05 "Bricolage Grotesque", sans-serif; }
.kpi span { color: #4A6358; font-size: 8.3pt; }
.kpi.alert b { color: #C62828; }
.row2 { display: grid; grid-template-columns: 1.25fr 1fr; gap: 11px; }
.row2b { display: grid; grid-template-columns: 1.5fr 1fr; gap: 11px; }
.take { margin: 0; padding: 0; list-style: none; }
.take li { position: relative; padding: 4px 0 4px 18px; border-bottom: 1px dashed #E1EEE5; font-size: 9.2pt; }
.take li:last-child { border-bottom: 0; }
.take li:before { content: ""; position: absolute; left: 2px; top: 9px; width: 8px; height: 8px; border-radius: 2px;
                  background: #1E7A4C; box-shadow: 0 1px 0 #0F3D2E; }
.heat { display: grid; grid-template-columns: repeat(auto-fill, minmax(70px, 1fr)); gap: 6px; }
.tile { border-radius: 8px; padding: 6px 7px 5px; color: #fff; box-shadow: inset 0 -3px 0 rgba(0,0,0,.18), 0 1px 2px rgba(0,0,0,.08); }
.tile b { display: block; font: 700 8.6pt "Instrument Sans", sans-serif; letter-spacing: .01em; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.tile span { font: 700 10.5pt "Bricolage Grotesque", sans-serif; }
.tile.dark { color: #0F3D2E; }
.cal { display: grid; grid-template-columns: repeat(5, 1fr); gap: 6px; }
.day { border: 1px solid #DCEBE1; border-radius: 9px; min-height: 52px; padding: 5px 6px; background: #FBFDFC; }
.day.today { border-color: #1E7A4C; box-shadow: inset 0 0 0 1px #1E7A4C; }
.day .d { font-size: 7.8pt; color: #4A6358; font-weight: 600; margin-bottom: 3px; }
.chip { display: block; font-size: 7.6pt; line-height: 1.25; border-radius: 5px; padding: 2px 5px; margin-bottom: 3px;
        white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.chip.r { background: #0F3D2E; color: #fff; }
.chip.c { background: #FDF1D6; color: #6b4a00; }
.chip.b { background: #E3F4E8; color: #145C38; }
.chip.new:after { content: " NEW"; font-weight: 700; font-size: 6.5pt; }
.legend { color: #4A6358; font-size: 8pt; margin-top: 5px; }
.legend i { display: inline-block; width: 9px; height: 9px; border-radius: 2px; margin: 0 4px 0 9px; vertical-align: -1px; }
.stock { padding: 0; overflow: hidden; break-inside: auto; }
.stock .hd, .stock .viz { break-inside: avoid; break-after: avoid; }
.it { break-inside: avoid; }
.stock .hd { display: flex; justify-content: space-between; align-items: center; gap: 10px; padding: 9px 13px 8px;
             background: linear-gradient(180deg, #F1FAF4, #FFFFFF); border-bottom: 1px solid #E1EEE5; }
.stock .nm { font: 800 12.5pt "Bricolage Grotesque", sans-serif; }
.stock .co { color: #4A6358; font-size: 8.6pt; margin-left: 6px; }
.stock .px { text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums; }
.stock .px b { font: 700 11pt "Bricolage Grotesque", sans-serif; margin-right: 6px; }
.stock .viz { display: flex; gap: 14px; align-items: center; padding: 7px 13px; border-bottom: 1px solid #EEF5F0; }
.stock .viz .lab { color: #4A6358; font-size: 7.6pt; }
.items { padding: 3px 13px 8px; }
.it { padding: 6px 0; border-bottom: 1px solid #EEF5F0; }
.it:last-child { border-bottom: 0; }
.it .meta { font-size: 8pt; color: #4A6358; }
.it .meta b { color: #0F3D2E; }
.it .sj { font-size: 9.3pt; margin-top: 1px; }
.it .sm { margin-top: 3px; font-size: 8.9pt; color: #1F4537; background: #F2FAF5; border-left: 3px solid #1E7A4C; border-radius: 0 6px 6px 0; padding: 3px 7px; }
.lv { display: inline-block; width: 7px; height: 7px; border-radius: 50%; margin-right: 5px; vertical-align: 1px; }
.tag { display: inline-block; font-size: 7.6pt; border-radius: 5px; padding: 1px 6px; background: #E3F4E8; color: #145C38; margin: 1px 3px 1px 0; white-space: nowrap; }
.tag.warn { background: #FDF1D6; color: #6b4a00; }
.tag.red { background: #FDE4E1; color: #8E1B12; }
.foot { padding: 5px 13px 8px; color: #4A6358; font-size: 8.2pt; }
table { width: 100%; border-collapse: collapse; }
th { text-align: left; font-weight: 600; color: #4A6358; font-size: 8pt; border-bottom: 1px solid #A8DDB9; padding: 4px 6px; }
td { border-bottom: 1px solid #EEF5F0; padding: 5px 6px; vertical-align: top; }
tr { break-inside: avoid; }
td.t { white-space: nowrap; color: #4A6358; width: 66px; font-size: 8.6pt; }
td.n, th.n { text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums; }
td.s { color: #4A6358; font-size: 8.2pt; width: 118px; }
.sym { font-weight: 700; }
.muted { color: #4A6358; }
.empty { color: #4A6358; padding: 4px 0; }
.note { color: #4A6358; font-size: 7.9pt; line-height: 1.45; margin-top: 16px; border-top: 1px solid #A8DDB9; padding-top: 8px; }
.sample { background: #fff4e0; border: 1px solid #f1c27d; border-radius: 8px; padding: 6px 10px; margin-bottom: 10px; font-size: 8.8pt; }
.pb { break-before: page; }
"""


def _syms(r):
    return json.loads(r["symbols"])


def _when(r):
    return dt.datetime.fromisoformat(r["published"]).astimezone(IST)


def _pct(v, bold=True):
    if v is None:
        return "<span class='muted'>n/a</span>"
    col = UP if v > 0 else DOWN if v < 0 else MUTED
    sign = "+" if v > 0 else "-" if v < 0 else ""
    return f'<span style="color:{col};font-weight:{700 if bold else 500}">{sign}{abs(v):.1f}%</span>'


def _summary(r):
    return field(r, "summary", "") or rule_summary(r)


def _link(r, text):
    if not field(r, "url"):
        return text
    return f'<a href="{e(r["url"])}">{text}</a>'


def _src(r, dupes=()):
    s = e(r["feed"].split(" · ")[-1])
    if field(r, "link_note"):
        s += f" · link: {e(r['link_note'])}"
    if dupes:
        s += f" · +{len(dupes)} similar"
    return s


# ---------------------------------------------------------------- charts
def _heat_colour(v):
    """Diverging scale, clamped at 4%: deep green up, deep red down, grey flat."""
    if v is None:
        return "#C9D3CE", True
    t = max(-1.0, min(1.0, v / 4.0))
    if abs(t) < 0.06:
        return "#DDE6E1", True
    a, b = ((226, 244, 232), (20, 108, 62)) if t > 0 else ((253, 228, 225), (168, 32, 20))
    k = abs(t) ** 0.75
    rgb = tuple(round(a[i] + (b[i] - a[i]) * k) for i in range(3))
    return "#%02X%02X%02X" % rgb, k < 0.45


def _heatmap(apos, prices):
    tiles = []
    for s in sorted(apos, key=lambda s: -(prices.get(s, {}).get("d1_pct") or -99)):
        v = (prices.get(s) or {}).get("d1_pct")
        bg, dark = _heat_colour(v)
        txt = "n/a" if v is None else f"{'+' if v > 0 else '-' if v < 0 else ''}{abs(v):.1f}%"
        tiles.append(f'<div class="tile{" dark" if dark else ""}" style="background:{bg}"><b>{e(s)}</b><span>{txt}</span></div>')
    return f'<div class="heat">{"".join(tiles)}</div>'


def _month_bars(apos, prices, n=8):
    """1-month change per holding as diverging bars around zero."""
    vals = sorted([(c["m1_pct"], s) for s, c in prices.items() if s in apos and c.get("m1_pct") is not None], reverse=True)
    if not vals:
        return ""
    if len(vals) > n:
        vals = vals[: n // 2] + vals[-(n - n // 2):]
    peak = max(abs(v) for v, _ in vals) or 1
    w, row_h, mid, half = 240, 15, 150, 66
    h = row_h * len(vals) + 4
    parts = [f'<svg viewBox="0 0 {w} {h}" width="100%" role="img" aria-label="One-month change by holding">',
             f'<line x1="{mid}" y1="0" x2="{mid}" y2="{h}" stroke="#CFE5D6"/>']
    for i, (v, s) in enumerate(vals):
        y = 2 + i * row_h
        bw = half * abs(v) / peak
        x = mid if v >= 0 else mid - bw
        col = UP if v >= 0 else DOWN
        parts.append(f'<text x="0" y="{y + 10}" font-size="9" font-weight="700" fill="{INK}">{e(s)}</text>'
                     f'<rect x="{x:.1f}" y="{y + 2}" width="{max(bw, 1.5):.1f}" height="9" rx="2.5" fill="{col}"/>'
                     f'<text x="{(mid - bw - 4) if v < 0 else (mid + bw + 4):.1f}" y="{y + 10}" font-size="8" fill="{MUTED}" '
                     f'text-anchor="{"end" if v < 0 else "start"}">{"+" if v > 0 else "-" if v < 0 else ""}{abs(v):.1f}%</text>')
    parts.append("</svg>")
    return '<div class="legend" style="margin:9px 0 3px;font-weight:600">1-month change</div>' + "".join(parts)


def _spark(closes, w=168, h=36):
    if not closes or len(closes) < 2:
        return ""
    lo, hi = min(closes), max(closes)
    span = (hi - lo) or 1
    pts = [(2 + (w - 6) * i / (len(closes) - 1), 3 + (h - 8) * (1 - (c - lo) / span)) for i, c in enumerate(closes)]
    col = UP if closes[-1] >= closes[0] else DOWN
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    area = f"2,{h - 2} " + line + f" {pts[-1][0]:.1f},{h - 2}"
    gid = f"g{abs(hash(line)) % 10**8}"
    return (f'<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-label="Three-month price trend">'
            f'<defs><linearGradient id="{gid}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{col}" stop-opacity=".28"/>'
            f'<stop offset="1" stop-color="{col}" stop-opacity="0"/></linearGradient></defs>'
            f'<polygon points="{area}" fill="url(#{gid})"/><polyline points="{line}" fill="none" stroke="{col}" stroke-width="1.6" '
            f'stroke-linejoin="round"/><circle cx="{pts[-1][0]:.1f}" cy="{pts[-1][1]:.1f}" r="2.6" fill="{col}"/></svg>')


def _range_bar(ctx, w=110):
    x = 5 + (w - 10) * max(0.0, min(1.0, ctx["pos20"]))
    return (f'<svg width="{w}" height="16" viewBox="0 0 {w} 16" role="img" aria-label="Position in 20-day range">'
            f'<rect x="5" y="6" width="{w - 10}" height="4" rx="2" fill="#CFE5D6"/>'
            f'<circle cx="{x:.1f}" cy="8" r="4.6" fill="#1E7A4C" stroke="#fff" stroke-width="1.5"/></svg>'
            f'<div class="lab">20-day range {ctx["lo20"]:,.0f} to {ctx["hi20"]:,.0f}</div>')


def _activity(apos, stock_rows):
    counts = []
    for sym in apos:
        mine = [r for r in stock_rows if sym in _syms(r)]
        c = {lv: sum(r["level"] == lv for r in mine) for lv in ("high", "medium", "low")}
        if sum(c.values()):
            counts.append((sym, c))
    if not counts:
        return '<div class="empty">No filings or news on these holdings in this period.</div>'
    counts.sort(key=lambda x: (-x[1]["high"], -sum(x[1].values()), x[0]))
    counts = counts[:10]
    peak = max(sum(c.values()) for _, c in counts)
    label_w, bar_w, row_h, w = 78, 200, 19, 330
    h = row_h * len(counts) + 4
    parts = [f'<svg viewBox="0 0 {w} {h}" width="100%" role="img" aria-label="Filings and news by holding">']
    for i, (sym, c) in enumerate(counts):
        y = 2 + i * row_h
        parts.append(f'<text x="0" y="{y + 12.5}" font-size="9.5" font-weight="700" fill="{INK}">{e(sym)}</text>')
        x = label_w
        for lv in ("high", "medium", "low"):
            if c[lv]:
                seg = bar_w * c[lv] / peak
                parts.append(f'<rect x="{x:.1f}" y="{y + 3}" width="{max(seg - 1.5, 1.5):.1f}" height="11" rx="3" fill="{COL[lv]}"/>'
                             f'<rect x="{x:.1f}" y="{y + 11.5}" width="{max(seg - 1.5, 1.5):.1f}" height="2.5" rx="1" fill="#000" opacity=".14"/>')
                x += seg
        parts.append(f'<text x="{x + 5:.1f}" y="{y + 12.5}" font-size="9" fill="{MUTED}">{sum(c.values())}</text>')
    parts.append("</svg>")
    return ("".join(parts) + '<div class="legend">Importance:<i style="background:#C62828"></i>High'
            '<i style="background:#D98A06"></i>Medium<i style="background:#A3B3AA"></i>Routine</div>')


def _donut(apos, amfi):
    order = [("Large cap", "#0F3D2E"), ("Mid cap", "#1E7A4C"), ("Small cap", "#7FC49A"), ("Not in AMFI list", "#C9D3CE")]
    counts = {k: 0 for k, _ in order}
    for s in apos:
        counts[(amfi.get(s) or {}).get("size") or "Not in AMFI list"] += 1
    total = sum(counts.values()) or 1
    cx = cy = 46
    r, rw = 36, 14
    parts = [f'<svg width="96" height="96" viewBox="0 0 92 92" role="img" aria-label="Holdings by company size">'
             f'<circle cx="{cx}" cy="{cy + 2}" r="{r}" fill="none" stroke="#000" stroke-opacity=".08" stroke-width="{rw}"/>']
    a0 = -math.pi / 2
    for k, col in order:
        n = counts[k]
        if not n:
            continue
        a1 = a0 + 2 * math.pi * n / total
        if n == total:
            parts.append(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{col}" stroke-width="{rw}"/>')
        else:
            large = 1 if a1 - a0 > math.pi else 0
            x0, y0, x1, y1 = cx + r * math.cos(a0), cy + r * math.sin(a0), cx + r * math.cos(a1), cy + r * math.sin(a1)
            parts.append(f'<path d="M{x0:.2f},{y0:.2f} A{r},{r} 0 {large} 1 {x1:.2f},{y1:.2f}" fill="none" stroke="{col}" stroke-width="{rw}"/>')
        a0 = a1
    parts.append(f'<text x="{cx}" y="{cy + 4}" text-anchor="middle" font-size="15" font-weight="800" fill="{INK}" '
                 f'font-family="Bricolage Grotesque, sans-serif">{len(apos)}</text>'
                 f'<text x="{cx}" y="{cy + 14}" text-anchor="middle" font-size="6.5" fill="{MUTED}">holdings</text></svg>')
    legend = "".join(f'<div style="font-size:8.4pt;margin:2px 0"><i style="display:inline-block;width:9px;height:9px;'
                     f'border-radius:2px;background:{col};margin-right:6px;vertical-align:-1px"></i>{k}: <b>{counts[k]}</b></div>'
                     for k, col in order if counts[k])
    return f'<div style="display:flex;gap:12px;align-items:center">{"".join(parts)}<div>{legend}</div></div>'


def _event_kind(r):
    t = f"{field(r, 'label', '')} {field(r, 'subject', '')} {field(r, 'text', '')}".lower()
    if "result" in t:
        return "r", "Results"
    if field(r, "category") == "corporate_action":
        return "c", (rule_summary(r).split(";")[0].split(" of ")[0].rstrip(".") or r["label"])
    return "b", "Board meeting"


def _calendar(events, apos, now, since):
    days, d = [], now.date()
    while len(days) < 10:
        if d.weekday() < 5:
            days.append(d)
        d += dt.timedelta(days=1)
    by_day = {x: [] for x in days}
    for r in events:
        ed = dt.date.fromisoformat(r["event_date"])
        if ed in by_day:
            k, lab = _event_kind(r)
            new = dt.datetime.fromisoformat(r["published"]) >= since
            for s in _syms(r):
                if s in apos:
                    by_day[ed].append((k, f"{s} {lab}", new))
    cells = []
    for x in days:
        chips = sorted(set(by_day[x]))
        shown = "".join(f'<span class="chip {k}{" new" if n else ""}">{e(t)}</span>' for k, t, n in chips[:3])
        more = f'<span class="muted" style="font-size:7.5pt">+{len(chips) - 3} more</span>' if len(chips) > 3 else ""
        cells.append(f'<div class="day{" today" if x == now.date() else ""}"><div class="d">{x:%a %d %b}</div>{shown}{more}</div>')
    return (f'<div class="cal">{"".join(cells)}</div><div class="legend">'
            '<i style="background:#0F3D2E"></i>Results<i style="background:#F3D58A"></i>Record or ex-date'
            '<i style="background:#BFE6CC"></i>Board meeting · NEW = announced since the last report</div>')


# ---------------------------------------------------------------- sections
def _item(r, dupes=(), holding=""):
    sm = _summary(r)
    hold = f"<b>{e(holding)}</b> · " if holding else ""
    return (f'<div class="it"><div class="meta"><span class="lv" style="background:{COL[r["level"]]}"></span>'
            f'{hold}<b>{e(r["label"])}</b> · {_when(r):%d %b %H:%M} IST · {_src(r, dupes)}</div>'
            f'<div class="sj">{_link(r, e(tidy(r["subject"])))}</div>'
            + (f'<div class="sm">{e(sm)}</div>' if sm else "") + "</div>")


def _stock_card(q, mine, ctx, a, ban, deals, vol=None, surv=""):
    tags = []
    if surv:
        tags.append(f'<span class="tag red">{e(surv)}</span>')
    for f in (vol or {}).get("flags", []):
        tags.append(f'<span class="tag warn">{e(f)}</span>')
    if a.get("size"):
        tags.append(f'<span class="tag">{e(a["size"])}</span>')
    if q.symbol in ban:
        tags.append('<span class="tag red">In F&amp;O ban</span>')
    for d in deals:
        tags.append(f'<span class="tag warn">{e(d["kind"])} deal: {e(d["side"].lower())} {inr(d["qty"])} sh</span>')
    if ctx:
        tags += [f'<span class="tag{" warn" if "versold" in t else ""}">{e(t)}</span>' for t in ctx["setups"]]
        px = (f'<div class="px"><b>Rs {ctx["close"]:,.2f}</b>{_pct(ctx["d1_pct"])} <span class="muted">1 day</span> '
              f'&nbsp;{_pct(ctx["m1_pct"], False)} <span class="muted">1 month</span></div>')
        viz = (f'<div class="viz"><div>{_spark(ctx.get("spark") or [])}<div class="lab">3 months to {e(ctx.get("as_of") or "")}</div></div>'
               f'<div>{_range_bar(ctx)}</div><div><div style="font:700 11pt Bricolage Grotesque,sans-serif">'
               f'{ctx["rsi"] if ctx["rsi"] is not None else "n/a"}</div><div class="lab">RSI 14</div></div>'
               f'<div style="flex:1;text-align:right">{"".join(tags)}</div></div>')
    else:
        px = '<div class="px muted">Price not available</div>'
        viz = f'<div class="viz"><div style="flex:1">{"".join(tags)}</div></div>' if tags else ""
    main = cluster([r for r in mine if r["level"] != "low"])
    routine = [r for r in mine if r["level"] == "low"]
    items = "".join(_item(r, d) for r, d in main)
    foot = (f'<div class="foot">Routine filings: {len(routine)} ({e(", ".join(sorted({r["label"] for r in routine})))})</div>'
            if routine else "")
    return (f'<div class="card stock"><div class="hd"><div><span class="nm">{e(q.symbol)}</span>'
            f'<span class="co">{e(q.company)}</span></div>{px}</div>{viz}'
            + (f'<div class="items">{items}</div>' if items else "") + foot + "</div>")


def _quiet_table(quiet, prices, amfi, vol=None, surveillance=None):
    rows = []
    for s in quiet:
        c = prices.get(s)
        size = (amfi.get(s) or {}).get("size", "")
        flags = [(surveillance or {}).get(s, "")] + ((vol or {}).get(s, {}) or {}).get("flags", [])
        if any(flags):
            size += "".join(f'<br><span class="tag warn">{e(f)}</span>' for f in flags if f)
        if c:
            rows.append(f'<tr><td class="sym">{e(s)}</td><td class="muted">{e(size)}</td><td>{_spark(c.get("spark") or [], 110, 24)}</td>'
                        f'<td class="n">{c["close"]:,.2f}</td><td class="n">{_pct(c["d1_pct"])}</td><td class="n">{_pct(c["m1_pct"], False)}</td></tr>')
        else:
            rows.append(f'<tr><td class="sym">{e(s)}</td><td class="muted">{e(size)}</td><td colspan="4" class="muted">Price not available</td></tr>')
    return ('<table><tr><th>Holding</th><th>Size</th><th>3 months</th><th class="n">Close (Rs)</th><th class="n">1 day</th>'
            f'<th class="n">1 month</th></tr>{"".join(rows)}</table>')


def _news(rows, n):
    groups = cluster(sorted(rows, key=lambda r: r["published"], reverse=True))[:n]
    return "".join(_item(r, d) for r, d in groups)


def build_pdf_html(account, apos, rows, events, now, since, sample=False, prices=None, amfi=None,
                   takeaways=None, lists=None, vol=None, surveillance=None, flows=None):
    prices, amfi, lists, vol, surveillance = prices or {}, amfi or {}, lists or {}, vol or {}, surveillance or {}
    ban = set(lists.get("ban") or ())
    deals = [d for d in lists.get("deals") or [] if d["symbol"] in apos]
    stock_rows = [r for r in rows if set(_syms(r)) & set(apos)]
    high = [r for r in stock_rows if r["level"] == "high"]
    with_news = {s for r in stock_rows for s in _syms(r) if s in apos}
    p = [f'<div class="band"><div class="wordmark"><i></i>Finingale<span>Daily Position Brief</span></div>'
         f'<div class="date">{now:%A %d %B %Y}</div></div>']
    if sample:
        p.append('<div class="sample">Sample data: illustrative filings and headlines for testing only.</div>')
    p.append(f"<h1>{e(account)}</h1>")
    p.append(f'<div class="period">Filings and market news from {since.astimezone(IST):%d %b %Y, %H:%M} to '
             f'{now:%d %b %Y, %H:%M} IST, matched to {len(apos)} holding{"s" if len(apos) != 1 else ""}.</div>')
    kpis = [(len(high), "High-importance items", bool(high)), (len(stock_rows), "Items on holdings", False),
            (f"{len(with_news)}/{len(apos)}", "Holdings with news", False), (len(events), "Events in the next 14 days", False)]
    p.append('<div class="kpis">' + "".join(f'<div class="kpi{" alert" if a else ""}"><b>{v}</b><span>{l}</span></div>'
                                          for v, l, a in kpis) + "</div>")

    tk = takeaways or []
    take = ('<ul class="take">' + "".join(f"<li>{e(t)}</li>" for t in tk) + "</ul>") if tk else \
        '<div class="empty">Nothing new on these holdings since the last report.</div>'
    if prices:
        d1 = [c["d1_pct"] for s, c in prices.items() if s in apos and c.get("d1_pct") is not None]
        up, down = sum(v > 0 for v in d1), sum(v < 0 for v in d1)
        heat = (_heatmap(apos, prices) + f'<div class="legend" style="margin-top:7px">{up} up · {down} down'
                + (f' · average {_pct(sum(d1) / len(d1), False)}' if d1 else "") + "</div>" + _month_bars(apos, prices))
    else:
        heat = '<div class="empty">Prices not available.</div>'
    as_of = max(((c.get("as_of") or "") for c in prices.values()), default="")
    p.append(f'<div class="row2"><div class="card"><h3>Key takeaways</h3>{take}</div>'
             f'<div class="card"><h3>Day move<small>last close{(" " + e(as_of)) if as_of else ""}</small></h3>{heat}</div></div>')
    p.append(f'<div class="card"><h3>Next two weeks<small>results, record dates and board meetings for these holdings</small></h3>'
             f'{_calendar(events, apos, now, since)}</div>')
    p.append(f'<div class="row2b"><div class="card"><h3>Activity by holding</h3>{_activity(apos, stock_rows)}</div>'
             f'<div class="card"><h3>Holdings by company size<small>AMFI list</small></h3>{_donut(apos, amfi)}</div></div>')

    order = sorted(apos.values(), key=lambda q: (
        min([RANK[r["level"]] for r in stock_rows if q.symbol in _syms(r)] or [9]), q.symbol))
    active = [q for q in order if q.symbol in with_news]
    quiet = [q.symbol for q in order if q.symbol not in with_news]
    if active:
        p.append('<h2 class="pb">Holdings<small>most important first</small></h2>')
        for q in active:
            mine = sorted([r for r in stock_rows if q.symbol in _syms(r)], key=lambda r: (RANK[r["level"]], r["published"]))
            p.append(_stock_card(q, mine, prices.get(q.symbol), amfi.get(q.symbol) or {}, ban,
                                 [d for d in deals if d["symbol"] == q.symbol], vol.get(q.symbol),
                                 surveillance.get(q.symbol, "")))
    if quiet:
        p.append(f'<h2>No new filings or news<small>{len(quiet)} holding{"s" if len(quiet) != 1 else ""}</small></h2>'
                 f'<div class="card">{_quiet_table(quiet, prices, amfi, vol, surveillance)}</div>')

    if deals:
        p.append('<h2>Bulk and block deals<small>previous session, NSE</small></h2><div class="card"><table><tr><th>Stock</th>'
                 '<th>Type</th><th>Client</th><th>Side</th><th class="n">Shares</th><th class="n">Price (Rs)</th><th class="n">Value (Rs cr)</th></tr>'
                 + "".join(f'<tr><td class="sym">{e(d["symbol"])}</td><td>{e(d["kind"])}</td><td>{e(d["client"])}</td><td>{e(d["side"])}</td>'
                           f'<td class="n">{inr(d["qty"])}</td><td class="n">{d["price"]:,.2f}</td>'
                           f'<td class="n">{d["value_cr"]:,.1f}</td></tr>' if d.get("price") else
                           f'<tr><td class="sym">{e(d["symbol"])}</td><td>{e(d["kind"])}</td><td>{e(d["client"])}</td><td>{e(d["side"])}</td>'
                           f'<td class="n">{inr(d["qty"])}</td><td class="n">n/a</td><td class="n">n/a</td></tr>' for d in deals)
                 + "</table></div>")

    for b in sorted({q.book for q in apos.values() if q.book}):
        sec = [r for r in rows if f"@SECTOR:{b}" in _syms(r)]
        if sec:
            p.append(f'<h2>Sector news<small>{e(b)}</small></h2><div class="card"><div class="items" style="padding:0">{_news(sec, 10)}</div></div>')
    mkt = [r for r in rows if "@MARKET" in _syms(r)]
    flow = ""
    if flows:
        def cr(v):
            return f'<b style="color:{UP if v >= 0 else DOWN}">{"+" if v >= 0 else "-"}Rs {abs(v):,.0f} cr</b>'
        flow = (f'<div class="it" style="background:#F2FAF5;border-radius:8px;padding:7px 10px;margin-bottom:4px">'
                f'<b>Institutional flows</b>{(" · " + e(flows["date"])) if flows.get("date") else ""}: '
                f'FII/FPI net {cr(flows["fii"])} · DII net {cr(flows["dii"])} <span class="muted">(NSE provisional)</span></div>')
    if mkt or flow:
        p.append(f'<h2>Market news</h2><div class="card"><div class="items" style="padding:0">{flow}{_news(mkt, 12)}</div></div>')

    p.append("<h2>Upcoming events<small>next 14 days</small></h2>")
    if events:
        p.append('<div class="card"><table><tr><th>Date</th><th>Holding</th><th>Event</th><th>Detail</th></tr>' + "".join(
            f'<tr><td class="t">{fmt_day(dt.date.fromisoformat(r["event_date"]))}</td>'
            f'<td class="sym">{e(", ".join(s for s in _syms(r) if s in apos))}</td><td>{e(r["label"])}</td>'
            f'<td>{_link(r, e(rule_summary(r) or tidy(r["subject"])[:200]))}</td></tr>' for r in events) + "</table></div>")
    else:
        p.append('<div class="empty">No board meetings or record dates announced for these holdings.</div>')

    p.append('<div class="note"><b>Method.</b> Filings come from NSE corporate announcement feeds; news from Indian business '
             'publications. Items are matched to holdings by NSE symbol and company name, ranked by type, and repeated '
             'coverage of one story is shown once. Summaries and key takeaways are written by fixed rules from the filing '
             'text and exchange data, without AI, and contain only figures that appear in the source. Every link was opened '
             'when this report was made; where an NSE document did not open, the company\'s NSE page is linked instead. '
             'The calendar shows events companies have announced; results dates appear once the board meeting notice is '
             'filed. F&amp;O ban, bulk and block deals, surveillance lists, FII and DII flows and volume and delivery figures are NSE\'s daily data; a volume or delivery flag compares the last session with the previous 20. Filings filed on both NSE and BSE are shown once. Prices are Yahoo Finance daily closes, '
             'which are unofficial and may be delayed; company size follows the AMFI list (top 100 large cap, 101 to 250 '
             'mid cap). Times are IST.<br><b>Disclaimer.</b> This brief summarises published information. It is not '
             f'investment advice or a recommendation to trade. Prepared by Finingale on {now:%d %b %Y} at {now:%H:%M} IST.</div>')

    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{e(account)}: Daily Position Brief {now:%d %b %Y}</title><style>{CSS}</style></head><body>{"".join(p)}</body></html>')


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
                page.emulate_media(media="print")
                page.pdf(path=out, format="A4", print_background=True, prefer_css_page_size=True,
                         display_header_footer=True, header_template="<div></div>",
                         footer_template=(
                             '<div style="width:100%;font-size:7.5pt;color:#7a848e;padding:0 13mm;'
                             'font-family:Segoe UI,Roboto,Arial,sans-serif;display:flex;justify-content:space-between">'
                             f'<span>Finingale · Daily Position Brief · {e(label)}</span>'
                             '<span>Page <span class="pageNumber"></span> of <span class="totalPages"></span></span></div>'))
            except Exception as ex:
                problems.append(f"PDF failed for {label}: {ex}")
        browser.close()
    return problems
