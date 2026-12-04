#!/usr/bin/env python3
"""Timing vs borrowing: the daily 200-day rule at 1x, 2x and 3x, against SPY held and a constant 2x fund with no timing.

Reproduces the comparison asked for in the Dec 3 2026 review (item B1), with worst drops on daily closes:
    python3 scripts/replicate_leverage.py            # frozen fixtures (tests/fixtures/prices, data to 2026-12-03)
    python3 scripts/replicate_leverage.py --cache    # the live build cache (.cache/market-data) and FRED
Model: SPY total-return (dividend-adjusted) as the fund; leveraged funds rebuilt daily as leverage x SPY's return minus
financing at T-bills + 0.6% on the borrowed part and the real fund's fee; signal = the S&P 500 total-return series
(as Gayed and Bilello published) or the price index (--price); switch at the next day's close; 0.10% per switch.
Window: from the first month-end on or after 1993-01-29 to 2026-11-30. Volatility from daily returns.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_strategies as bs  # noqa: E402

if "--cache" not in sys.argv:
    FIX = ROOT / "tests" / "fixtures" / "prices"
    bs.CACHE = FIX
    tb = json.loads((FIX / "TB3MS.json").read_text())
else:
    tb = bs.fred("TB3MS")
START, END = dt.date(1993, 1, 29), dt.date(2026, 11, 30)


def summary(eq: dict) -> dict:
    ds = [d for d in sorted(eq) if START <= d <= END]
    yrs = (ds[-1] - ds[0]).days / 365.25
    cagr = (eq[ds[-1]] / eq[ds[0]]) ** (1 / yrs) - 1
    rets = [eq[b] / eq[a] - 1 for a, b in zip(ds, ds[1:])]
    vol = statistics.pstdev(rets) * math.sqrt(252)
    pk, dd = 0.0, 0.0
    for d in ds:
        pk = max(pk, eq[d]); dd = min(dd, eq[d] / pk - 1)
    return {"cagr": cagr * 100, "vol": vol * 100, "dd": dd * 100, "rpv": cagr / vol}


def main() -> int:
    spy = bs.daily("SPY")
    src = "price" if "--price" in sys.argv else "total_return"
    sig, label = bs.signal_series("SPY", src)
    rows = [("SPY, held", spy)]
    for lev, fee in ((1, 0.0), (2, 0.0089), (3, 0.0091)):
        fund = spy if lev == 1 else bs.leveraged(spy, lev, fee, tb)
        rows.append((f"{lev}x with the daily 200-day rule", bs.trend_daily(sig, fund, tb)[0]))
    rows.append(("2x held, no timing", bs.leveraged(spy, 2, 0.0089, tb)))
    print(f"Signal: {label}. {START} to {END}, daily closes.")
    print(f"{'':34s} {'a year':>8s} {'volatility':>11s} {'worst drop':>11s} {'return/vol':>11s}")
    for name, eq in rows:
        s = summary(eq)
        print(f"{name:34s} {s['cagr']:7.1f}% {s['vol']:10.1f}% {s['dd']:10.1f}% {s['rpv']:11.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
