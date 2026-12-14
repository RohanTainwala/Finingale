"""The morning report: one per account, as an email-ready HTML page (also
fine to print or save as PDF) and a plain-text version."""
from __future__ import annotations

import datetime as dt
import html
import json

from .classify import cluster
from .sources import IST
from .style import tidy

RANK = {"high": 0, "medium": 1, "low": 2}
C = {"ink": "#14202b", "muted": "#5d6874", "line": "#e3e6ea", "bg": "#f4f5f7", "brand": "#0b3d5c",
     "high": "#c62828", "medium": "#d97706", "low": "#9aa3ad", "chip": "#eef1f4"}
e = html.escape


def _syms(r):
    return json.loads(r["symbols"])


def _t(r):
    return dt.datetime.fromisoformat(r["published"]).astimezone(IST)


def _item_html(r, dupes):
    dot = f'<span style="display:inline-block;width:9px;height:9px;border-radius:50%;background:{C[r["level"]]};margin-right:6px"></span>'
    subj = (f'<a href="{e(r["url"])}" style="color:{C["ink"]};text-decoration:none">{e(tidy(r["subject"]))}</a>'
            if r["url"] else e(tidy(r["subject"])))
    src = e(r["feed"]) + (f" · +{len(dupes)} similar" if dupes else "")
    summary = (f'<div style="margin:4px 0 0;padding-left:8px;border-left:3px solid {C["brand"]};font-size:13px">'
               f'{e(r["summary"])}</div>') if r["summary"] else ""
    return (f'<tr><td style="padding:9px 0;border-top:1px solid {C["line"]}">'
            f'<div style="font-size:12px;color:{C["muted"]}">{dot}{_t(r):%d %b, %H:%M} IST · <b style="color:{C["ink"]}">{e(r["label"])}</b></div>'
            f'<div style="font-size:15px;line-height:1.4;margin-top:2px">{subj}</div>{summary}'
            f'<div style="font-size:12px;color:{C["muted"]};margin-top:2px">{src}</div></td></tr>')


def _section(title, sub, body):
    subtitle = ""
    if sub:
        subtitle = ' <span style="font-weight:400;color:%s;font-size:13px">%s</span>' % (C["muted"], sub)
    return (f'<h2 style="font-size:16px;margin:26px 0 2px;color:{C["ink"]}">{title}{subtitle}</h2>'
            f'<table role="presentation" style="width:100%;border-collapse:collapse">{body}</table>')


def build_report(account: str, apos: dict, rows: list, events: list, now: dt.datetime,
                 since: dt.datetime, sample: bool = False) -> tuple[str, str]:
    """Returns (html, text) for one account."""
    stock_rows = [r for r in rows if set(_syms(r)) & set(apos)]
    high = [r for r in stock_rows if r["level"] == "high"]
    with_news = {s for r in stock_rows for s in _syms(r) if s in apos}
    period = f"{since.astimezone(IST):%a %d %b %H:%M} to {now:%a %d %b %H:%M} IST"

    parts, text = [], [f"FININGALE · DAILY POSITION BRIEF", f"{account} · {now:%A %d %B %Y}", f"Covering {period}", ""]
    if sample:
        parts.append(f'<div style="background:#fff4e0;border:1px solid #f1c27d;border-radius:8px;padding:8px 12px;'
                     f'margin-bottom:14px;font-size:13px">⚠️ SAMPLE DATA: made-up filings and headlines for testing.</div>')
        text.insert(0, "SAMPLE DATA: made-up filings and headlines for testing.\n")
    parts.append(
        f'<div style="font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:{C["muted"]}">Finingale · Daily position brief</div>'
        f'<div style="font-size:24px;font-weight:700;margin:4px 0 2px">{e(account)}</div>'
        f'<div style="font-size:14px;color:{C["muted"]}">{now:%A %d %B %Y} · covering {e(period)}</div>'
        f'<table role="presentation" style="width:100%;border-collapse:collapse;margin-top:16px"><tr>'
        + "".join(f'<td style="width:33%;padding:10px;background:{C["bg"]};border-radius:8px;text-align:center">'
                  f'<div style="font-size:22px;font-weight:700;color:{col}">{n}</div>'
                  f'<div style="font-size:12px;color:{C["muted"]}">{lbl}</div></td>'
                  + ("<td style='width:8px'></td>" if i < 2 else "")
                  for i, (n, lbl, col) in enumerate([
                      (len(high), "high-importance items", C["high"]),
                      (len(stock_rows), "items on your stocks", C["ink"]),
                      (f"{len(with_news)}/{len(apos)}", "holdings with news", C["ink"])]))
        + "</tr></table>")
    text.append(f"{len(high)} high-importance items · {len(stock_rows)} items on your stocks · "
                f"{len(with_news)}/{len(apos)} holdings with news")

    # Key items first, so a reader who only skims sees what matters.
    if high:
        body = "".join(_item_html(r, d) for r, d in cluster(sorted(high, key=lambda r: r["published"], reverse=True)))
        parts.append(_section("Key items", "high importance, all holdings", body))
        text += ["", "KEY ITEMS"] + [f"• {', '.join(s for s in _syms(r) if s in apos)}: {r['label']}: {r['subject']}"
                                     for r, _ in cluster(high)]

    order = sorted(apos.values(), key=lambda p: (
        min([RANK[r["level"]] for r in stock_rows if p.symbol in _syms(r)] or [9]), p.symbol))
    quiet = []
    for p in order:
        mine = sorted([r for r in stock_rows if p.symbol in _syms(r)], key=lambda r: (RANK[r["level"]], r["published"]))
        if not mine:
            quiet.append(p.symbol)
            continue
        routine = [r for r in mine if r["level"] == "low"]
        main = cluster([r for r in mine if r["level"] != "low"])
        body = "".join(_item_html(r, d) for r, d in main)
        if routine:
            body += (f'<tr><td style="padding:8px 0;border-top:1px solid {C["line"]};font-size:13px;color:{C["muted"]}">'
                     f'plus {len(routine)} routine filing(s): {e("; ".join(sorted({r["label"] for r in routine})))}</td></tr>')
        sub = f"{e(p.company)}" + (f" · {e(p.label)}" if p.label else "")
        parts.append(_section(e(p.symbol), sub, body))
        text += ["", f"── {p.symbol} · {p.company}" + (f" · {p.label}" if p.label else "")]
        for r, d in main:
            text.append(f"[{r['level'].upper()}] {_t(r):%d %b %H:%M} · {r['label']} · {r['subject']}")
            if r["summary"]:
                text.append(f"    {r['summary']}")
            text.append(f"    {r['feed']}{f' (+{len(d)} similar)' if d else ''} {r['url'] or ''}".rstrip())
        if routine:
            text.append(f"    plus {len(routine)} routine filing(s)")

    books = sorted({p.book for p in apos.values() if p.book})
    for b in books:
        sec = [r for r in rows if f"@SECTOR:{b}" in _syms(r)]
        if sec:
            parts.append(_section(f"Sector · {e(b)}", "",
                                  "".join(_item_html(r, d) for r, d in cluster(sorted(sec, key=lambda r: r["published"], reverse=True))[:10])))
            text += ["", f"── SECTOR · {b}"] + [f"• {r['subject']}  {r['url'] or ''}".rstrip() for r, _ in cluster(sec)[:10]]
    mkt = [r for r in rows if "@MARKET" in _syms(r)]
    if mkt:
        parts.append(_section("Market", "",
                              "".join(_item_html(r, d) for r, d in cluster(sorted(mkt, key=lambda r: r["published"], reverse=True))[:12])))
        text += ["", "── MARKET"] + [f"• {r['subject']}  {r['url'] or ''}".rstrip() for r, _ in cluster(mkt)[:12]]

    if events:
        body = "".join(
            f'<tr><td style="padding:8px 0;border-top:1px solid {C["line"]};width:90px;font-weight:700;vertical-align:top">'
            f'{dt.date.fromisoformat(r["event_date"]):%a %d %b}</td>'
            f'<td style="padding:8px 0;border-top:1px solid {C["line"]}"><b>{e(", ".join(s for s in _syms(r) if s in apos))}</b> · '
            f'{e(r["label"])}<div style="font-size:13px;color:{C["muted"]}">{e(r["subject"][:200])}</div></td></tr>'
            for r in events)
        parts.append(_section("Coming up", "next 14 days", body))
        text += ["", "── COMING UP"] + [f"• {dt.date.fromisoformat(r['event_date']):%a %d %b}: "
                                       f"{', '.join(s for s in _syms(r) if s in apos)}: {r['label']}" for r in events]
    if quiet:
        parts.append(f'<p style="font-size:13px;color:{C["muted"]};margin-top:22px">No filings or news: {e(", ".join(quiet))}</p>')
        text += ["", "No filings or news: " + ", ".join(quiet)]

    foot = ("Sources: NSE corporate filings and public market news. This brief summarises published "
            "information and is not investment advice.")
    parts.append(f'<p style="font-size:12px;color:{C["muted"]};line-height:1.45;margin-top:26px;border-top:1px solid {C["line"]};'
                 f'padding-top:12px">{e(foot)}<br>Prepared by Finingale · {now:%d %b %Y %H:%M} IST</p>')
    text += ["", foot]

    page = (f'<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{e(account)}: daily brief {now:%d %b %Y}</title></head>'
            f'<body style="margin:0;background:{C["bg"]}"><div style="padding:20px 10px;font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;color:{C["ink"]}">'
            f'<div style="max-width:680px;margin:0 auto;background:#fff;border:1px solid {C["line"]};border-radius:12px;padding:24px 20px">'
            + "".join(parts) + "</div></div></body></html>")
    return page, "\n".join(text)
