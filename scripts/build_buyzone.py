#!/usr/bin/env python3
"""Buy price vs time: for a buy order placed below today's price, the chance it fills within 1 week to 6 months,
when a fill most likely comes, the price with even odds per horizon, and what waiting cost when the dip never came.
Writes data/buyzone.json. Standard library only; reads the daily OHLC cache that build_data.py fills.

Model (chosen by a walk-forward test on 2020-2026, each year scored by a model trained only on earlier years):
  y = log(lowest low over the next H trading days / today's close) / (sigma * sqrt(H))
  sigma = daily volatility, 3/4 weight on the last 20 days and 1/4 on the last year; scale = sigma**0.9 * sqrt(H).
Fill odds come from the distribution of y pooled over every stock and day since 2018 (fat tails included).
18 chart-pattern and macro conditions (trend, drawdown, recent move, beta, VIX level and term structure, rates,
credit spreads, dollar, Fed moves, yield curve, S&P trend) were tested as extra inputs: none improved the odds
consistently out of sample, so they are left out and the test is published with the data.
Confidence: odds that are right on average can still be off in a single year (2020 crash, 2022 bear). Each number
carries the range the model missed by in 5 of 7 test years at that odds level and horizon (`range`, `by_band`).
"""
from __future__ import annotations

import bisect
import datetime as dt
import json
import math
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".cache" / "market-data"
OUT = ROOT / "data" / "buyzone.json"
HS = [5, 10, 21, 42, 63, 126]          # trading days: 1 week, 2 weeks, 1, 2, 3, 6 months
LEVELS = [0.03, 0.05, 0.10, 0.15, 0.20]
W20 = 0.75                              # weight of last-month volatility (best in the walk-forward test)
EXP = 0.9                               # dips grow a bit slower than volatility: sigma**0.9 beat sigma at 1, 3 and 6 months
STEP = 3                                # sample every 3rd day for the pooled distribution
WINDOWS = [("within 2 weeks", 0, 10), ("weeks 3-4", 10, 21), ("months 2-3", 21, 63), ("months 4-6", 63, 126)]
TESTED = ["trend vs 200-day", "trend vs 50-day", "drop from 1-year high", "last week's move", "last month's move",
          "distance above the 20-day low", "volatility rising or falling", "beta to the S&P 500", "S&P 500 trend",
          "S&P 500 last month", "VIX level", "VIX vs 3-month VIX (fear term structure)", "VIX vs actual swings",
          "10-year yield change", "credit spread change", "dollar change", "Fed rate change", "yield curve"]


def load(sym: str):
    try:
        d = json.loads((CACHE / f"{sym.replace('^', '_')}_ohlc.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    ks = sorted(k for k, v in d.items() if v and v[2] and v[3] and v[2] > 0 and v[3] > 0)
    if len(ks) < 300:
        return None
    return ks, [float(d[k][2]) for k in ks], [float(d[k][3]) for k in ks]


def is_crypto(ks: list[str]) -> bool:
    return sum(dt.date.fromisoformat(k).weekday() >= 5 for k in ks[-60:]) > 10


def sigmas(cl: list[float]) -> list[float | None]:
    """blended daily volatility at each day (running sums, O(n))"""
    lr = [0.0] + [math.log(cl[i] / cl[i - 1]) for i in range(1, len(cl))]
    sq = [x * x for x in lr]
    c = [0.0]
    for x in sq:
        c.append(c[-1] + x)
    out: list[float | None] = [None] * len(cl)
    for i in range(252, len(cl)):
        s20 = (c[i + 1] - c[i - 19]) / 20
        s252 = (c[i + 1] - c[i - 251]) / 252
        v = W20 * s20 + (1 - W20) * s252
        out[i] = math.sqrt(v) if v > 0 else None
    return out


def future_min(lo: list[float], H: int) -> list[float | None]:
    """lowest low over days i+1..i+H (monotone deque)"""
    n, out, dq = len(lo), [None] * len(lo), []
    for j in range(n - 1, -1, -1):  # window (j, j+H]; build from the right
        k = j + 1
        if k < n:
            while dq and lo[dq[-1]] >= lo[k]:
                dq.pop()
            dq.append(k)
            while dq and dq[0] > j + H:
                dq.pop(0)
            if j + H < n:
                out[j] = lo[dq[0]]
    return out


def scale(sig: float, h: int) -> float:
    return sig ** EXP * math.sqrt(h)


def horizon(H: int, crypto: bool) -> int:
    return round(H * 365 / 252) if crypto else H


def pooled(symbols: list[str], crypto: bool = False):
    """rows: (date, sym, y_by_H, end_ret_by_H, sig) for stock-days; crypto (7-day calendar) only when asked, as its
    own list: it is scored but never used to build the odds"""
    rows = []
    for s in symbols:
        x = load(s)
        if not x:
            continue
        ks, lo, cl = x
        if is_crypto(ks) != crypto:
            continue
        sg = sigmas(cl)
        mins = {H: future_min(lo, horizon(H, crypto)) for H in HS}
        for i in range(260, len(cl), STEP):
            if not sg[i]:
                continue
            ys, rs = {}, {}
            for H in HS:
                m = mins[H][i]
                if m is not None:
                    ys[H] = math.log(m / cl[i]) / scale(sg[i], horizon(H, crypto))
                    rs[H] = math.log(cl[i + horizon(H, crypto)] / cl[i])
            if ys:
                rows.append((ks[i], s, ys, rs, sg[i]))
    return rows


def p_le(cdf: list[float], z: float) -> float:
    return bisect.bisect_right(cdf, z) / len(cdf)


def kind(sym: str, sig: float, groups: dict) -> str:
    g = groups.get(sym)
    if g in ("Leveraged ETFs", "Crypto"):
        return g
    return "moves under 1.5% a day" if sig < 0.015 else "1.5-3% a day" if sig < 0.03 else "3-5% a day" if sig < 0.05 else "over 5% a day"


def walk_forward(rows, crows=(), groups=None) -> dict:
    """Score the model on each year 2020+ using only earlier data; compare with each stock's own fill history."""
    out = {}
    for H in HS:
        cal, s_m, s_o, n, years, yb, kd = {}, 0.0, 0.0, 0, [], {}, {}
        for year in range(2020, dt.date.today().year + 1):
            gap = f"{year - 1}-{'07' if H >= 126 else '10'}-01"
            tr = [r for r in rows if r[0] < gap and H in r[2]]
            te = [r for r in rows if f"{year}-01-01" <= r[0] < f"{year + 1}-01-01" and H in r[2]]
            if not te or len(tr) < 5000:
                continue
            cdf = sorted(r[2][H] for r in tr)
            own: dict = {}
            for r in tr:
                for d in LEVELS:
                    a = own.setdefault((r[1], d), [0, 0])
                    a[0] += 1
                    a[1] += r[2][H] * scale(r[4], H) <= math.log(1 - d)
            ym = yo = yn = 0
            for r in te:
                for d in LEVELS:
                    z = math.log(1 - d) / scale(r[4], H)
                    hit = r[2][H] <= z
                    p = p_le(cdf, z)
                    a = own.get((r[1], d))
                    if not a or a[0] < 30:
                        continue
                    po = a[1] / a[0]
                    ym += (p - hit) ** 2; yo += (po - hit) ** 2; yn += 1
                    b = min(int(p * 10), 9)
                    c = cal.setdefault(b, [0, 0, 0.0]); c[0] += 1; c[1] += hit; c[2] += p
                    g = yb.setdefault((min(int(p * 5), 4), year), [0, 0, 0.0]); g[0] += 1; g[1] += hit; g[2] += p
                    k = kd.setdefault(kind(r[1], r[4], groups or {}), [0, 0, 0.0]); k[0] += 1; k[1] += hit; k[2] += p
            for r in crows:
                if f"{year}-01-01" <= r[0] < f"{year + 1}-01-01" and H in r[2]:
                    for d in LEVELS:
                        z = math.log(1 - d) / scale(r[4], horizon(H, True))
                        k = kd.setdefault("Crypto", [0, 0, 0.0]); k[0] += 1; k[1] += r[2][H] <= z; k[2] += p_le(cdf, z)
            if yn:
                s_m += ym; s_o += yo; n += yn
                years.append(year)
        out[str(H)] = {
            "years": [years[0], years[-1]] if years else None, "checks": n,
            "brier_model": round(s_m / n, 4) if n else None, "brier_own_history": round(s_o / n, 4) if n else None,
            "calibration": [{"predicted": round(c[2] / c[0] * 100, 1), "actual": round(c[1] / c[0] * 100, 1), "n": c[0]}
                            for _, c in sorted(cal.items())],
            "by_band": bands(yb),
            "by_kind": {k: {"gap": round((v[1] - v[2]) / v[0] * 100, 1), "n": v[0]} for k, v in sorted(kd.items()) if v[0] >= 1000},
        }
    return out


def bands(yb: dict) -> list[dict]:
    """How far off the odds were in each single year, per predicted band (0-20%, 20-40%, ...). The range kept for the
    page is the second-lowest to second-highest year (5 of 7 years inside), so one crash year does not set it alone."""
    out = []
    for b in range(5):
        gaps = {y: round((c[1] - c[2]) / c[0] * 100, 1) for (bb, y), c in sorted(yb.items()) if bb == b and c[0] >= 300}
        if len(gaps) < 3:
            continue
        g = sorted(gaps.values())
        k = 1 if len(g) >= 5 else 0
        worst = max(gaps, key=lambda y: abs(gaps[y]))
        out.append({"from": b * 20, "to": b * 20 + 20, "by_year": gaps, "low": g[k], "high": g[-1 - k],
                    "typical": round(statistics.fmean(abs(v) for v in g), 1), "worst_year": int(worst), "worst": gaps[worst]})
    return out


def band_range(track: dict, H: int, p: float) -> list[float]:
    """p plus the usual single-year miss for odds near p at this horizon, clipped to 0-1"""
    bs = track.get(str(H), {}).get("by_band") or []
    b = next((x for x in bs if x["from"] <= p * 100 < x["to"] or (x["to"] == 100 and p >= 1)), None)
    if not b:
        b = min(bs, key=lambda x: abs((x["from"] + x["to"]) / 2 - p * 100)) if bs else None
    if not b:
        return [round(p, 3), round(p, 3)]
    return [round(min(max(p + b["low"] / 100, 0.0), 1.0), 3), round(min(max(p + b["high"] / 100, 0.0), 1.0), 3)]


def waiting(rows) -> dict:
    """Average result of 'order d below, else buy at the end of H days' minus 'buy now', valued at H; by year."""
    out = {}
    for d, H in ((0.05, 21), (0.05, 63), (0.10, 126)):
        by = {}
        for r in rows:
            if H not in r[2]:
                continue
            end = math.exp(r[3][H])
            hit = r[2][H] * scale(r[4], H) <= math.log(1 - d)
            by.setdefault(r[0][:4], []).append((end / (1 - d) if hit else 1.0) - end)
        yrs = {y: round(statistics.fmean(v) * 100, 2) for y, v in sorted(by.items()) if len(v) > 500}
        allv = [x for v in by.values() for x in v]
        out[f"{int(d * 100)}_{H}"] = {"pct": int(d * 100), "days": H, "avg_edge_pct": round(statistics.fmean(allv) * 100, 2),
                                      "years_waiting_won": sum(v > 0 for v in yrs.values()), "years": len(yrs), "by_year": yrs}
    return out


def main() -> int:
    summ = json.loads((ROOT / "data" / "outlook_summary.json").read_text(encoding="utf-8"))
    syms = [r["symbol"] for r in summ["rows"]]
    pinned = {r["symbol"] for r in summ["rows"] if r.get("pinned")}
    rows = pooled(syms)
    if len(rows) < 50000:
        print(f"only {len(rows)} stock-days in the cache; not enough to build", file=sys.stderr)
        return 1
    cdfs = {H: sorted(r[2][H] for r in rows if H in r[2]) for H in HS}
    groups = {r["symbol"]: r.get("group") for r in summ["rows"]}
    track = walk_forward(rows, pooled(syms, crypto=True), groups)
    out_rows = {}
    for s in syms:
        x = load(s)
        if not x:
            continue
        ks, lo, cl = x
        cr = is_crypto(ks)
        sg = sigmas(cl)[-1]
        if not sg:
            continue
        close = cl[-1]

        def p_fill(d: float, H: int) -> float:
            h = horizon(H, cr)
            return p_le(cdfs[H], math.log(1 - d) / scale(sg, h))

        levels = []
        for d in LEVELS:
            cum, last = {}, 0.0
            for H in HS:
                last = max(last, p_fill(d, H))  # nested windows: odds cannot fall as time grows
                cum[H] = last
            win = {name: round(cum[b] - (cum[a] if a else 0.0), 3) for name, a, b in WINDOWS}
            win["not within 6 months"] = round(1 - cum[126], 3)
            half = next((H for H in HS if cum[H] >= cum[126] / 2), 126)
            levels.append({"pct": int(d * 100), "price": round(close * (1 - d), 4),
                           "p": {str(H): round(cum[H], 3) for H in HS},
                           "range": {str(H): band_range(track, H, cum[H]) for H in HS},
                           "windows": win, "most_likely": max(win, key=win.get), "half_by_days": half})
        even = {}
        for H in (21, 63, 126):
            q = {}
            for p in (0.25, 0.5, 0.75):
                zq = cdfs[H][int(p * (len(cdfs[H]) - 1))]
                q[str(int(p * 100))] = round(min(close, close * math.exp(zq * scale(sg, horizon(H, cr)))), 4)
            even[str(H)] = q
        out_rows[s] = {"close": round(close, 4), "asof": ks[-1], "vol_daily_pct": round(sg * 100, 2), "crypto": cr, "kind": kind(s, sg, groups),
                       "pinned": s in pinned, "levels": levels, "odds_price": even}
    data = {
        "generated": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "asof": summ.get("asof") or max(r["asof"] for r in out_rows.values()),
        "method": {"stock_days": len(rows), "stocks": len({r[1] for r in rows}), "since": min(r[0] for r in rows),
                   "vol_weight_last_month": W20, "horizons_days": HS, "tested_not_used": TESTED},
        "track_record": track,
        "waiting": waiting(rows),
        "rows": out_rows,
    }
    OUT.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    tr = data["track_record"]["63"]
    print(f"buyzone: {len(out_rows)} stocks from {len(rows)} stock-days; 3-month Brier {tr['brier_model']} vs own history {tr['brier_own_history']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
