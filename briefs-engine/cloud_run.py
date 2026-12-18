"""Runs the briefs engine against private storage (Cloudflare R2 on GitHub,
or a local folder for testing).

    python cloud_run.py collect            # every 30 minutes: store every filing and headline
    python cloud_run.py reports            # 06:30 IST: one more collection, then the reports
    python cloud_run.py reports --force    # make today's reports again
    python cloud_run.py check              # test every source once

Offline test:  FININGALE_STORAGE_DIR=/tmp/st python cloud_run.py reports --fixture sample_data --now "2026-11-04 06:30"
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import sys
import types

import run
from desk.cloud import get_json, put_json, storage_from_env
from desk.sources import Fetcher, IST, collect
from desk.store import Store

STATE_FILES = [("state/desk.sqlite", "desk.sqlite"), ("state/EQUITY_L.csv", "EQUITY_L.csv"),
               ("state/amfi-mcap.csv", "amfi-mcap.csv"), ("state/bse-scrips.json", "bse-scrips.json")]


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["collect", "reports", "check"])
    ap.add_argument("--force", action="store_true", help="reports: make them again even if today's exist")
    ap.add_argument("--fixture", help="read feeds and prices from this folder (offline test)")
    ap.add_argument("--now", help="pretend it is this IST time (YYYY-MM-DD HH:MM)")
    ap.add_argument("--config", default=os.path.join(run.HERE, "config.yaml"))
    ap.add_argument("--since-hours", type=float, help="reports: cover the last N hours (1 to 168)")
    a = ap.parse_args()
    if a.since_hours is None and (os.environ.get("SINCE_HOURS") or "").strip():
        try:   # from the GitHub "Run workflow" form; anything that isn't a number is ignored
            a.since_hours = float(os.environ["SINCE_HOURS"])
        except ValueError:
            a.since_hours = None
    if a.since_hours is not None and not 1 <= a.since_hours <= 168:
        a.since_hours = None

    cfg = run.load_cfg(a.config)
    data_dir = os.path.join(run.HERE, "data")
    os.makedirs(data_dir, exist_ok=True)
    # The source check reads only public feeds, so it needs no storage (its job has no keys).
    st = storage_from_env() if a.cmd != "check" else None
    for key, name in STATE_FILES if st else []:   # bring the stored state down
        raw = st.get(key)
        if raw:
            open(os.path.join(data_dir, name), "wb").write(raw)
    args = types.SimpleNamespace(now=a.now, fixture=a.fixture, no_alerts=True, since_hours=a.since_hours)
    now = run._now(args)
    fetcher = Fetcher(a.fixture)

    if a.cmd == "check":
        items, health = collect(cfg, fetcher, [], [], run.bse_maps(cfg, args, fetcher))
        if (cfg.get("bse") or {}).get("enabled"):
            codes, slugs = run.bse_maps(cfg, args, fetcher)
            health["BSE company list"] = f"ok ({len(codes)} matched by ISIN)" if codes else "failed: not readable"
        from desk import desklists, nseapi, volumes
        health.update({f"NSE {k}": v for k, v in desklists.fetch(fetcher, cfg)["health"].items()})
        health.update({f"NSE {k}": v for k, v in nseapi.fetch(fetcher, cfg, now)["health"].items()})
        try:
            d, raw = now.date() - dt.timedelta(days=1), None
            for _ in range(7):
                if d.weekday() < 5:
                    try:
                        raw = fetcher.get(volumes.URL.format(d=d), f"bhavcopy {d:%Y%m%d}", timeout=15)
                        break
                    except Exception:
                        pass
                d -= dt.timedelta(days=1)
            health["NSE bhavcopy"] = f"ok ({len(volumes.parse(raw))} stocks, {d:%d %b})" if raw else "failed: no file in 7 days"
        except Exception as e:
            health["NSE bhavcopy"] = f"failed: {type(e).__name__}"
        for k, v in health.items():
            print(f"{'OK ' if str(v).startswith('ok') else 'FAIL'} {k}: {v}")
        return 0 if all(str(v).startswith("ok") for v in health.values()) else 1

    status = get_json(st, "status.json", {}) or {}
    store = Store(os.path.join(data_dir, "desk.sqlite"))
    rc = 0
    rc = run.run_collect(cfg, args, store, fetcher)
    health = json.loads(store.get_state("last_health", "{}") or "{}")
    failing = [k for k, v in health.items() if not str(v).startswith("ok")]
    status["last_collect"] = now.isoformat()
    status["sources"] = {"ok": len(health) - len(failing), "total": len(health), "failing": failing}

    if a.cmd == "reports":
        rc = make_reports(st, cfg, args, store, fetcher, now, status, a.force)

    store.commit()
    store.db.close()
    for key, name in STATE_FILES:          # and put it back
        p = os.path.join(data_dir, name)
        if os.path.exists(p):
            st.put(key, open(p, "rb").read())
    status["updated_at"] = now.isoformat()
    put_json(st, "status.json", status)
    return rc


def make_reports(st, cfg, args, store, fetcher, now, status, force) -> int:
    date = f"{now:%Y-%m-%d}"
    if not force and get_json(st, f"reports/{date}/manifest.json"):
        print(f"Reports for {date} already exist; use --force to make them again.")
        return 0
    raw = st.get("positions/latest")
    if not raw:
        status["last_report_error"] = "No positions uploaded yet. Upload the evening positions on finingale.com/briefs."
        print(status["last_report_error"])
        return 1
    path = os.path.join(run.HERE, "data", "positions_upload" + (".xlsx" if raw[:2] == b"PK" else ".csv"))
    for old in ("positions_upload.csv", "positions_upload.xlsx"):
        if os.path.exists(os.path.join(run.HERE, "data", old)):
            os.remove(os.path.join(run.HERE, "data", old))
    open(path, "wb").write(raw)
    cfg = {**cfg, "positions_file": path, "reports": {**(cfg.get("reports") or {}), "email_to": []}}

    rcfg = cfg["reports"]
    out_dir = os.path.join(run.HERE, rcfg.get("output_dir", "reports"), date)
    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    rc = run.run_reports(cfg, args, store, fetcher)
    if rc != 0:
        status["last_report_error"] = "The reports could not be made; see the run log on GitHub."
        return rc
    manifest = json.load(open(os.path.join(out_dir, "manifest.json")))

    for f in sorted(os.listdir(out_dir)):
        if f == "index.html":
            continue  # the website lists the reports itself
        st.put(f"reports/{date}/{f}", open(os.path.join(out_dir, f), "rb").read())

    keep = int(rcfg.get("keep_days", 30))
    index = [d for d in (get_json(st, "reports/index.json", []) or []) if d.get("date") != date]
    index.insert(0, {k: manifest[k] for k in ("date", "generated_at", "period", "accounts", "zip", "warnings", "sample")})
    index.sort(key=lambda d: d["date"], reverse=True)
    for old in index[keep:]:
        for key in st.list(f"reports/{old['date']}/"):
            st.delete(key)
    put_json(st, "reports/index.json", index[:keep])

    status.update({"last_report": manifest["generated_at"], "report_date": date,
                   "warnings": manifest["warnings"], "pdf_problems": manifest["pdf_problems"],
                   "accounts": len(manifest["accounts"]), "prices": manifest["prices"]})
    status.pop("last_report_error", None)
    print(f"Uploaded {len(manifest['accounts'])} reports for {date}.")
    return 0


def _safe_main() -> int:
    """In public logs (FININGALE_QUIET=1), an error shows only its type and
    where it happened: never its message, which could quote sheet contents."""
    if not run.QUIET:
        return main()
    try:
        return main()
    except SystemExit:
        raise
    except BaseException as e:
        import traceback
        tb = traceback.extract_tb(e.__traceback__)
        where = " <- ".join(f"{os.path.basename(f.filename)}:{f.lineno} {f.name}" for f in reversed(tb[-4:]))
        print(f"FAILED: {type(e).__name__} at {where}")
        return 1


if __name__ == "__main__":
    sys.exit(_safe_main())
