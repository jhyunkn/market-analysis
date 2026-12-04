#!/usr/bin/env python3
"""Do RSI signals tell us anything about what a stock does next? Writes data/rsi_backtest.json.

Signals (Wilder's 14-period RSI on closes; definitions fixed before testing, the textbook ones):
  oversold        RSI crosses below 30
  overbought      RSI crosses above 70
  bull_div        bullish divergence: a swing low (lowest close within 5 bars either side) below the previous swing low
                  10-60 bars earlier, while RSI at the new low is higher than at the old one, and the old one was under 40
  bear_div        bearish divergence: the mirror at swing highs (higher price high, lower RSI high, old RSI over 60)
A swing point is only known 5 bars after it, so every signal is dated 5 bars after the pivot (no peeking).
Two scales: daily bars (next 21 trading days) and weekly bars (next 13 weeks), the same as the chart's 6-month and
1-/5-year views. Every rated stock and fund (not crypto), prices since 2017.
Measure: the stock's return after the signal minus the average return of all these stocks over the same days, so a
market-wide rally or fall does not count. Signals are grouped by month and the t-statistic uses monthly averages,
because signals bunch together in sell-offs. "Works" (fixed in advance): ahead of the market in the expected direction
in both halves (split 2022-01-01) and |t| >= 2. Oversold and bullish divergence should be followed by gains; overbought
and bearish divergence by losses. Descriptive; the chart marks them either way, labeled with these results.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".cache" / "market-data"
OUT = ROOT / "data" / "rsi_backtest.json"
SPLIT = dt.date(2022, 1, 1)
EXPECT = {"oversold": 1, "overbought": -1, "bull_div": 1, "bear_div": -1}
NAMES = {"oversold": "RSI crosses below 30 (oversold)", "overbought": "RSI crosses above 70 (overbought)",
         "bull_div": "Bullish divergence (lower price low, higher RSI low)", "bear_div": "Bearish divergence (higher price high, lower RSI high)"}


def rsi(c: list[float], n: int = 14) -> list[float | None]:
    out: list[float | None] = [None] * len(c)
    ag = al = 0.0
    for i in range(1, len(c)):
        d = c[i] - c[i - 1]
        g, l_ = max(d, 0.0), max(-d, 0.0)
        if i <= n:
            ag += g / n; al += l_ / n
            if i == n:
                out[i] = 100 - 100 / (1 + ag / al) if al else 100.0
        else:
            ag = (ag * (n - 1) + g) / n; al = (al * (n - 1) + l_) / n
            out[i] = 100 - 100 / (1 + ag / al) if al else 100.0
    return out


def signals(c: list[float], r: list[float | None]) -> list[tuple[int, str]]:
    """(index the signal is known, kind)."""
    out = []
    for i in range(1, len(c)):
        if r[i] is None or r[i - 1] is None:
            continue
        if r[i - 1] >= 30 > r[i]:
            out.append((i, "oversold"))
        if r[i - 1] <= 70 < r[i]:
            out.append((i, "overbought"))
    lows = [i for i in range(5, len(c) - 5) if c[i] == min(c[i - 5:i + 6]) and r[i] is not None]
    highs = [i for i in range(5, len(c) - 5) if c[i] == max(c[i - 5:i + 6]) and r[i] is not None]
    for pts, kind in ((lows, "bull_div"), (highs, "bear_div")):
        for a, b in zip(pts, pts[1:]):
            if not 10 <= b - a <= 60:
                continue
            if kind == "bull_div" and c[b] < c[a] and r[b] > r[a] and r[a] < 40:
                out.append((b + 5, kind))
            if kind == "bear_div" and c[b] > c[a] and r[b] < r[a] and r[a] > 60:
                out.append((b + 5, kind))
    return [(i, k) for i, k in out if i < len(c)]


def weekly(days: list[dt.date], c: list[float]) -> tuple[list[dt.date], list[float]]:
    wd, wc = [], []
    for d, v in zip(days, c):
        if wd and d.isocalendar()[:2] == wd[-1].isocalendar()[:2]:
            wd[-1], wc[-1] = d, v
        else:
            wd.append(d); wc.append(v)
    return wd, wc


def t_of(x: list[float]) -> float | None:
    return round(statistics.mean(x) / statistics.stdev(x) * math.sqrt(len(x)), 2) if len(x) > 2 and statistics.stdev(x) > 0 else None


def main() -> int:
    uni = [u["symbol"] for u in json.loads((ROOT / "config/universe.json").read_text())["symbols"] if u["group"] != "Crypto" and u.get("research", True)]
    series = {}
    for s in uni:
        try:
            d = json.loads((CACHE / f"{s.replace('^', '_')}.json").read_text())
        except (OSError, ValueError):
            continue
        ds = sorted(dt.date.fromisoformat(k) for k in d)
        if len(ds) > 600:
            series[s] = (ds, [float(d[k.isoformat()]) for k in ds])
    if len(series) < 50:
        print("rsi backtest: not enough price history; skipping")
        return 0
    result = {}
    for scale, H in (("daily", 21), ("weekly", 13)):
        data = {s: (v if scale == "daily" else weekly(*v)) for s, v in series.items()}
        # average forward return of all stocks from each date (the market-wide part to remove)
        fwd_all: dict[dt.date, list[float]] = {}
        for s, (ds, c) in data.items():
            for i in range(len(c) - H):
                fwd_all.setdefault(ds[i], []).append(c[i + H] / c[i] - 1)
        base = {d: statistics.fmean(v) for d, v in fwd_all.items() if len(v) >= 30}
        ev: dict[str, list[tuple[dt.date, float, float]]] = {k: [] for k in EXPECT}
        for s, (ds, c) in data.items():
            r = rsi(c)
            for i, kind in signals(c, r):
                if i + H < len(c) and ds[i] in base:
                    f = c[i + H] / c[i] - 1
                    ev[kind].append((ds[i], f - base[ds[i]], f))
        res = {}
        for k, rows in ev.items():
            bym: dict[str, list[float]] = {}
            for d, x, _ in rows:
                bym.setdefault(f"{d.year}-{d.month:02d}", []).append(x)
            m = [statistics.fmean(v) for _, v in sorted(bym.items())]
            h1 = [x for d, x, _ in rows if d < SPLIT]
            h2 = [x for d, x, _ in rows if d >= SPLIT]
            t = t_of(m)
            sgn = EXPECT[k]
            res[k] = {"name": NAMES[k], "signals": len(rows), "months": len(m), "excess_pct": round(statistics.fmean(x for _, x, _ in rows) * 100, 2) if rows else None,
                      "first_half_pct": round(statistics.fmean(h1) * 100, 2) if h1 else None, "second_half_pct": round(statistics.fmean(h2) * 100, 2) if h2 else None,
                      "beat_pct": round(sum(x > 0 for _, x, _ in rows) / len(rows) * 100) if rows else None, "t_stat": t,
                      "works": bool(h1 and h2 and sgn * statistics.fmean(h1) > 0 and sgn * statistics.fmean(h2) > 0 and t is not None and sgn * t >= 2)}
        result[scale] = {"horizon": H, "unit": "trading days" if scale == "daily" else "weeks", "signals": res}
    payload = {"rows": [result], "meta": {"generated_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
               "generator": "scripts/backtest_rsi.py", "stocks": len(series), "split": SPLIT.isoformat(),
               "rule": "ahead of (or, for sell signals, behind) the average stock in both halves and |t| >= 2 in the expected direction",
               "method": __doc__.split("\n", 2)[2].strip()}}
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, separators=(",", ":"), allow_nan=False))
    tmp.replace(OUT)
    for sc, v in result.items():
        print(f"rsi {sc} ({v['horizon']} {v['unit']}):", "; ".join(f"{k} n={x['signals']} {x['excess_pct']:+}% t {x['t_stat']} ({x['first_half_pct']:+}/{x['second_half_pct']:+}){' WORKS' if x['works'] else ''}" for k, x in v["signals"].items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
