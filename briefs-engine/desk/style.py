"""House style for everything Finingale writes: no em dashes, no filler words,
plain professional wording. Applied to report text and AI summaries."""
from __future__ import annotations

import re

FILLER = re.compile(
    r"\b(exactly|genuinely|really|very|actually|basically|essentially|literally|truly|simply|just|"
    r"quite|totally|absolutely|definitely|certainly|clearly|obviously|incredibly|extremely|"
    r"significantly|notably|importantly|interestingly)\b[ ,]*", re.I)
DASHES = re.compile(r"\s*[—―]\s*")  # em dash and horizontal bar


def tidy(s: str) -> str:
    """For any text shown in a report, including third-party headlines:
    em dashes become a spaced hyphen, whitespace is normalised."""
    if not s:
        return s or ""
    s = DASHES.sub(" - ", s)
    return re.sub(r"\s{2,}", " ", s).strip()


def tidy_written(s: str) -> str:
    """For text Finingale writes itself (AI summaries): also removes filler words."""
    s = FILLER.sub("", tidy(s))
    s = re.sub(r"\s{2,}", " ", s).strip()
    s = re.sub(r"\s+([,.;:])", r"\1", s)
    # restore a capital letter at the start of each sentence
    return re.sub(r"(^|[.!?]\s+)([a-z])", lambda m: m.group(1) + m.group(2).upper(), s)
