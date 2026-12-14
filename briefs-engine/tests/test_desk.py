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
    assert "Holdings snapshot" in page and "20-day breakout" in page and "Large cap" in page
    assert "not investment advice" in page


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
            print("ok", n)
