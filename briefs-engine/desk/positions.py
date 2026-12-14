"""Reads the positions sheet the team maintains, and checks every symbol
against NSE's company list so typos are caught instead of silently missed."""
from __future__ import annotations

import csv
import difflib
import io
import os
import re
from dataclasses import dataclass, field

SUFFIXES = re.compile(r"\b(limited|ltd\.?|the)\b", re.I)


@dataclass
class Position:
    symbol: str
    company: str
    isin: str
    quantity: float
    side: str
    avg_price: float | None
    book: str
    trader: str
    notes: str
    aliases: list[str] = field(default_factory=list)
    account: str = "Desk"

    @property
    def label(self) -> str:
        return f"{self.side} {self.quantity:,.0f}" if self.quantity else ""


def clean_name(name: str) -> str:
    return re.sub(r"\s+", " ", SUFFIXES.sub("", name)).strip(" .,")


def load_master(raw: bytes) -> dict[str, dict]:
    """NSE EQUITY_L.csv → {SYMBOL: {name, isin}}."""
    text = raw.decode("utf-8-sig", errors="replace")
    out = {}
    for row in csv.DictReader(io.StringIO(text)):
        row = {k.strip().upper(): (v or "").strip() for k, v in row.items() if k}
        sym = row.get("SYMBOL")
        if sym:
            out[sym] = {"name": row.get("NAME OF COMPANY", sym),
                        "isin": row.get("ISIN NUMBER", "")}
    return out


def _rows_from_bytes(data: bytes) -> list[dict]:
    if data[:2] == b"PK":  # an Excel workbook
        import openpyxl
        ws = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True).active
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            return []
        head = [str(h or "").strip().lower() for h in rows[0]]
        return [dict(zip(head, r)) for r in rows[1:] if any(c not in (None, "") for c in r)]
    text = data.decode("utf-8-sig", errors="replace")
    return [{(k or "").strip().lower(): v for k, v in r.items()} for r in csv.DictReader(io.StringIO(text))]


def _rows(path: str) -> list[dict]:
    """Reads a CSV or Excel sheet (detected from the file's contents)."""
    return _rows_from_bytes(open(path, "rb").read())


def _num(v) -> float | None:
    try:
        return float(str(v).replace(",", "")) if v not in (None, "") else None
    except ValueError:
        return None


def _account_files(path: str) -> list[tuple[str, str]]:
    """A folder of sheets = one account per file (file name = account name)."""
    if os.path.isdir(path):
        files = sorted(f for f in os.listdir(path)
                       if f.lower().endswith((".csv", ".xlsx", ".xlsm")) and not f.startswith(("~", ".")))
        return [(os.path.splitext(f)[0], os.path.join(path, f)) for f in files]
    return [("", path)]


def load_positions(path: str, master: dict[str, dict]) -> tuple[list[Position], list[str]]:
    """Returns (positions, warnings). Accounts come from an 'account' column in
    one sheet, or from one sheet per account in a folder. Unknown symbols are
    skipped with a 'did you mean' suggestion so the team can fix the sheet."""
    if not os.path.exists(path):
        return [], [f"Positions file not found: {path}"]
    positions, warnings, seen = [], [], {}
    names = {clean_name(v["name"]).upper(): k for k, v in master.items()}
    for file_account, fpath in _account_files(path):
        where = f"{os.path.basename(fpath)} " if file_account else ""
        for i, r in enumerate(_rows(fpath), start=2):
            sym = str(r.get("symbol") or "").strip().upper()
            if not sym:
                continue
            account = (file_account or str(r.get("account") or "").strip() or "Desk")
            qty = _num(r.get("quantity"))
            if sym not in master:
                guess = difflib.get_close_matches(sym, master.keys(), n=3, cutoff=0.6)
                guess += [names[n] for n in difflib.get_close_matches(sym, names.keys(), n=2, cutoff=0.6)
                          if names[n] not in guess]
                hint = f" Did you mean {', '.join(guess[:3])}?" if guess else ""
                warnings.append(f"{where}Row {i} ({account}): '{sym}' is not an NSE symbol, so it is not being tracked.{hint}")
                continue
            side = str(r.get("side") or ("short" if (qty or 0) < 0 else "long")).strip().lower()
            side = side if side in ("long", "short") else "long"
            key = (account, sym)
            if key in seen:
                p = seen[key]
                signed = (p.quantity if p.side == "long" else -p.quantity) + (abs(qty or 0) if side == "long" else -abs(qty or 0))
                p.quantity, p.side = abs(signed), ("long" if signed >= 0 else "short")
                warnings.append(f"{where}Row {i} ({account}): {sym} appears more than once; rows are combined.")
                continue
            aliases = [a.strip() for a in str(r.get("aliases") or "").split(";") if a.strip()]
            p = Position(
                symbol=sym, company=master[sym]["name"], isin=master[sym]["isin"],
                quantity=abs(qty or 0), side=side,
                avg_price=_num(r.get("avg_price")), book=str(r.get("book") or "").strip(),
                trader=str(r.get("trader") or "").strip(), notes=str(r.get("notes") or "").strip(),
                aliases=aliases, account=account)
            seen[key] = p
            positions.append(p)
    return positions, warnings


def by_account(positions: list[Position]) -> dict[str, dict[str, Position]]:
    out: dict[str, dict[str, Position]] = {}
    for p in positions:
        out.setdefault(p.account, {})[p.symbol] = p
    return out


def unique_by_symbol(positions: list[Position]) -> list[Position]:
    """One entry per stock across all accounts (aliases merged), for matching."""
    out: dict[str, Position] = {}
    for p in positions:
        if p.symbol in out:
            out[p.symbol].aliases = sorted(set(out[p.symbol].aliases) | set(p.aliases))
        else:
            out[p.symbol] = Position(**{**p.__dict__, "aliases": list(p.aliases)})
    return list(out.values())
