"""Rule-based summaries: short, factual lines built only from words and numbers
that appear in the filing itself. No AI, no cost, and nothing can be invented:
a template is filled only when its pattern matches, otherwise no summary is shown.

    summary(row) -> "Board meets Tue 06 Jan to consider results for the quarter ended 31 Dec 2026."
    takeaways(...) -> ["3 holdings have results due in the next 7 days: ...", ...]
"""
from __future__ import annotations

import datetime as dt
import re

from .classify import DATE_RES
from .style import tidy_written

MONTHS = "jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec"
_D = (rf"\d{{1,2}}(?:st|nd|rd|th)?[-/ ](?:{MONTHS})[a-z]*[-/ ,]+\d{{4}}|\d{{1,2}}[-/.]\d{{1,2}}[-/.]\d{{4}}"
      rf"|(?:{MONTHS})[a-z]*\.?\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}}")
RS = r"(?:rs\.?|inr|₹)\s*"
NUM = r"\d[\d,]*(?:\.\d+)?"
UNIT = r"(crores?|cr\b\.?|lakhs?|lacs?|million|mn\b|billion|bn\b)"


MDY = re.compile(rf"\b({MONTHS})[a-z]*\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b", re.I)
DMY_ORD = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)\s+({MONTHS})[a-z]*,?\s+(\d{{4}})\b", re.I)


def _date(s: str) -> dt.date | None:
    for rx in (MDY, DMY_ORD):
        m = rx.search(s or "")
        if m:
            a, b, y = m.groups()
            mon, day = (a, b) if rx is MDY else (b, a)
            try:
                return dt.datetime.strptime(f"{day} {mon[:3]} {y}", "%d %b %Y").date()
            except ValueError:
                pass
    for rx, kind in DATE_RES:
        m = rx.search(s or "")
        if not m:
            continue
        try:
            if kind == "dmy_text":
                return dt.datetime.strptime(f"{m.group(1)} {m.group(2)[:3]} {m.group(3)}", "%d %b %Y").date()
            return dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            continue
    return None


def fmt_day(d: dt.date) -> str:
    return f"{d:%a %d %b}"


def fmt_date(d: dt.date) -> str:
    return f"{d:%d %b %Y}"


def _unit(u: str | None) -> str:
    u = (u or "").lower().rstrip(".")
    if u.startswith("cr"):
        return " crore"
    if u.startswith(("lakh", "lac")):
        return " lakh"
    if u in ("million", "mn"):
        return " million"
    if u in ("billion", "bn"):
        return " billion"
    return ""


def _amount(text: str, context: str) -> str | None:
    """'Rs 512 crore' only when a context word sits just before the amount,
    so a figure is never attached to the wrong thing."""
    m = re.search(rf"(?:{context})[^.;]{{0,40}}?{RS}({NUM})\s*{UNIT}?", text, re.I)
    if not m:
        return None
    return f"Rs {m.group(1)}{_unit(m.group(2))}"


def _first(rx: str, text: str, flags=re.I):
    m = re.search(rx, text, flags)
    return m.group(1) if m else None


# ---------------------------------------------------------------- per-item templates
PURPOSES = [
    (r"financial results?|quarterly results?|\bresults\b", "results"),
    (r"interim dividend", "an interim dividend"),
    (r"final dividend", "a final dividend"),
    (r"(?<!interim )(?<!final )\bdividend\b", "a dividend"),
    (r"\bbonus\b", "a bonus issue"),
    (r"sub-?division|stock split|\bsplit\b", "a stock split"),
    (r"buy-?back", "a buyback"),
    (r"\bqip\b|qualified institutions? placement", "a QIP"),
    (r"preferential (issue|allotment)", "a preferential issue"),
    (r"rights issue", "a rights issue"),
    (r"non-convertible debentures|\bncds?\b|\bbonds?\b|debt securities", "a debt raise"),
    (r"fund ?rais|raising of funds", "fund raising"),
    (r"merger|amalgamation|demerger|scheme of arrangement", "a scheme of arrangement"),
    (r"acquisition", "an acquisition"),
]


def _purposes(text: str) -> list[str]:
    out = []
    for rx, name in PURPOSES:
        if re.search(rx, text, re.I) and name not in out:
            if name == "a dividend" and any("dividend" in p for p in out):
                continue
            if name == "fund raising" and any(p in out for p in ("a QIP", "a preferential issue", "a rights issue", "a debt raise")):
                continue
            out.append(name)
    return out


def _period(text: str) -> str | None:
    m = re.search(rf"((?:quarter|half[- ]year|nine months|year|period)(?:\s+and\s+(?:nine months|half[- ]year|year))?)"
                  rf"\s+ended\s*(?:on\s*)?({_D})", text, re.I)
    if not m:
        return None
    d = _date(m.group(2))
    kind = re.sub(r"\s+", " ", m.group(1).lower()).replace("half year", "half-year")
    return f"the {kind} ended {fmt_date(d)}" if d else None


def _board(text: str, event: dt.date | None) -> str | None:
    ps = _purposes(text)
    if not ps:
        return None
    ps = [f"results for {_period(text)}" if p == "results" and _period(text) else p for p in ps]
    what = ", ".join(ps[:-1]) + (" and " if len(ps) > 1 else "") + ps[-1]
    when = f" on {fmt_day(event)}" if event else ""
    return f"Board meets{when} to consider {what}."


def _corp_action(text: str) -> str | None:
    bits = []
    ps = _first(rf"{RS}({NUM})\s*(?:/-)?\s*per\s*(?:equity\s*)?share", text)
    if re.search(r"dividend", text, re.I):
        kind = "Interim dividend" if re.search(r"interim", text, re.I) else \
               "Final dividend" if re.search(r"final", text, re.I) else "Dividend"
        bits.append(f"{kind} of Rs {ps} per share" if ps else kind)
    if re.search(r"\bbonus\b", text, re.I):
        r = re.search(r"(\d+)\s*:\s*(\d+)", text)
        bits.append(f"Bonus issue {r.group(1)}:{r.group(2)}" if r else "Bonus issue")
    if re.search(r"split|sub-?division", text, re.I):
        m = re.search(rf"{RS}({NUM})[^.]{{0,40}}?\bto\b\s*{RS}({NUM})", text, re.I)
        bits.append(f"Face value split from Rs {m.group(1)} to Rs {m.group(2)}" if m else "Stock split")
    if re.search(r"rights", text, re.I):
        bits.append("Rights issue")
    if not bits:
        return None
    for lab, rx in (("record date", r"record\s*date"), ("ex-date", r"ex[- ]?date")):
        m = re.search(rf"{rx}[^0-9]{{0,30}}({_D})", text, re.I)
        if m and (d := _date(m.group(1))):
            bits.append(f"{lab} {fmt_day(d)}")
    s = "; ".join(bits)
    return s[0].upper() + s[1:] + "."


ROLE = [(r"promoter group", "Promoter group"), (r"\bpromoters?\b", "Promoter"),
        (r"\bdirectors?\b", "Director"), (r"key managerial|\bkmp\b", "Key managerial person"),
        (r"designated person", "Designated person"), (r"immediate relative", "Relative of an insider"),
        (r"employee", "Employee")]


def _insider(text: str) -> str | None:
    role = next((name for rx, name in ROLE if re.search(rx, text, re.I)), None)
    act = ("sold" if re.search(r"\bsold\b|\bsale\b|dispos", text, re.I) else
           "bought" if re.search(r"\bbought\b|acqui|purchase|\bbuy\b", text, re.I) else
           "pledged" if re.search(r"pledge", text, re.I) else None)
    qty = _first(r"(\d[\d,]{2,})\s*(?:equity\s*)?shares", text)
    if not (act and (role or qty)):
        return None
    s = f"{role or 'An insider'} {act}" + (f" {qty} shares" if qty else " shares")
    val = _first(rf"(?:value|worth|amounting)[^.]{{0,20}}?{RS}({NUM}\s*{UNIT}?)", text)
    if val:
        s += f" worth Rs {re.sub(UNIT, lambda m: _unit(m.group(1)).strip(), val, flags=re.I)}"
    return s + "."


def _pcts(text: str) -> list[str]:
    return re.findall(r"(\d{1,3}(?:\.\d+)?)\s*%", text)


def _stake(text: str, pledge: bool) -> str | None:
    p = _pcts(text)
    if len(p) >= 2:
        s = f"{'Encumbered' if pledge else 'Shareholding'} moved from {p[0]}% to {p[1]}%"
    elif len(p) == 1:
        s = f"{'Encumbrance' if pledge else 'Disclosed holding'} of {p[0]}%"
    else:
        return None
    return s + "."


AGENCY = r"CRISIL|ICRA|CARE(?: Ratings| Edge)?|India Ratings|Ind-Ra|Acuite|Brickwork|Infomerics|Moody'?s|S&P|Fitch"
GRADE = r"(?:AAA|AA[+-]?|A[+-]?|BBB[+-]?|BB[+-]?|B[+-]?|C|D|A1\+?|A2\+?|A3\+?|A4\+?)"


def _rating(text: str) -> str | None:
    ag = _first(rf"\b({AGENCY})\b", text)
    grade = (_first(rf"\b(?:CRISIL|ICRA|CARE|IND)\s?({GRADE})(?![\w+-])", text, 0)
             or _first(rf"\b({GRADE})(?![\w+-])\s*\)?\s*[(/]?\s*(?i:stable|positive|negative|watch)", text, 0))
    direction = ("upgraded" if re.search(r"upgrad", text, re.I) else
                 "downgraded" if re.search(r"downgrad", text, re.I) else
                 "reaffirmed" if re.search(r"reaffirm", text, re.I) else
                 "assigned" if re.search(r"assign", text, re.I) else None)
    outlook = _first(r"\b(stable|positive|negative|rating watch[^.,;]{0,25})\b", text)
    if not (ag and (grade or direction)):
        return None
    s = f"{ag}" + (f" {direction}" if direction else "") + (" the rating" if direction else " rating")
    if grade:
        s += f" {'to' if direction in ('upgraded', 'downgraded') else 'at'} {grade.strip()}"
    if outlook:
        s += f", outlook {outlook.lower()}"
    return s + "."


def _results(text: str) -> str | None:
    per = _period(text)
    if not per:
        return None
    kind = "Audited" if re.search(r"\baudited\b", text, re.I) and not re.search(r"unaudited", text, re.I) else \
           "Unaudited" if re.search(r"unaudited", text, re.I) else ""
    return f"{kind + ' r' if kind else 'R'}esults filed for {per}."


def _resignation(text: str) -> str | None:
    role = _first(r"\b(chief executive officer|ceo|chief financial officer|cfo|managing director|"
                  r"whole[- ]time director|independent director|chairman|chairperson|company secretary|"
                  r"compliance officer|statutory auditors?|auditors?)\b", text)
    if not role:
        return None
    role = {"ceo": "CEO", "cfo": "CFO"}.get(role.lower(), role.lower())
    return f"Resignation of the {role}."


def field(row, k, default=None):
    """Works for dicts and database rows, and for rows missing a field."""
    try:
        v = row[k]
    except (KeyError, IndexError):
        return default
    return default if v is None else v


def summary(row) -> str:
    """A one-line factual summary for an exchange filing, or '' when no rule fits."""
    if field(row, "source") not in ("nse", "bse"):
        return ""
    text = f"{field(row, 'subject', '')} {field(row, 'text', '')}"
    label = field(row, "label", "")
    cat = field(row, "category", "")
    ev = dt.date.fromisoformat(field(row, "event_date")) if field(row, "event_date") else None
    s = None
    if cat == "board_meeting" or label.startswith("Board meeting"):
        s = _board(text, ev)
    elif cat == "corporate_action" or label in ("Dividend", "Bonus issue", "Split", "Corporate action"):
        s = _corp_action(text)
    elif cat == "insider" or label == "Insider trade":
        s = _insider(text)
    elif cat == "stake_change":
        s = _stake(text, pledge=False)
    elif cat == "pledge" or label == "Pledge":
        s = _stake(text, pledge=True)
    elif label == "Rating":
        s = _rating(text)
    elif cat == "results" or label == "Results":
        s = _results(text)
    elif label == "Key resignation":
        s = _resignation(text)
    elif label == "Order win":
        a = _amount(text, r"order|contract|letter of award|\bloa\b|worth|valued")
        s = f"Order worth {a}." if a else None
    elif label == "Fund raise":
        a = _amount(text, r"rais\w*|issue|qip|ncds?|bonds?|aggregat\w*|up to|upto")
        s = f"Fund raise of {a}." if a else None
    elif label == "Buyback":
        a = _amount(text, r"buy-?back|aggregat\w*|up to|upto")
        pr = _first(rf"(?:price|at)[^.]{{0,15}}?{RS}({NUM})\s*(?:/-)?\s*per\s*share", text)
        s = ("Buyback" + (f" of {a}" if a else "") + (f" at Rs {pr} per share" if pr else "") + ".") if (a or pr) else None
    if not s:
        return ""
    s = tidy_written(s)
    # Never repeat the headline back to the reader.
    if re.sub(r"\W+", "", s.lower()) in re.sub(r"\W+", "", field(row, "subject", "").lower()):
        return ""
    return s


# ---------------------------------------------------------------- account takeaways
def inr(n: float | int) -> str:
    """Indian digit grouping: 4500000 -> 45,00,000."""
    neg, n = n < 0, abs(int(round(n)))
    s = str(n)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        head = ",".join(re.findall(r"\d{1,2}", head[::-1]))[::-1] if len(head) > 2 else head
        s = f"{head},{tail}"
    return ("-" if neg else "") + s


def _list(xs: list[str], n: int = 4) -> str:
    xs = list(xs)
    more = len(xs) - n
    if more > 0:
        return ", ".join(xs[:n]) + f" and {more} more"
    return ", ".join(xs[:-1]) + (" and " if len(xs) > 1 else "") + (xs[-1] if xs else "")


def takeaways(apos: dict, stock_rows: list[dict], events: list[dict], prices: dict, lists: dict,
              now: dt.datetime, vol: dict | None = None, surveillance: dict | None = None) -> list[str]:
    """Up to six one-line points for the top of an account's report, in order of
    importance. Every line is counted or copied from the data below it."""
    out = []
    syms = lambda r: [s for s in __import__("json").loads(r["symbols"]) if s in apos]
    high = [r for r in stock_rows if r["level"] == "high"]
    if high:
        seen, parts = set(), []
        for r in sorted(high, key=lambda r: r["published"], reverse=True):
            for s in syms(r):
                if (s, r["label"]) not in seen:
                    seen.add((s, r["label"]))
                    parts.append(f"{s} ({r['label'][:1].lower() + r['label'][1:] if r['label'][1:2].islower() else r['label']})")
        out.append(f"{len(high)} high-importance item{'s' if len(high) != 1 else ''}: {_list(parts)}.")
    today = now.date()
    res = [(dt.date.fromisoformat(r["event_date"]), syms(r)) for r in events
           if "result" in f"{field(r, 'label', '')} {field(r, 'subject', '')} {field(r, 'text', '')}".lower()]
    res = sorted({(d, s) for d, ss in res for s in ss if 0 <= (d - today).days <= 7})
    if res:
        out.append(f"Results due in the next 7 days: {_list([f'{s} {fmt_day(d)}' for d, s in res], 5)}.")
    ca = []
    for r in events:
        if field(r, "category") != "corporate_action":
            continue
        d = dt.date.fromisoformat(r["event_date"])
        what = summary(r).split(";")[0].rstrip(".") if summary(r) else r["label"]
        ca += [f"{s} {fmt_day(d)} ({what.lower()})" for s in syms(r)]
    if ca:
        out.append(f"Record and ex-dates ahead: {_list(sorted(set(ca)), 3)}.")
    ban = sorted(set(apos) & set(lists.get("ban") or ()))
    if ban:
        out.append(f"In the F&O ban period{(' for ' + lists['ban_date']) if lists.get('ban_date') else ''}: "
                   f"{_list(ban)}. No new F&O positions can be opened in these stocks until the ban ends.")
    surv = sorted(s for s in apos if s in (surveillance or {}))
    if surv:
        out.append("On NSE surveillance lists: " + _list([f"{s} ({surveillance[s]})" for s in surv], 3)
                   + ". Extra margin and trading limits can apply.")
    deals = [d for d in lists.get("deals") or [] if d["symbol"] in apos]
    if deals:
        parts = [f"{d['symbol']} {d['kind'].lower()} {d['side'].lower()} of {inr(d['qty'])} shares"
                 + (f" (Rs {d['value_cr']:,.0f} crore)" if d.get("value_cr") else "") for d in deals]
        out.append(f"Bulk and block deals in holdings: {_list(parts, 3)}.")
    spikes = sorted(((v["ratio"] or 0, s) for s, v in (vol or {}).items() if s in apos and v["flags"]), reverse=True)
    if spikes:
        out.append("Unusual trading in the last session: "
                   + _list([f"{s} ({'; '.join(vol[s]['flags']).lower()})" for _, s in spikes], 3) + ".")
    moves = sorted([(abs(c["d1_pct"]), s, c["d1_pct"]) for s, c in prices.items()
                    if s in apos and c.get("d1_pct") is not None and abs(c["d1_pct"]) >= 1.5], reverse=True)
    if moves:
        out.append("Largest moves at the last close: "
                   + _list([f"{s} {'+' if v > 0 else '-'}{abs(v):.1f}%" for _, s, v in moves], 4) + ".")
    hi = [s for s, c in prices.items() if s in apos and c.get("pos20", 0.5) >= 0.98]
    lo = [s for s, c in prices.items() if s in apos and c.get("pos20", 0.5) <= 0.02]
    if hi or lo:
        parts = [f"At a 20-day high: {_list(sorted(hi))}"] if hi else []
        if lo:
            parts.append(f"{'at' if parts else 'At'} a 20-day low: {_list(sorted(lo))}")
        out.append("; ".join(parts) + ".")
    quiet = [s for s in apos if not any(s in syms(r) for r in stock_rows)]
    if quiet and len(out) < 6:
        out.append(f"{len(quiet)} of {len(apos)} holdings had no new filings or news.")
    return [tidy_written(x) for x in out[:6]]
