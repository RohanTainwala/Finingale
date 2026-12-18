"""Finingale Desk Monitor

    python run.py --watch --serve      # run all day: refresh, alert, serve the dashboard
    python run.py --once               # one refresh cycle (good for cron / Task Scheduler)
    python run.py --brief daily        # send a digest now (daily | pre_open | close)
    python run.py --check-feeds        # test every news/filing source and report

  Next-morning reports mode (simplest):
    python run.py --collect            # every 30 min through the day: store all filings & news
    python run.py --reports            # each morning: one report per account from the EOD positions
    python run.py --once --fixture sample_data --now "2026-11-03 14:30" --no-alerts   # offline demo
"""
from __future__ import annotations

import argparse
import datetime as dt
import functools
import hashlib
import http.server
import json
import html
import os
import re
import secrets
import sys
import threading
import time

import yaml

from desk.sources import Fetcher, collect, IST
from desk.positions import load_master, load_positions, by_account, unique_by_symbol, _account_files
from desk.classify import Matcher, Topics, classify, cluster, event_date, LEVEL_RANK
from desk.store import Store
from desk.summarise import summarise
from desk.dashboard import build
from desk.alerts import send, fmt_item, desk_channels, send_html_email

HERE = os.path.dirname(os.path.abspath(__file__))
# FININGALE_QUIET=1 (set by the GitHub workflows, whose logs are public): never
# print account names, symbols or sheet contents; counts only.
QUIET = os.environ.get("FININGALE_QUIET") == "1"


def show_issues(items, what="positions-sheet issue(s)"):
    """Print problems in full on a private machine, as a count in public logs."""
    if not items:
        return
    if QUIET:
        print(f"  {len(items)} {what}: details are on finingale.com/briefs")
    else:
        for w in items:
            print(f"  ⚠ {w}")
ALERT_MAX_AGE_H = 6   # never alert on anything older than this (e.g. a newly added stock's history)


def load_cfg(path):
    with open(path) as f:
        return yaml.safe_load(f)


def get_master(cfg, fetcher, data_dir):
    cache = os.path.join(data_dir, "EQUITY_L.csv")
    fresh = os.path.exists(cache) and time.time() - os.path.getmtime(cache) < 86400
    if not fresh:
        try:
            raw = fetcher.get(cfg["equity_master_url"], "equity master")
            if b"SYMBOL" in raw[:200].upper():
                open(cache, "wb").write(raw)
        except Exception as e:
            print(f"  equity master download failed ({e}); using cached copy")
    if not os.path.exists(cache):
        # NSE's file unreachable (some cloud servers are blocked): use the AMFI list the
        # Finingale scanner publishes, which covers every NSE and BSE company.
        from desk.market import amfi_list, master_from_amfi
        amfi = amfi_list(getattr(fetcher, "fixture_dir", None), os.path.join(data_dir, "amfi-mcap.csv"))
        if amfi:
            print("  using the AMFI company list (NSE's list was not reachable)")
            return master_from_amfi(amfi)
        raise SystemExit("No company list available. Check internet access to nseindia.com or finingale.com.")
    return load_master(open(cache, "rb").read())


def positions_path(cfg):
    """The positions sheet (CSV or Excel, or a folder of them)."""
    return os.path.join(HERE, cfg["positions_file"])


def hidden(cfg):
    return bool((cfg.get("privacy") or {}).get("hide_positions", False))


def file_hash(path):
    return hashlib.sha1(open(path, "rb").read()).hexdigest() if os.path.exists(path) else ""


def _line(r, dupes):
    t = dt.datetime.fromisoformat(r["published"]).astimezone(IST)
    icon = {"high": "🔴", "medium": "🟠"}.get(r["level"], "⚪")
    out = [f"{icon} {t:%d %b %H:%M} · {r['label']} · {r['subject'][:220]}"]
    if r["summary"]:
        out.append(f"   ↳ {r['summary']}")
    src = r["feed"] + (f" (+{len(dupes)} more: {', '.join(sorted({d['feed'].split(' · ')[-1] for d in dupes}))[:120]})"
                       if dupes else "")
    out.append(f"   {src}" + (f" · {r['url']}" if r["url"] else ""))
    return out


def daily_digest(store, positions, now, since, cfg=None):
    """Next-day digest: everything on every position since the last digest,
    grouped by stock, most important first; then market and sector news."""
    cfg = cfg or {}
    rows_all = store.recent(since)
    rank = {"high": 0, "medium": 1, "low": 2}
    syms = lambda r: json.loads(r["symbols"])
    stock_rows = [r for r in rows_all if any(s in positions for s in syms(r))]
    who = cfg.get("_account")
    L = [f"📰 Daily digest{' · ' + who if who else ''} · {now:%a %d %b %Y}",
         f"Filings and news on your {len(positions)} positions since "
         f"{since.astimezone(IST):%a %d %b %H:%M} IST: {len(stock_rows)} items "
         f"({sum(r['level'] == 'high' for r in stock_rows)} high)."]
    order = sorted(positions.values(), key=lambda p: (
        min([rank[r["level"]] for r in stock_rows if p.symbol in syms(r)] or [9]), p.symbol))
    quiet = []
    for p in order:
        mine = sorted([r for r in stock_rows if p.symbol in syms(r)],
                      key=lambda r: (rank[r["level"]], r["published"]))
        if not mine:
            quiet.append(p.symbol)
            continue
        L += ["", f"━━ {p.symbol} · {p.company} · {p.label}"]
        routine = [r for r in mine if r["level"] == "low"]
        for r, dupes in cluster([r for r in mine if r["level"] != "low"]):
            L += _line(r, dupes)
        if routine:
            L.append(f"⚪ plus {len(routine)} routine filing(s): " + "; ".join(sorted({r['label'] for r in routine})))

    # Sector news for each book, then market-wide news
    cap = (cfg.get("market_news") or {}).get("max_per_digest", 15)
    books = sorted({p.book for p in positions.values() if p.book})
    for b in books:
        sec = [r for r in rows_all if f"@SECTOR:{b}" in syms(r)]
        if sec:
            L += ["", f"━━ SECTOR · {b}"]
            for r, dupes in cluster(sorted(sec, key=lambda r: (rank[r["level"]], r["published"])))[:cap]:
                L += _line(r, dupes)
    mkt = [r for r in rows_all if "@MARKET" in syms(r)]
    if mkt:
        L += ["", "━━ MARKET"]
        for r, dupes in cluster(sorted(mkt, key=lambda r: (rank[r["level"]], r["published"])))[:cap]:
            L += _line(r, dupes)

    ev = store.upcoming(now.date(), days=7)
    if ev:
        L += ["", "━━ COMING UP (7 days)"] + [
            f"• {dt.date.fromisoformat(r['event_date']):%a %d %b}: {', '.join(syms(r))}: {r['label']}"
            for r in ev[:20]]
    if quiet:
        L += ["", "No filings or news: " + ", ".join(quiet)]
    L += ["", "Sources: NSE corporate filings (official), news feeds and news APIs. Factual information only."]
    return "\n".join(L)


def brief_text(kind, store, positions, now, since=None, cfg=None):
    today = now.date()
    if kind == "daily":
        return daily_digest(store, positions, now, since or now - dt.timedelta(days=1), cfg)
    if kind == "pre_open":
        since = dt.datetime.combine(today - dt.timedelta(days=1), dt.time(16, 0), IST)
        if today.weekday() == 0:  # Monday: since Friday's close
            since -= dt.timedelta(days=2)
        title = f"☀️ Pre-open brief · {today:%a %d %b}"
    else:
        since = dt.datetime.combine(today, dt.time(0, 0), IST)
        title = f"🔔 Close brief · {today:%a %d %b}"
    rows = [r for r in store.recent(since) if any(s in positions for s in json.loads(r["symbols"]))]
    high = [r for r in rows if r["level"] == "high"]
    med = [r for r in rows if r["level"] == "medium"]
    touched = {s for r in rows for s in json.loads(r["symbols"])}
    L = [title, f"{len(rows)} filings/news items for your book ({len(high)} high, {len(med)} medium) "
                f"{'since the last close' if kind == 'pre_open' else 'today'}."]
    if high:
        L += ["", "HIGH"] + [fmt_item(r, positions) for r in high[:15]]
    if med:
        L += ["", "MEDIUM"] + [f"• {', '.join(json.loads(r['symbols']))}: {r['label']}: {r['subject'][:140]}"
                               for r in med[:20]]
    ev = store.upcoming(today, days=7)
    if ev:
        L += ["", "COMING UP (7 days)"] + [
            f"• {dt.date.fromisoformat(r['event_date']):%a %d %b}: {', '.join(json.loads(r['symbols']))}: {r['label']}"
            for r in ev[:15]]
    quiet = sorted(set(positions) - touched)
    if quiet:
        L += ["", "Quiet: " + ", ".join(quiet)]
    return "\n".join(L)


def load_accounts(cfg):
    path = os.path.join(HERE, cfg.get("accounts_file", "accounts.yaml"))
    if not os.path.exists(path):
        return {}, True
    with open(path) as f:
        a = yaml.safe_load(f) or {}
    return a.get("accounts") or {}, a.get("desk_copy", True)


def dashboard_secret(data_dir):
    p = os.path.join(data_dir, "dashboard_secret.txt")
    if not os.path.exists(p):
        open(p, "w").write(secrets.token_hex(16))
    return open(p).read().strip()


def account_slug(secret, account):
    return hashlib.sha256(f"{secret}:{account}".encode()).hexdigest()[:16]


def rows_for_account(rows, apos, acfg):
    """Only what concerns this account: its stocks, its books' sectors, and
    (if enabled) market-wide news. Nothing about other accounts' holdings."""
    books = {p.book for p in apos.values() if p.book}
    allowed = set(apos) | {f"@SECTOR:{b}" for b in books if acfg.get("sector_news", True)}
    if acfg.get("market_news", True):
        allowed.add("@MARKET")
    out = []
    for r in rows:
        tags = [t for t in json.loads(r["symbols"]) if t in allowed]
        if tags:
            # Drop tags for stocks this account doesn't hold, so an article that
            # names several stocks never reveals another account's holdings.
            d = dict(r)
            d["symbols"] = json.dumps(tags)
            out.append(d)
    return out


class _View:
    """Store wrapper that only returns one account's items (for its digest)."""
    def __init__(self, store, apos, acfg):
        self.s, self.apos, self.acfg = store, apos, acfg

    def recent(self, since):
        return rows_for_account(self.s.recent(since), self.apos, self.acfg)

    def upcoming(self, today, days=14):
        return [r for r in self.s.upcoming(today, days) if set(json.loads(r["symbols"])) & set(self.apos)]


def write_page(path, html):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path + ".tmp", "w", encoding="utf-8").write(html)
    os.replace(path + ".tmp", path)


def cycle(cfg, args, store, fetcher, state):
    now = (dt.datetime.strptime(args.now, "%Y-%m-%d %H:%M").replace(tzinfo=IST)
           if args.now else dt.datetime.now(IST))
    data_dir = os.path.join(HERE, "data")
    master = get_master(cfg, fetcher, data_dir)
    pos_path = positions_path(cfg)
    positions, warnings = load_positions(pos_path, master)
    if args.fixture:
        warnings.insert(0, "SAMPLE DATA: made-up filings and headlines from the sample_data folder, for testing only.")
    accounts = by_account(positions)
    acct_cfg, desk_copy = load_accounts(cfg)
    book = unique_by_symbol(positions)          # every stock held by any account
    pmap = {p.symbol: p for p in book}
    matcher = Matcher(book)
    topics = Topics(cfg, {p.book for p in positions if p.book})

    def tags_for(it):
        """Held stocks first; otherwise sector or market-wide news (if it matches)."""
        return matcher.match(it) or topics.tag(it)

    # Positions changed? Re-match stored history to the new book.
    h = hashlib.sha1(b"".join(file_hash(f).encode() for _, f in _account_files(pos_path))).hexdigest()
    if h != store.get_state("positions_hash"):
        def symbols_for(r):
            if r["source"] in ("nse", "bse") and r["symbol"]:
                return [r["symbol"]] if r["symbol"] in pmap else []
            from desk.sources import Item
            fake = Item(r["id"], r["source"], "", "", r["symbol"] or "", "", r["subject"], r["text"], "", now)
            return tags_for(fake)
        store.rematch(symbols_for)
        store.set_state("positions_hash", h)
        print(f"  positions loaded: {len(positions)} positions, {len(book)} stocks, {len(accounts)} accounts")

    items, health = collect(cfg, fetcher, [p.company for p in book], list(pmap))
    new = 0
    for it in items:
        lvl, label = classify(it)
        new += store.add(it, lvl, label, tags_for(it), event_date(it), now)

    if cfg.get("ai_summaries"):
        for r in store.needs_summary(limit=10):
            s = summarise(r, cfg.get("ai_model", "claude-haiku-4-5-20251001"))
            store.set_summary(r["id"], s or "")

    def targets():
        """(name, positions, channels, options) for each recipient."""
        out = [(a, apos, acct_cfg.get(a) or {}, acct_cfg.get(a) or {}) for a, apos in sorted(accounts.items())]
        if desk_copy:
            out.append(("Desk (all accounts)", pmap, desk_channels(cfg), {}))
        return out

    # Instant alerts: each account only gets items on its own stocks
    levels = [l for l, n in LEVEL_RANK.items() if n >= LEVEL_RANK[cfg.get("alert_level", "high")]]
    pending = store.unalerted(levels)
    fresh = [r for r in pending if now - dt.datetime.fromisoformat(r["published"]) <= dt.timedelta(hours=ALERT_MAX_AGE_H)]
    if fresh and not args.no_alerts and cfg.get("instant_alerts", True):
        for name, apos, chans, _ in targets():
            mine = [r for r in fresh if set(json.loads(r["symbols"])) & set(apos)]
            if mine:
                errs = send("\n\n".join(fmt_item(r, apos) for r in mine), chans,
                            subject=f"{name}: {len(mine)} new item(s)")
                for e in errs:
                    print(f"  alert to {name} failed: {e}")
    store.mark_alerted([r["id"] for r in pending])

    # Scheduled briefs / daily digest, per account
    for kind, at in (cfg.get("briefs") or {}).items():
        hh, mm = map(int, str(at).split(":"))
        if not (now.weekday() < 5 and (now.hour, now.minute) >= (hh, mm)):
            continue
        for name, apos, chans, opts in targets():
            key = f"brief_{kind}_{name}_{now.date()}"
            if store.get_state(key):
                continue
            since = None
            if kind == "daily":  # everything since this account's previous digest (covers weekends)
                last = store.get_state(f"last_daily_{name}")
                since = dt.datetime.fromisoformat(last) if last else now - dt.timedelta(days=1)
            if (now.hour * 60 + now.minute) - (hh * 60 + mm) <= 60 and not args.no_alerts:
                view = _View(store, apos, opts)
                text = brief_text(kind, view, apos, now, since, {**cfg, "_account": name})
                errs = send(text, chans, subject=f"{name}: daily digest · {now:%d %b}" if kind == "daily"
                            else f"{name}: {kind.replace('_', '-')} brief")
                for e in errs:
                    print(f"  digest to {name} failed: {e}")
            store.set_state(key, "sent")
            if kind == "daily":
                store.set_state(f"last_daily_{name}", now.isoformat())

    # Dashboards: one combined desk view, plus one private page per account
    keep = cfg.get("dashboard", {}).get("keep_days", 14)
    rows = store.recent(now - dt.timedelta(days=7))
    events = store.upcoming(now.date(), days=14)
    out_dir = os.path.join(HERE, cfg.get("dashboard", {}).get("output_dir", "out"))
    refresh = min(int(state["interval"] * 60) if state.get("interval") else 120, 120)
    write_page(os.path.join(out_dir, "index.html"),
               build(positions, rows, events, warnings, health, now, refresh, title="All accounts"))
    secret, links = dashboard_secret(data_dir), []
    for name, apos in sorted(accounts.items()):
        opts = acct_cfg.get(name) or {}
        slug = account_slug(secret, name)
        aw = [w for w in warnings if f"({name})" in w or w.startswith("SAMPLE")]
        write_page(os.path.join(out_dir, "a", slug, "index.html"),
                   build(list(apos.values()), rows_for_account(rows, apos, opts),
                         [e for e in events if set(json.loads(e["symbols"])) & set(apos)],
                         aw, health, now, refresh, title=name))
        links.append(f"{name}: /a/{slug}/")
    open(os.path.join(data_dir, "dashboard_links.txt"), "w", encoding="utf-8").write(
        "Private dashboard address for each account (add after http://<this-machine>:8080)\n"
        + "\n".join(links) + "\n")

    store.prune(now - dt.timedelta(days=keep))
    store.commit()
    ok = sum(str(v).startswith("ok") for v in health.values())
    print(f"[{now:%H:%M:%S} IST] {len(accounts)} accounts · {len(book)} stocks · {new} new items · "
          f"{len(fresh)} alerts · sources {ok}/{len(health)} ok")
    show_issues(warnings)
    return now


# ---------------------------------------------------------------- next-morning reports mode
def _now(args):
    return (dt.datetime.strptime(args.now, "%Y-%m-%d %H:%M").replace(tzinfo=IST)
            if args.now else dt.datetime.now(IST))


def _taggers(cfg, positions):
    book = unique_by_symbol(positions)
    matcher = Matcher(book)
    topics = Topics(cfg, {p.book for p in positions if p.book})
    pmap = {p.symbol: p for p in book}
    return (lambda it: matcher.match(it) or topics.tag(it)), pmap


def run_collect(cfg, args, store, fetcher):
    """Collects every filing and headline. Needs no positions: run it every
    30 minutes through the day so nothing scrolls off the exchange's feeds."""
    now = _now(args)
    positions = []
    if hidden(cfg):
        pass  # never read positions while collecting
    else:
        try:
            positions = load_positions(positions_path(cfg),
                                       get_master(cfg, fetcher, os.path.join(HERE, "data")))[0]
        except BaseException as e:  # no positions yet, or master list unavailable: still collect
            print(f"  (collecting without positions: {e})")
    tags_for, pmap = _taggers(cfg, positions)
    items, health = collect(cfg, fetcher, [p.company for p in pmap.values()], list(pmap), bse_maps(cfg, args, fetcher))
    new = 0
    for it in items:
        lvl, label = classify(it)
        new += store.add(it, lvl, label, tags_for(it) if positions else [], event_date(it), now)
    store.set_state("last_collect", now.isoformat())
    store.set_state("last_health", json.dumps(health))
    store.prune(now - dt.timedelta(days=cfg.get("dashboard", {}).get("keep_days", 14)))
    store.commit()
    ok = sum(str(v).startswith("ok") for v in health.values())
    print(f"[{now:%d %b %H:%M} IST] collected {len(items)} items ({new} new) · sources {ok}/{len(health)} ok")
    for k, v in health.items():
        if not str(v).startswith("ok"):
            print(f"  ✗ {k}: {v}")
    return 0


def _unique_events(evs):
    """One calendar entry per stock, date and kind of event, whichever exchange or feed it came from."""
    seen, out = set(), []
    for r in evs:
        t = f"{r['label']} {r['subject']} {r['text']}".lower()
        kind = "results" if "result" in t else r["category"]
        key = (r["symbols"], r["event_date"], kind)
        if key not in seen:
            seen.add(key)
            out.append(r)
    return out


def bse_maps(cfg, args, fetcher) -> tuple[dict, dict]:
    """(BSE scrip code -> NSE symbol by ISIN, BSE ticker -> NSE symbol from the AMFI list).
    Empty when BSE is switched off or its company list can't be read."""
    if not (cfg.get("bse") or {}).get("enabled"):
        return {}, {}
    try:
        from desk.market import amfi_list
        from desk.sources import bse_code_map
        data = os.path.join(HERE, "data")
        amfi = amfi_list(getattr(args, "fixture", None), os.path.join(data, "amfi-mcap.csv"))
        slugs = {str(v["bse"]).strip().upper(): sym for sym, v in amfi.items() if str(v.get("bse") or "").strip()}
        codes = bse_code_map(fetcher, get_master(cfg, fetcher, data), os.path.join(data, "bse-scrips.json"))
        return codes, slugs
    except BaseException:
        return {}, {}


def _slug(name):
    return re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-") or "account"


def run_reports(cfg, args, store, fetcher):
    """Matches everything collected since the last report to the latest
    end-of-day positions and writes one report per account."""
    from desk.report import build_report
    now = _now(args)
    master = get_master(cfg, fetcher, os.path.join(HERE, "data"))
    positions, warnings = load_positions(positions_path(cfg), master)
    if not positions:
        print("No positions found: upload the end-of-day positions sheet first.")
        show_issues(warnings)
        return 1
    tags_for, pmap = _taggers(cfg, positions)
    if hidden(cfg) and any(a.get("enabled") for a in cfg.get("news_apis", [])):
        # News APIs need the symbols: query them now, in memory, instead of during collection.
        api_items, _ = collect({**cfg, "feeds": [], "press_feeds": [], "private_mode": True}, fetcher, [], list(pmap))
        for it in api_items:
            lvl, label = classify(it)
            store.add(it, lvl, label, [], event_date(it), now)

    def symbols_for(r):
        if r["source"] in ("nse", "bse") and r["symbol"]:
            return [r["symbol"]] if r["symbol"] in pmap else []
        from desk.sources import Item
        return tags_for(Item(r["id"], r["source"], "", "", r["symbol"] or "", "", r["subject"], r["text"], "", now))
    store.rematch(symbols_for)  # always match against tonight's positions

    if cfg.get("ai_summaries"):
        for r in store.needs_summary(limit=40):
            sm = summarise(r, cfg.get("ai_model", "claude-haiku-4-5-20251001"))
            store.set_summary(r["id"], sm or "")

    last = store.get_state("last_report_at")
    since = (now - dt.timedelta(hours=args.since_hours) if args.since_hours
             else dt.datetime.fromisoformat(last) if last else now - dt.timedelta(hours=24))
    rcfg = cfg.get("reports", {}) or {}
    out_dir = os.path.join(HERE, rcfg.get("output_dir", "reports"), f"{now:%Y-%m-%d}")
    os.makedirs(out_dir, exist_ok=True)
    acct_cfg, _ = load_accounts(cfg)
    from desk.classify import drop_cross_listed
    from desk import nseapi, volumes
    # NSE extras: surveillance lists, the forward corporate-actions calendar (stored as
    # events), FII/DII flows. Each part is skipped on its own if NSE doesn't answer.
    extras = nseapi.fetch(fetcher, cfg, now)
    for it in extras["calendar"]:
        lvl, label = classify(it)
        store.add(it, lvl, label, [it.symbol] if it.symbol in pmap else [], event_date(it), now)
    store.commit()
    vol_status = volumes.update(store, fetcher, now) if (cfg.get("volume_flags") or {}).get("enabled", True) else "off"
    vol = volumes.stats(store, sorted(pmap), float((cfg.get("volume_flags") or {}).get("ratio", 2.5)))
    store.commit()
    print("  NSE extras: " + ", ".join(f"{k} {v}" for k, v in extras["health"].items())
          + f", volumes {vol_status}, {sum(bool(v['flags']) for v in vol.values())} flagged")
    rows = drop_cross_listed([dict(r) for r in store.recent(since) if r["feed"] != nseapi.CAL_FEED])
    events = _unique_events(drop_cross_listed([dict(r) for r in store.upcoming(now.date(), days=14)]))
    cal_events = _unique_events(drop_cross_listed([dict(r) for r in store.upcoming(now.date(), days=30)]))
    # Price context and company size, using the Finingale daily scanner's code and AMFI list
    from desk.market import price_context, amfi_list
    from desk.pdf_report import build_pdf_html, render_pdfs
    from desk import links, desklists, rules
    prices = {} if rcfg.get("prices") is False else price_context(sorted(pmap), args.fixture)
    amfi = amfi_list(args.fixture, os.path.join(HERE, "data", "amfi-mcap.csv"))
    print(f"  prices for {len(prices)} of {len(pmap)} stocks")
    # Rule-based summaries (an AI summary, if one was made, is kept instead)
    for r in rows + events + cal_events:
        r["summary"] = r.get("summary") or rules.summary(r)
    # Every link is opened once; ones that don't open are replaced or removed
    ls = links.resolve(rows + events + cal_events, enabled=not args.fixture and rcfg.get("check_links", True))
    print(f"  links: {ls['checked']} checked; {ls['direct']} direct, {ls['nse_page']} replaced with NSE pages, "
          f"{ls['dropped']} removed")
    lists = desklists.fetch(fetcher, cfg)
    print("  desk lists: " + ", ".join(f"{k} {v}" for k, v in lists["health"].items()))

    made, jobs, manifest_accounts = [], [], []
    for name, apos in sorted(by_account(positions).items()):
        opts = acct_cfg.get(name) or {}
        arows = rows_for_account(rows, apos, opts)
        aev = [r for r in events if set(json.loads(r["symbols"])) & set(apos)]
        page, text = build_report(name, apos, arows, aev, now, since, sample=bool(args.fixture))
        slug = _slug(name)
        base = os.path.join(out_dir, slug)
        stock_rows = [r for r in arows if set(json.loads(r["symbols"])) & set(apos)]
        n_high = sum(r["level"] == "high" for r in stock_rows)
        tk = rules.takeaways(apos, stock_rows, aev, prices, lists, now, vol=vol,
                             surveillance=extras["surveillance"])
        doc = build_pdf_html(name, apos, arows, aev, now, since, sample=bool(args.fixture),
                             prices=prices, amfi=amfi, takeaways=tk, lists=lists, vol=vol,
                             surveillance=extras["surveillance"], flows=extras["flows"])
        # The on-screen "View" is the same document as the PDF
        open(base + ".html", "w", encoding="utf-8").write(doc)
        if tk:
            text = text.replace("\n", "\n\nKey takeaways\n" + "\n".join(f"- {t}" for t in tk) + "\n", 1) if "\n" in text else text
        open(base + ".txt", "w", encoding="utf-8").write(text)
        made.append((name, slug, len(apos), n_high, page, text))
        jobs.append((doc, base + ".pdf", f"{name} · {now:%d %b %Y}"))
        manifest_accounts.append({"name": name, "slug": slug, "holdings": len(apos), "items": len(stock_rows),
                                  "high": n_high, "files": {"pdf": f"{slug}.pdf", "html": f"{slug}.html", "txt": f"{slug}.txt"}})

    # Company calendar for the website (all held stocks, no account names): next 30 days
    from desk.pdf_report import _event_kind
    cal = []
    for r in cal_events:
        kind, what = _event_kind(r)
        for sym in json.loads(r["symbols"]):
            if sym in pmap:
                cal.append({"date": r["event_date"], "symbol": sym, "company": pmap[sym].company,
                            "kind": {"r": "results", "c": "corporate_action", "b": "board_meeting"}[kind],
                            "what": what, "detail": r["summary"] or r["subject"][:200], "url": r.get("url") or "",
                            "new": r["published"] >= since.astimezone(dt.timezone.utc).isoformat()})
    ban_held = sorted(set(pmap) & set(lists.get("ban") or ()))
    open(os.path.join(out_dir, "calendar.json"), "w", encoding="utf-8").write(json.dumps(
        {"generated_at": now.isoformat(), "events": cal, "fo_ban": ban_held, "fo_ban_date": lists.get("ban_date", ""),
         "surveillance": {s: lab for s, lab in extras["surveillance"].items() if s in pmap}}))

    pdf_problems = [] if rcfg.get("pdf") is False else render_pdfs(jobs)
    show_issues(pdf_problems, "PDF problem(s)")
    # One zip with every account's PDF (and the HTML versions if PDFs could not be made)
    import zipfile
    zname = f"finingale-briefs-{now:%Y-%m-%d}.zip"
    with zipfile.ZipFile(os.path.join(out_dir, zname), "w", zipfile.ZIP_DEFLATED) as z:
        for acc in manifest_accounts:
            f = acc["files"]["pdf"] if os.path.exists(os.path.join(out_dir, acc["files"]["pdf"])) else acc["files"]["html"]
            z.write(os.path.join(out_dir, f), f)
    for acc in manifest_accounts:
        if not os.path.exists(os.path.join(out_dir, acc["files"]["pdf"])):
            acc["files"].pop("pdf")

    health = json.loads(store.get_state("last_health", "{}") or "{}")
    bad = [k for k, v in health.items() if not str(v).startswith("ok")]
    idx = ["<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>",
           f"<title>Finingale reports {now:%d %b %Y}</title></head>",
           "<body style='font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;max-width:720px;margin:24px auto;padding:0 16px;color:#14202b'>",
           f"<h1 style='font-size:22px'>Finingale reports · {now:%A %d %B %Y}</h1>",
           f"<p style='color:#5d6874'>Covering {since.astimezone(IST):%a %d %b %H:%M} to {now:%a %d %b %H:%M} IST · "
           f"last collection {html.escape(store.get_state('last_collect', 'never')[:16].replace('T', ' '))}</p>"]
    if warnings or bad:
        idx.append("<div style='background:#fff4e0;border:1px solid #f1c27d;border-radius:8px;padding:8px 12px'>"
                   + "".join(f"<div>⚠️ {html.escape(w)}</div>" for w in warnings)
                   + "".join(f"<div>⚠️ Source not working at last collection: {html.escape(k)}</div>" for k in bad) + "</div>")
    idx.append("<table style='width:100%;border-collapse:collapse;margin-top:12px'>"
               "<tr style='color:#5d6874;font-size:13px;text-align:left'><th>Account</th><th>Holdings</th><th>High items</th><th></th></tr>"
               + "".join(f"<tr style='border-top:1px solid #e3e6ea'><td style='padding:8px 0'><b>{html.escape(n)}</b></td>"
                         f"<td>{k}</td><td>{h}</td><td><a href='{sl}.html'>Open report</a> · <a href='{sl}.txt'>Text</a></td></tr>"
                         for n, sl, k, h, _, _ in made) + "</table></body></html>")
    open(os.path.join(out_dir, "index.html"), "w", encoding="utf-8").write("".join(idx))
    manifest = {"date": f"{now:%Y-%m-%d}", "generated_at": now.isoformat(), "period": {
                    "from": since.astimezone(IST).isoformat(), "to": now.isoformat()},
                "accounts": manifest_accounts, "zip": zname, "warnings": warnings,
                "sources": {"ok": len(health) - len(bad), "total": len(health), "failing": bad},
                "prices": {"stocks": len(pmap), "priced": len(prices)}, "pdf_problems": pdf_problems,
                "sample": bool(args.fixture)}
    open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8").write(json.dumps(manifest, indent=1))

    to = [x for x in (rcfg.get("email_to") or []) if x]
    if to and not args.no_alerts:
        for name, sl, k, h, page, text in made:
            try:
                send_html_email(to, f"Finingale brief · {name} · {now:%d %b %Y}", page, text)
                print(f"  emailed {name} report to {', '.join(to)}")
            except Exception as ex:
                print(f"  email for {name} failed: {ex}")
    if to and not args.no_alerts:
        summary = [f"Finingale reports for {now:%A %d %B %Y} are ready: {len(made)} account(s).", ""]
        summary += [f"• {n}: {h} high-importance item(s), {k} holding(s)" for n, sl, k, h, _, _ in made]
        if warnings:
            summary += ["", "Positions sheet issues (these rows were skipped):"] + [f"• {w}" for w in warnings]
        if bad:
            summary += ["", "Sources not working at the last collection:"] + [f"• {k}" for k in bad]
        try:
            send_html_email(to, f"Finingale reports ready · {now:%d %b %Y}",
                            "<pre style='font-family:inherit;white-space:pre-wrap'>" + html.escape("\n".join(summary)) + "</pre>",
                            "\n".join(summary))
        except Exception as ex:
            print(f"  summary email failed: {ex}")
    store.set_state("last_report_at", now.isoformat())
    store.commit()
    if hidden(cfg):
        store.forget_matches()
        print(f"[{now:%d %b %H:%M} IST] {len(made)} reports written; matches wiped from stored data")
        if warnings:
            print(f"  {len(warnings)} positions-sheet issue(s): details are in the emailed summary")
    else:
        print(f"[{now:%d %b %H:%M} IST] {len(made)} reports written")
        show_issues(warnings)
    return 0


def interval_minutes(cfg, now):
    o = dt.time.fromisoformat(cfg.get("market_open", "09:00"))
    c = dt.time.fromisoformat(cfg.get("market_close", "16:00"))
    market = now.weekday() < 5 and o <= now.time() <= c
    return cfg.get("poll_minutes_market_hours", 2) if market else cfg.get("poll_minutes_off_hours", 15)


def serve(out_dir, port):
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=out_dir)
    srv = http.server.ThreadingHTTPServer(("0.0.0.0", port), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"Dashboard: http://localhost:{port}  (or http://<this-machine's-IP>:{port} on the office network)")


def main():
    # Windows consoles default to a legacy code page; avoid crashes on ₹, ⚠ etc.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=os.path.join(HERE, "config.yaml"))
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--watch", action="store_true")
    ap.add_argument("--serve", action="store_true")
    ap.add_argument("--brief", choices=["daily", "pre_open", "close"])
    ap.add_argument("--fixture", help="read feeds from this folder instead of the internet")
    ap.add_argument("--now", help="pretend it is this IST time (YYYY-MM-DD HH:MM), for testing")
    ap.add_argument("--no-alerts", action="store_true")
    ap.add_argument("--account", help="with --brief: only this account")
    ap.add_argument("--check-feeds", action="store_true", help="test every source once and report")
    ap.add_argument("--collect", action="store_true", help="collect filings and news (run every 30 min)")
    ap.add_argument("--reports", action="store_true", help="write the morning report for every account")
    ap.add_argument("--since-hours", type=float, help="with --reports: cover the last N hours")
    ap.add_argument("--db", default=os.path.join(HERE, "data", "desk.sqlite"))
    args = ap.parse_args()

    cfg = load_cfg(args.config)
    if args.fixture:
        cfg["positions_file"] = cfg.get("positions_file", "positions.csv")
    os.makedirs(os.path.dirname(args.db), exist_ok=True)
    store = Store(args.db)
    fetcher = Fetcher(args.fixture)
    state = {}

    if args.collect:
        return run_collect(cfg, args, store, fetcher)
    if args.reports:
        return run_reports(cfg, args, store, fetcher)

    if args.check_feeds:
        syms = sorted({p.symbol for p in load_positions(positions_path(cfg),
                                                    get_master(cfg, fetcher, os.path.join(HERE, "data")))[0]})
        items, health = collect(cfg, fetcher, [], syms)
        newest = {}
        for it in items:
            newest[it.feed.split(" · ")[0]] = max(newest.get(it.feed.split(" · ")[0], it.published), it.published)
        width = max(len(k) for k in health)
        for name, status in health.items():
            n = newest.get(name)
            age = f"newest item {n.astimezone(IST):%d %b %H:%M} IST" if n else ""
            print(f"{'✓' if status.startswith('ok') else '✗'} {name.ljust(width)}  {status}  {age}")
        bad = [k for k, v in health.items() if not v.startswith("ok")]
        print(f"\n{len(health) - len(bad)}/{len(health)} sources working." +
              (" Fix or remove the others in config.yaml." if bad else ""))
        return 1 if bad else 0

    if args.brief:
        cycle(cfg, args, store, fetcher, state)
        now = (dt.datetime.strptime(args.now, "%Y-%m-%d %H:%M").replace(tzinfo=IST)
               if args.now else dt.datetime.now(IST))
        allpos = load_positions(positions_path(cfg),
                                get_master(cfg, fetcher, os.path.join(HERE, "data")))[0]
        acct_cfg, _ = load_accounts(cfg)
        for name, apos in sorted(by_account(allpos).items()):
            if args.account and name != args.account:
                continue
            opts = acct_cfg.get(name) or {}
            text = brief_text(args.brief, _View(store, apos, opts), apos, now, None, {**cfg, "_account": name})
            print(text + "\n")
            if not args.no_alerts:
                send(text, opts, subject=f"{name}: {args.brief} brief")
        return 0

    if args.serve:
        out = os.path.join(HERE, cfg.get("dashboard", {}).get("output_dir", "out"))
        os.makedirs(out, exist_ok=True)
        serve(out, cfg.get("dashboard", {}).get("serve_port", 8080))

    if args.watch:
        while True:
            try:
                now = cycle(cfg, args, store, fetcher, state)
            except Exception as e:
                print(f"cycle failed: {e}")
                now = dt.datetime.now(IST)
            state["interval"] = interval_minutes(cfg, now)
            time.sleep(state["interval"] * 60)
    else:
        cycle(cfg, args, store, fetcher, state)
        if args.serve:
            print("Serving; press Ctrl+C to stop.")
            try:
                while True:
                    time.sleep(3600)
            except KeyboardInterrupt:
                pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
