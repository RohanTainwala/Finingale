"""Run: python tests/test_desk.py"""
import datetime as dt
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from desk.classify import Matcher, Topics, classify, cluster, event_date
from desk.positions import load_master, load_positions
from desk.sources import Item, IST, parse_nse
from desk.summarise import ok

MASTER = load_master(open(os.path.join(ROOT, "sample_data", "equity_master.csv"), "rb").read())
POS, WARN = load_positions(os.path.join(ROOT, "sample_data", "positions_sample.csv"), MASTER)
M = Matcher(POS)


def item(subject, symbol="", category="news", source="press", text=""):
    return Item("x", source, "f", category, symbol, "", subject, text or subject, "",
                dt.datetime(2026, 11, 3, 10, tzinfo=IST))


def test_sheet_validation_suggests_symbols():
    assert {p.symbol for p in POS} == {"HDFCBANK", "NYKAA", "RELIANCE", "INFY", "ITC"}
    assert len(POS) == 7  # HDFCBANK and INFY are held by two accounts each
    assert any("'SBI'" in w and "SBIN" in w for w in WARN)


def test_matching_names_and_false_positives():
    assert M.match(item("Nykaa shares slip after promoter sells")) == ["NYKAA"]
    assert M.match(item("HDFC Bank lifts deposit rates")) == ["HDFCBANK"]
    assert M.match(item("Infosys wins large deal")) == ["INFY"]
    assert M.match(item("Block deal: 1.2 crore ITC shares change hands")) == ["ITC"]
    assert M.match(item("Reliance Power hits upper circuit")) == []      # different company
    assert M.match(item("HDFC Life posts profit")) == []                 # different company
    assert M.match(item("Its quarterly numbers beat estimates")) == []   # 'its' is not ITC
    assert M.match(item("x", symbol="TATASTEEL", source="nse")) == []    # not in the book


def test_importance_rules():
    assert classify(item("Copy of Newspaper Publication", source="nse", category="announcement"))[0] == "low"
    assert classify(item("Outcome of Board Meeting", source="nse", category="announcement")) == ("high", "Board outcome")
    assert classify(item("Board meeting to consider financial results", source="nse",
                         category="board_meeting"))[0] == "medium"
    assert classify(item("Resignation of Chief Financial Officer (CFO)", source="nse",
                         category="announcement"))[0] == "high"


def test_event_dates():
    it = item("Board meeting", category="board_meeting", source="nse",
              text="Board will meet on 06-Nov-2026 to consider results for quarter ended 30-Sep-2026")
    assert event_date(it) == dt.date(2026, 11, 6)


def test_nse_feed_parsing():
    raw = (b'<rss><channel><item><title>Infosys Limited</title><link/>'
           b'<description>INFY : Infosys Limited has informed the Exchange regarding Outcome of Board Meeting.'
           b'</description><pubDate>03-Nov-2026 13:52:10</pubDate></item></channel></rss>')
    [it] = parse_nse(raw, {"name": "NSE announcements", "category": "announcement"})
    assert it.symbol == "INFY" and it.subject.startswith("Outcome of Board Meeting")
    assert it.published == dt.datetime(2026, 11, 3, 13, 52, 10, tzinfo=IST)


def test_summary_guardrails():
    src = "approved buyback at Rs 1,800 per share aggregating Rs 18,000 crore"
    assert ok("Board approved a buyback at Rs 1,800 per share, totalling Rs 18,000 crore.", src)
    assert not ok("Buyback at Rs 1,900 per share.", src)                 # invented number
    assert not ok("Approved a buyback; traders should consider buying.", src)


def test_market_and_sector_topics():
    t = Topics({"market_news": {"keywords": ["RBI", "FPIs", "rupee"]},
                "sectors": {"Banks": ["banks", "NBFC"], "Metals": ["steel prices"]}}, {"Banks"})
    assert t.tag(item("RBI keeps repo rate unchanged")) == ["@MARKET"]
    assert t.tag(item("Banks see deposit growth lag")) == ["@SECTOR:Banks"]
    assert t.tag(item("Steel prices firm")) == []            # no Metals book held
    assert t.tag(item("Rbi typo should not match acronym")) == []


def test_api_tags_filtered_to_book():
    it = item("Top movers", symbol="NYKAA,TCS", source="api")
    assert M.match(it) == ["NYKAA"]


def test_duplicate_stories_grouped():
    import json
    def row(subj, h, syms=("INFY",)):
        return {"subject": subj, "symbols": json.dumps(list(syms)),
                "published": dt.datetime(2026, 11, 3, h, tzinfo=IST).isoformat()}
    rows = [row("Infosys announces Rs 18,000 crore buyback; shares jump", 9),
            row("Infosys buyback of Rs 18,000 crore announced; shares jump", 10),
            row("Infosys wins large deal from European bank", 11)]
    groups = cluster(rows)
    assert len(groups) == 2 and len(groups[0][1]) == 1


def test_accounts_never_see_each_other():
    import json
    sys.argv = ["x"]
    import run
    from desk.positions import by_account
    accts = by_account(POS)
    assert set(accts) == {"Alpha Fund", "Beta PMS", "Prop Book"}
    assert accts["Beta PMS"]["HDFCBANK"].quantity == 2000 and accts["Alpha Fund"]["HDFCBANK"].quantity == 5000
    rows = [{"symbols": json.dumps(["HDFCBANK", "NYKAA"]), "subject": "x"},     # names two accounts' stocks
            {"symbols": json.dumps(["ITC"]), "subject": "y"},
            {"symbols": json.dumps(["@SECTOR:Consumer"]), "subject": "z"},
            {"symbols": json.dumps(["@MARKET"]), "subject": "m"}]
    alpha = run.rows_for_account(rows, accts["Alpha Fund"], {})
    assert [json.loads(r["symbols"]) for r in alpha] == [["HDFCBANK"], ["@MARKET"]]
    prop = run.rows_for_account(rows, accts["Prop Book"], {"market_news": False})
    assert prop == []


def test_report_only_shows_own_stocks():
    import json
    from desk.report import build_report
    from desk.positions import by_account
    accts = by_account(POS)
    now = dt.datetime(2026, 11, 4, 6, 30, tzinfo=IST)
    rows = [{"symbols": json.dumps(["INFY"]), "level": "high", "label": "Results", "subject": "Infosys results",
             "url": "", "feed": "NSE results", "summary": "", "published": "2026-11-03T08:25:00+00:00"},
            {"symbols": json.dumps(["@MARKET"]), "level": "medium", "label": "News", "subject": "RBI holds",
             "url": "", "feed": "ET", "summary": "", "published": "2026-11-03T05:00:00+00:00"}]
    html, text = build_report("Prop Book", accts["Prop Book"], rows, [], now, now - dt.timedelta(days=1))
    assert "INFY" in text and "RELIANCE" in text           # holding with news + quiet holding
    assert "HDFCBANK" not in html and "NYKAA" not in html   # other accounts' stocks never appear
    assert "Infosys results" in html and "RBI holds" in html


def test_price_context_uses_scanner_rules():
    from desk.market import price_context, amfi_list
    pc = price_context(["INFY", "NYKAA", "HDFCBANK"], os.path.join(ROOT, "sample_data"))
    assert "20-day breakout" in pc["INFY"]["setups"]          # sample path closes at a 20-day high
    assert any("versold" in t for t in pc["NYKAA"]["setups"])  # sample path ends with RSI below 30
    assert 0 <= pc["HDFCBANK"]["pos20"] <= 1
    amfi = amfi_list(os.path.join(ROOT, "sample_data"))
    assert amfi["RELIANCE"]["size"] == "Large cap" and amfi["NYKAA"]["size"] == "Mid cap"


def test_pdf_page_follows_house_style():
    import json, re
    from desk.pdf_report import build_pdf_html
    from desk.positions import by_account
    from desk.market import price_context, amfi_list
    accts = by_account(POS)
    now = dt.datetime(2026, 11, 4, 6, 30, tzinfo=IST)
    rows = [{"symbols": json.dumps(["INFY"]), "level": "high", "label": "Results", "url": "", "feed": "NSE results",
             "subject": "Board approves results \u2014 dividend declared", "summary": "", "published": "2026-11-03T08:25:00+00:00"}]
    sd = os.path.join(ROOT, "sample_data")
    page = build_pdf_html("Prop Book", accts["Prop Book"], rows, [], now, now - dt.timedelta(days=1),
                          prices=price_context(["INFY", "RELIANCE"], sd), amfi=amfi_list(sd))
    text = re.sub(r"<[^>]+>", " ", page)
    assert "\u2014" not in page                                  # no em dashes, even from headlines
    assert not re.search(r"\b(exactly|genuinely|really|very|actually|just|clearly)\b", text, re.I)
    assert "Key takeaways" in page and "Day move" in page and "Next two weeks" in page
    assert "20-day breakout" in page and "Large cap" in page and "<svg" in page
    assert "not investment advice" in page


def _nse(label, text, cat="announcement", ev=None, subject="x"):
    return {"source": "nse", "label": label, "category": cat, "subject": subject, "text": text, "event_date": ev}


def test_rule_summaries_use_only_source_facts():
    import re
    from desk.rules import summary
    cases = [
        (_nse("Board meeting: results", "Board Meeting to be held on 06-Jan-2027 to consider the Unaudited Financial "
              "Results for the quarter ended December 31, 2026 and Interim Dividend.", "board_meeting", "2027-01-06"),
         "Board meets on Wed 06 Jan to consider results for the quarter ended 31 Dec 2026 and an interim dividend."),
        (_nse("Dividend", "Dividend - Rs 5.50 Per Share. Record date 10-Nov-2026.", "corporate_action"),
         "Dividend of Rs 5.50 per share; record date Tue 10 Nov."),
        (_nse("Insider trade", "Regulation 7(2): promoter group entity sold 5,00,000 shares.", "insider"),
         "Promoter group sold 5,00,000 shares."),
        (_nse("Stake change (SAST 29)", "holding changed from 4.98% to 5.12%", "stake_change"),
         "Shareholding moved from 4.98% to 5.12%."),
        (_nse("Rating", "ICRA has upgraded the long-term rating to ICRA AA+ (Stable) from ICRA AA"),
         "ICRA upgraded the rating to AA+, outlook stable."),
        (_nse("Buyback", "buyback aggregating up to Rs 9,300 crore at a price of Rs 1,850 per share"),
         "Buyback of Rs 9,300 crore at Rs 1,850 per share."),
        (_nse("Press release", "Press Release"), ""),           # nothing to add: no summary
        (_nse("Pledge", "Reason for encumbrance disclosure.", "pledge"), ""),
    ]
    for row, want in cases:
        got = summary(row)
        assert got == want, (got, want)
        nums = {n.replace(",", "") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", got)}
        src = {n.replace(",", "") for n in re.findall(r"\d[\d,]*(?:\.\d+)?", row["text"])}
        days = {"06", "10", "31", "2026", "2027"}      # dates are reformatted, figures are not
        assert nums - days <= src, (got, nums - src)
    assert summary({**cases[1][0], "source": "press"}) == ""      # news is never summarised by rules
    assert "\u2014" not in "".join(w for _, w in cases)


def test_desk_lists_and_takeaways():
    import json
    from desk.desklists import parse_ban, parse_deals
    from desk.rules import takeaways, inr
    ban, day = parse_ban(b"Securities in Ban For Trade Date 16-DEC-2026:\n1,TATASTEEL\n2,IDEA\n")
    assert ban == {"TATASTEEL", "IDEA"} and day == "16 Dec 2026"
    assert parse_ban(b"Securities in Ban For Trade Date 16-DEC-2026:\nNone\n")[0] == set()
    deals = parse_deals(b"Date,Symbol,Security Name,Client Name,Buy/Sell,Quantity Traded,Trade Price / Wght. Avg. Price,Remarks\n"
                        b"15-DEC-2026,NYKAA,FSN,Example Fund,BUY,4500000,182.40,-\n", "Bulk")
    assert deals[0]["side"] == "Buy" and deals[0]["qty"] == 4500000 and deals[0]["value_cr"] == 82.08
    assert inr(4500000) == "45,00,000" and inr(999) == "999"
    from desk.positions import by_account
    accts = by_account(POS)
    apos = accts["Beta PMS"]
    now = dt.datetime(2026, 12, 16, 6, 30, tzinfo=IST)
    rows = [{"symbols": json.dumps(["ITC"]), "level": "high", "label": "Results", "published": "2026-12-15T10:00:00+00:00"}]
    ev = [{"symbols": json.dumps(["ITC"]), "label": "Board meeting: results", "category": "board_meeting", "source": "nse",
           "subject": "Board meeting", "text": "to consider financial results", "event_date": "2026-12-18"}]
    t = takeaways(apos, rows, ev, {"NYKAA": {"d1_pct": -4.2, "pos20": 0.01}}, {"ban": {"ITC"}, "ban_date": "16 Dec 2026",
                  "deals": [{**deals[0]}]}, now)
    joined = " ".join(t)
    assert "ITC (results)" in joined and "ITC Fri 18 Dec" in joined and "F&O ban" in joined
    assert "NYKAA bulk buy of 45,00,000 shares" in joined and "NYKAA -4.2%" in joined and "20-day low: NYKAA" in joined
    other = set(accts["Alpha Fund"]) - set(apos)
    assert not any(s in joined for s in other)            # never mentions another account's stocks


def test_links_never_broken():
    from desk import links
    rows = [
        {"source": "nse", "symbol": "ITC", "url": "https://nsearchives.nseindia.com/corporate/a.pdf"},
        {"source": "nse", "symbol": "INFY", "url": "https://nsearchives.nseindia.com/corporate/b.pdf"},
        {"source": "nse", "symbol": "", "url": "https://nsearchives.nseindia.com/content/circulars/c.pdf"},
        {"source": "press", "symbol": "", "url": "https://news.example/gone"},
        {"source": "press", "symbol": "", "url": "https://news.example/blocks-bots"},
        {"source": "nse", "symbol": "HDFCBANK", "url": ""},
    ]
    answers = {"a.pdf": "ok", "b.pdf": "gone", "c.pdf": "unsure", "gone": "gone", "blocks-bots": "unsure"}
    orig = links._probe
    links._probe = lambda u, t: next(v for k, v in answers.items() if u.endswith(k))
    try:
        st = links.resolve(rows)
    finally:
        links._probe = orig
    assert rows[0]["url"].endswith("a.pdf") and "link_note" not in rows[0]          # opened: kept
    assert rows[1]["url"] == links.nse_page("INFY") and rows[1]["link_note"]        # broken: company page
    assert rows[2]["url"] == links.CIRCULARS                                        # unverified circular: circulars page
    assert rows[3]["url"] == ""                                                     # story removed: no link
    assert rows[4]["url"].endswith("blocks-bots")                                   # site blocks robots: kept
    assert rows[5]["url"] == links.nse_page("HDFCBANK")
    assert st == {"checked": 5, "direct": 2, "nse_page": 3, "dropped": 1}


def test_bse_filings_map_by_isin_and_drop_duplicates():
    import json
    from desk.sources import Fetcher, bse_code_map, parse_bse
    from desk.classify import drop_cross_listed
    sd = os.path.join(ROOT, "sample_data")
    f = Fetcher(sd)
    codes = bse_code_map(f, MASTER)
    assert codes == {"500875": "ITC", "500180": "HDFCBANK", "543384": "NYKAA"}     # BSE-only company left out
    items = parse_bse(open(os.path.join(sd, "bse_announcements_1.json"), "rb").read(), codes)
    assert {i.symbol for i in items} == {"ITC", "NYKAA"} and all(i.source == "bse" for i in items)
    itc = next(i for i in items if i.symbol == "ITC")
    assert itc.category == "board_meeting" and itc.subject == "Board Meeting Intimation for Results"
    assert itc.url.endswith("AttachLive/sample-itc.pdf")
    # backup mapping through the ticker in the stock-page link
    raw = json.dumps({"Table": [{"SCRIP_CD": "532540", "NEWSSUB": "TCS - 532540 - Update", "HEADLINE": "h",
                                 "NSURL": "https://www.bseindia.com/stock-share-price/tcs-ltd/tcs/532540/"}]}).encode()
    assert parse_bse(raw, {}, {"TCS": "TCS"})[0].symbol == "TCS"
    try:
        parse_bse(b"<html>blocked</html>", codes)
        assert False, "HTML must be rejected"
    except ValueError:
        pass
    row = lambda src, sym, subj, t, cat="board_meeting", ev=None: {
        "source": src, "symbol": sym, "subject": subj, "published": t, "category": cat, "event_date": ev}
    rows = [row("nse", "ITC", "Board meeting to consider results", "2026-11-03T02:45:00+00:00", ev="2026-11-06"),
            row("bse", "ITC", "Board Meeting Intimation for Results", "2026-11-03T02:50:00+00:00", ev="2026-11-06"),
            row("bse", "NYKAA", "Credit Rating", "2026-11-03T11:10:00+00:00", "announcement")]
    kept = drop_cross_listed(rows)
    assert [(r["source"], r["symbol"]) for r in kept] == [("nse", "ITC"), ("bse", "NYKAA")]


def test_volume_flags_need_history_and_never_guess():
    import sqlite3
    from desk.store import Store
    from desk import volumes
    st = Store(":memory:")
    days = []
    d = dt.date(2026, 11, 3)
    while len(days) < 25:
        if d.weekday() < 5:
            days.append(d)
        d -= dt.timedelta(days=1)
    head = " SYMBOL, SERIES, DATE1, TTL_TRD_QNTY, DELIV_QTY, DELIV_PER\n"

    class F:
        calls = 0
        def get(self, url, name, headers=None, timeout=25):
            F.calls += 1
            if "30102026" in url:
                raise Exception("404 Client Error: Not Found")     # a holiday
            big = "3000000" if "03112026" in url else "1000000"
            dp = "75.00" if "03112026" in url else "40.00"
            return (head + f" ITC, EQ, x, {big}, 1, {dp}\n INFY, EQ, x, 500000, 1, 50.00\n"
                    f" ITC, BL, x, 99999999, 1, 10\n").encode()
    status = volumes.update(st, F(), dt.datetime(2026, 11, 4, 6, 30, tzinfo=IST))
    assert status.startswith("ok") and "missing" not in status
    stats = volumes.stats(st, ["ITC", "INFY", "NYKAA"])
    assert stats["ITC"]["ratio"] == 3.0 and len(stats["ITC"]["flags"]) == 2        # block deal series ignored
    assert stats["INFY"]["flags"] == [] and "NYKAA" not in stats
    calls = F.calls
    volumes.update(st, F(), dt.datetime(2026, 11, 4, 6, 30, tzinfo=IST))
    assert F.calls == calls                     # nothing re-downloaded, holiday remembered
    fresh = Store(":memory:")
    try:
        volumes.parse(b"A,B\n1,2\n")
        assert False
    except ValueError:
        pass
    assert volumes.stats(fresh, ["ITC"]) == {}  # no history, no flags


def test_nse_api_extras_are_checked_before_use():
    import json
    from desk import nseapi
    from desk.sources import Fetcher
    now = dt.datetime(2026, 11, 4, 6, 30, tzinfo=IST)
    res = nseapi.fetch(Fetcher(os.path.join(ROOT, "sample_data")), {}, now)
    assert res["surveillance"]["NYKAA"].startswith("ASM long-term") and "RPOWER" in res["surveillance"]
    assert res["flows"] == {"fii": -2450.5, "dii": 3000.1, "date": "03-Nov-2026"}
    cal = res["calendar"]
    assert [i.symbol for i in cal] == ["INFY"]              # an action with no dates is skipped
    from desk.classify import event_date
    assert event_date(cal[0]) == dt.date(2026, 11, 7)
    for bad in ({"data": [{"symbol": "x" * 30}]}, {"data": []}):
        try:
            nseapi.parse_surveillance(bad, "asm")
            assert False
        except ValueError:
            pass
    try:
        nseapi.parse_fii_dii([{"category": "FII", "netValue": "n/a"}])
        assert False
    except ValueError:
        pass

    class Html:
        fixture_dir = None
        def get(self, *a, **k):
            return b"<html>Access Denied</html>"
    res = nseapi.fetch(Html(), {}, now)
    assert res["surveillance"] == {} and res["calendar"] == [] and res["flows"] is None
    assert all(v.startswith("failed") for v in res["health"].values())


def test_regulator_news_matches_holdings_only():
    from desk.sources import Item
    from desk.classify import Matcher, Topics, classify
    from desk.positions import unique_by_symbol
    book = unique_by_symbol(POS)
    pub = dt.datetime(2026, 11, 3, 7, 30, tzinfo=IST)
    it = Item("1", "press", "SEBI updates", "regulator", "", "", "Settlement Order in the matter of FSN E-Commerce Ventures Limited", "", "", pub)
    assert Matcher(book).match(it) == ["NYKAA"]
    assert classify(it) == ("high", "Regulatory / legal")
    circ = Item("2", "press", "SEBI updates", "regulator", "", "", "Circular on SEBI disclosure norms", "", "", pub)
    assert Topics({"market_news": {"keywords": ["SEBI"]}}, set()).tag(circ) == []     # not market news


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
            print("ok", n)
