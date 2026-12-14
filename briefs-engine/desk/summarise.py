"""Optional two-line AI summaries of high-importance filings.

Only the public filing text is sent to the AI service, never positions,
quantities or anything else about the desk. Two checks run on every summary:
no advice language, and no number that is not in the filing itself."""
from __future__ import annotations

import os
import re

ADVICE = re.compile(r"\b(buy|sell|hold|accumulate|trim|should|consider|recommend\w*|"
                    r"opportunit\w*|undervalued|overvalued|target price)\b", re.I)
NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")

PROMPT = """Summarise this Indian stock-exchange filing for a trading desk in at most
two short sentences (max 45 words). State what happened and the key figures.
Only use numbers that appear in the filing text, written the same way.
Never give an opinion or suggest any action.
Style: plain, professional English. No em dashes. No filler words such as
exactly, genuinely, really, very, actually, just, clearly, significantly.

Company: {company} ({symbol})
Filing type: {label}
Filing text:
{text}"""


def _nums(s: str) -> set[str]:
    return {n.replace(",", "").rstrip(".") for n in NUM.findall(s)}


def ok(summary: str, source_text: str) -> bool:
    return not ADVICE.search(summary) and _nums(summary) <= _nums(source_text)


def summarise(row, model: str) -> str | None:
    if not os.environ.get("ANTHROPIC_API_KEY") or len(row["text"] or "") < 60:
        return None
    try:
        import anthropic
        msg = anthropic.Anthropic().messages.create(
            model=model, max_tokens=150,
            messages=[{"role": "user", "content": PROMPT.format(
                company=row["company"], symbol=row["symbol"], label=row["label"],
                text=row["text"][:4000])}])
        s = msg.content[0].text.strip()
    except Exception as e:
        print(f"  [ai] summary skipped: {e}")
        return None
    from .style import tidy_written
    s = tidy_written(s)
    return s if ok(s, f"{row['subject']} {row['text']}") else None
