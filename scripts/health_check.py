#!/usr/bin/env python3
"""Is the published data current? Compares each dataset with the latest completed NYSE session.

Writes data/health.json (the page shows a warning from it) and prints a report. Exit code 1 when something is
stale, so the workflow can open or update a single GitHub issue; 0 when everything is current.
It also reads data/build_status.json (written by run_step.py): any component whose latest build attempt failed while
an older copy is still published makes the status "degraded", even if every file date looks current.
--as-of 2026-12-04T01:00Z (UTC) checks against a fixed moment instead of the clock, so a test gives the same
answer on any day. --data DIR reads another data folder (tests use frozen fixtures).
Standard library only; the trading calendar comes from scripts/build_strategies.py.
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_strategies import is_trading_day  # noqa: E402
from clock import now_utc  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
for i, a in enumerate(sys.argv):
    if a == "--data" and i + 1 < len(sys.argv):
        DATA = Path(sys.argv[i + 1]).resolve()
ET = ZoneInfo("America/New_York")


def expected_session(now: dt.datetime) -> dt.date:
    """The last session whose close should be published by now (the evening build finishes by about 5 PM ET)."""
    d = now.date()
    if not (is_trading_day(d) and now.time() >= dt.time(17, 15)):
        d -= dt.timedelta(days=1)
        while not is_trading_day(d):
            d -= dt.timedelta(days=1)
    return d


def load(name: str) -> dict | None:
    try:
        return json.loads((DATA / f"{name}.json").read_text())
    except Exception:  # noqa: BLE001
        return None


# The inputs behind the panels, each with the age it may reach before it counts as behind. A file can be rebuilt today
# from an input that stopped updating (FRED, Nasdaq and Cboe all went quiet in December 2026), so the page badges and the
# status line use these ages, not only the build dates. Limits allow for each series' normal publishing lag.
# (key, label, where its date comes from, limit in days, panels that use it)
INPUTS = [
    ("treasury", "Treasury yields", ("fred", "DGS10"), 4, ["regime", "ahead", "drivers"]),
    ("fedfunds", "Fed funds rate", ("fred", "DFF"), 5, ["regime", "drivers"]),
    ("tbill", "T-bill rate (monthly)", ("fred", "TB3MS"), 40, ["strategy", "tqqq"]),
    ("credit", "High-yield credit spread", ("fred", "BAMLH0A0HYM2"), 4, ["regime", "drivers", "market"]),
    ("claims", "Jobless claims", ("fred", "ICSA"), 13, ["regime"]),
    ("fincond", "Financial conditions (Chicago Fed)", ("fred", "NFCI"), 13, ["regime", "drivers"]),
    ("cpi", "Inflation (CPI)", ("fred", "CPIAUCSL"), 80, ["regime", "century"]),
    ("jobs", "Jobs and unemployment", ("fred", "UNRATE"), 75, ["regime"]),
    ("spending", "Retail sales", ("fred", "RSAFS"), 75, ["regime"]),
    ("output", "Industrial production", ("fred", "INDPRO"), 75, ["regime"]),
    ("sentiment", "Consumer sentiment", ("fred", "UMCSENT"), 60, ["regime"]),
    ("gdp", "GDP growth (quarterly)", ("fred", "A191RL1Q225SBEA"), 215, ["regime"]),
    ("gdpnow", "GDPNow (this quarter's growth estimate)", ("fred", "GDPNOW"), 10, ["ahead"]),
    ("analysts", "Analyst targets and ratings", ("step", "refresh_analysts"), 3, ["ratings", "fan"]),
    ("options", "Option-implied ranges", ("options", None), 3, ["ahead", "fan"]),
    ("insiders", "Insider trades (SEC Form 4)", ("flows", "oldest_read"), 8, ["flows"]),
    ("13f", "Fund holdings (13F)", ("flows", "latest_13f_quarter"), 140, ["flows"]),
]


def input_ages(today: dt.date, bst: dict | None) -> list[dict]:
    rs = (load("rates_status") or {}).get("series", {})
    fl, fw = (load("flows") or {}).get("meta", {}), (load("forward") or {"rows": [{}]})["rows"][0]
    steps = {r["component"]: r for r in (bst or {}).get("rows", [])}
    out = []
    for key, label, (kind, ref), limit, panels in INPUTS:
        last, note, est = None, None, False
        if kind == "fred":
            s = rs.get(ref, {})
            last = s.get("official_last") or s.get("last")
            if s.get("official_last"):
                est, note = True, f"carried forward to {s['last']} as an estimate from bond-fund prices"
            elif s.get("source") and s["source"] not in ("FRED", "seed", "last good copy", "missing"):
                note = f"from {s['source']}"
        elif kind == "step":
            last = (steps.get(ref, {}).get("last_success") or "")[:10] or None
        elif kind == "options":
            ats = sorted(o["at"] for o in fw.get("options") or [] if o.get("at"))
            last = ats[len(ats) // 2][:10] if ats else None  # the median read: most chains are at least this fresh
        elif kind == "flows":
            v = fl.get(ref)
            last = v[:10] if v else None
            if key == "13f" and last:  # a quarter's holdings are filed up to 45 days after it ends
                last = (dt.date.fromisoformat(last) + dt.timedelta(days=45)).isoformat()
                note = f"holdings at {fl.get(ref)} quarter end"
        age = (today - dt.date.fromisoformat(last)).days if last else None
        out.append({"key": key, "label": label, "last": last, "age_days": age, "limit_days": limit,
                    "ok": age is not None and age <= limit, "estimated": est, "note": note, "panels": panels})
    return out


def main() -> int:
    now = now_utc().astimezone(ET)
    want = expected_session(now)
    problems, checked = [], {}

    def price_date(label: str, value: str | None) -> None:
        checked[label] = value
        if not value:
            problems.append(f"{label}: no date found")
        elif dt.date.fromisoformat(value[:10]) < want:
            problems.append(f"{label}: on the {value[:10]} close, expected {want}")

    for name in ("outlook_summary", "market", "market_history"):
        j = load(name)
        price_date(name, j and j.get("meta", {}).get("price_asof"))
    f = load("forward")
    price_date("forward", f and f["rows"][0].get("asof"))
    s = load("strategies")
    if s:
        r = s["rows"][0]
        pv = r.get("provisional")
        if pv:
            price_date("strategies", pv.get("asof"))
        else:  # the month has just ended: the decision month should be the latest completed one
            checked["strategies"] = r.get("decided_at")
            if r.get("decided_at") != f"{want.year}-{want.month:02d}":
                problems.append(f"strategies: decided at {r.get('decided_at')}, expected {want.year}-{want.month:02d}")
    else:
        problems.append("strategies: missing")
    for name in ("tqqq_entry", "tqqq_lab"):  # the TQQQ price check and lab carry their own prices
        j = load(name)
        price_date(name, j and j["rows"][0].get("now", {}).get("asof"))
    # the same figure shown in two places must agree (see validate_extra.check_consistency)
    try:
        from validate_extra import check_consistency
        problems.extend("consistency: " + p for p in check_consistency(DATA))
    except Exception as exc:  # noqa: BLE001
        problems.append(f"consistency check could not run: {exc}")
    # a failed rebuild that left yesterday's file in place must not look healthy
    bst = load("build_status")
    degraded = []
    for r in (bst or {}).get("rows", []):
        if r.get("using_previous_artifact"):
            degraded.append(r["component"])
            problems.append(f"degraded: {r['component']} failed at {r.get('last_attempt', '?')[:16].replace('T', ' ')} UTC ({r.get('reason') or 'error'}); "
                            f"the copy from {(r.get('last_success') or 'an earlier build')[:10]} is still shown")
    lv = load("live")
    mc = lv and lv["rows"][0].get("market_close")
    price_date("live", mc and dt.datetime.fromisoformat(mc.replace("Z", "+00:00")).astimezone(ET).date().isoformat())
    for name, hours in (("breadth", 30), ("macro_regime", 30), ("cross_asset", 30), ("flows", 54), ("ratings", 30)):
        j = load(name)
        g = j and j.get("meta", {}).get("generated_at")
        checked[name] = g
        if not g:
            problems.append(f"{name}: missing")
            continue
        age = (now - dt.datetime.fromisoformat(g.replace("Z", "+00:00"))).total_seconds() / 3600
        # weekends and holidays: allow the gap since the last expected build
        gap = (now.date() - want).days * 24
        if age > hours + gap:
            problems.append(f"{name}: last built {age:.0f} hours ago")
    out = {"rows": [{"checked_at": now.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
                     "expected_session": want.isoformat(), "ok": not problems, "degraded": degraded, "problems": problems, "datasets": checked,
                     "inputs": input_ages(now.date(), bst)}],
           "meta": {"generator": "scripts/health_check.py"}}
    (DATA / "health.json").write_text(json.dumps(out, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"expected session {want}; " + ("all current" if not problems else f"{len(problems)} problem(s):"))
    for p in problems:
        print("  - " + p)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
