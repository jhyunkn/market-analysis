#!/usr/bin/env python3
"""Five years of weekly candles for every symbol, with the macro backdrop. Writes data/history/<SYMBOL>.json and
data/history/_macro.json; the page loads one stock's file only when that stock is opened.

Per symbol: weekly open/high/low/close/volume (adjusted for splits and dividends, from the same Yahoo daily bars as the
6-month chart), the 50- and 200-day averages as they stood at each week's last close, how the stock did in each S&P 500
fall of 10% or more in the window (peak to low, and the six months after the low), and its weekly link to the market,
the 10-year yield, the dollar and oil over the five years (one regression, with t-statistics, so a link is only called
clear when |t| >= 2). Descriptive only: none of this was tested as a forecast.

Shared macro file: the S&P 500, the Fed funds rate, the 10-year yield and the VIX each week, and the S&P falls of 10%+.
Runs after build_data.py, which fills the price cache.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import re
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".cache" / "market-data"
OUT = ROOT / "data" / "history"
YEARS = 5
FALL = -10.0  # S&P falls of at least this much (percent from its high) are marked


def safe(sym: str) -> str:
    return re.sub(r"[^A-Za-z0-9-]", "_", sym)


def load(name: str) -> dict[dt.date, object]:
    try:
        d = json.loads((CACHE / f"{name}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {dt.date.fromisoformat(k): v for k, v in d.items() if v is not None}


def week_key(d: dt.date) -> tuple[int, int]:
    y, w, _ = d.isocalendar()
    return y, w


def weekly_last(series: dict[dt.date, float], since: dt.date) -> dict[tuple[int, int], tuple[dt.date, float]]:
    out: dict[tuple[int, int], tuple[dt.date, float]] = {}
    for d in sorted(series):
        if d >= since:
            out[week_key(d)] = (d, float(series[d]))
    return out


def falls(spx: list[tuple[dt.date, float]]) -> list[dict]:
    """S&P 500 falls of 10%+ from a high: peak, low, and the day it got back to the old high (None if not yet)."""
    out, peak_d, peak, low_d, low, inside = [], None, -1.0, None, None, False
    for d, v in spx:
        if v >= peak:
            if inside:
                out.append({"peak": peak_d, "low": low_d, "recovered": d, "depth_pct": round((low / peak - 1) * 100, 1)})
                inside = False
            peak_d, peak, low_d, low = d, v, d, v
            continue
        if v < low:
            low_d, low = d, v
        if (low / peak - 1) * 100 <= FALL:
            inside = True
    if inside:
        out.append({"peak": peak_d, "low": low_d, "recovered": None, "depth_pct": round((low / peak - 1) * 100, 1)})
    return [{k: (v.isoformat() if isinstance(v, dt.date) else v) for k, v in e.items()} for e in out]


def ols(y: list[float], xs: list[list[float]]) -> tuple[list[float], list[float], float] | None:
    """Least squares with an intercept; returns (betas, t-stats, r2) for the regressors (intercept dropped)."""
    n, k = len(y), len(xs) + 1
    if n < 60:
        return None
    X = [[1.0] + [x[i] for x in xs] for i in range(n)]
    xtx = [[sum(X[r][a] * X[r][b] for r in range(n)) for b in range(k)] for a in range(k)]
    xty = [sum(X[r][a] * y[r] for r in range(n)) for a in range(k)]
    # invert xtx (Gauss-Jordan)
    m = [row[:] + [1.0 if i == j else 0.0 for j in range(k)] for i, row in enumerate(xtx)]
    for c in range(k):
        p = max(range(c, k), key=lambda r: abs(m[r][c]))
        if abs(m[p][c]) < 1e-12:
            return None
        m[c], m[p] = m[p], m[c]
        piv = m[c][c]
        m[c] = [v / piv for v in m[c]]
        for r in range(k):
            if r != c and m[r][c]:
                f = m[r][c]
                m[r] = [a - f * b for a, b in zip(m[r], m[c])]
    inv = [row[k:] for row in m]
    b = [sum(inv[a][j] * xty[j] for j in range(k)) for a in range(k)]
    res = [y[r] - sum(b[a] * X[r][a] for a in range(k)) for r in range(n)]
    s2 = sum(e * e for e in res) / (n - k)
    my = statistics.mean(y)
    tss = sum((v - my) ** 2 for v in y)
    t = [b[a] / math.sqrt(s2 * inv[a][a]) if inv[a][a] > 0 and s2 > 0 else 0.0 for a in range(k)]
    return b[1:], t[1:], (1 - sum(e * e for e in res) / tss) if tss else 0.0


def main() -> int:
    spx_d = load("_GSPC")
    if len(spx_d) < 1300:
        print("stock history: S&P 500 history missing; skipping")
        return 0
    last = max(spx_d)
    since = dt.date(last.year - YEARS, last.month, min(last.day, 28))
    spx_w = weekly_last(spx_d, since)
    weeks = sorted(spx_w)
    ffr, tnx, vix = load("fred_DFF"), load("_TNX"), load("_VIX")
    dollar, oil = load("DX-Y.NYB"), load("CL_F")

    def asof(series: dict, d: dt.date):
        for k in range(8):
            v = series.get(d - dt.timedelta(days=k))
            if v is not None:
                return float(v)
        return None

    macro_rows = []
    for w in weeks:
        d, v = spx_w[w]
        r = lambda x, n=2: None if x is None else round(x, n)  # noqa: E731
        macro_rows.append([d.isoformat(), round(v, 2), r(asof(ffr, d)), r(asof(tnx, d)), r(asof(vix, d), 1)])
    spx_all = sorted((d, float(v)) for d, v in spx_d.items())
    episodes = [e for e in falls(spx_all) if (e["recovered"] or "9999") >= since.isoformat()]
    OUT.mkdir(parents=True, exist_ok=True)
    asof_s = last.isoformat()
    (OUT / "_macro.json").write_text(json.dumps({"asof": asof_s, "cols": ["date", "spx", "fed_funds", "y10", "vix"], "weeks": macro_rows,
                                                 "falls": episodes, "meta": {"generator": "scripts/build_stock_history.py",
                                                 "sources": ["Yahoo ^GSPC, ^TNX, ^VIX", "FRED DFF (Fed funds)"],
                                                 "note": f"Weekly, last close of each week; S&P falls of {abs(FALL):.0f}%+ from a high, on daily closes."}},
                                                separators=(",", ":")) + "\n", encoding="utf-8")

    # weekly macro changes for the link regression: market return, 10-year change (points), dollar and oil returns
    def wk_ret(series: dict) -> dict[tuple[int, int], float]:
        wl = weekly_last(series, since - dt.timedelta(days=10))
        ks = sorted(wl)
        return {ks[i]: wl[ks[i]][1] / wl[ks[i - 1]][1] - 1 for i in range(1, len(ks)) if wl[ks[i - 1]][1]}
    tnx_w = weekly_last(tnx, since - dt.timedelta(days=10))
    tk = sorted(tnx_w)
    d10 = {tk[i]: tnx_w[tk[i]][1] - tnx_w[tk[i - 1]][1] for i in range(1, len(tk))}
    mkt, usd, wti = wk_ret(spx_d), wk_ret(dollar), wk_ret(oil)

    uni = json.loads((ROOT / "config/universe.json").read_text(encoding="utf-8"))["symbols"]
    written, keep = 0, {"_macro.json"}
    for u in uni:
        sym = u["symbol"]
        cname = sym.replace("^", "_").replace("=", "_").replace("/", "_")
        bars, closes = load(f"{cname}_ohlc"), load(cname)
        if len(bars) < 60 or not closes:
            continue
        days = sorted(closes)
        cl = [float(closes[d]) for d in days]
        ma = {}
        for i, d in enumerate(days):
            if d < since - dt.timedelta(days=7):
                continue
            ma[d] = (sum(cl[i - 49:i + 1]) / 50 if i >= 49 else None, sum(cl[i - 199:i + 1]) / 200 if i >= 199 else None)
        wk: dict[tuple[int, int], list] = {}
        for d in sorted(bars):
            if d < since:
                continue
            o, h, lo, c, v = bars[d]
            k = week_key(d)
            if k not in wk:
                wk[k] = [d, o, h, lo, c, v]
            else:
                w = wk[k]
                w[0], w[2], w[3], w[4], w[5] = d, max(w[2], h), min(w[3], lo), c, w[5] + v
        rows = []
        for k in sorted(wk):
            d, o, h, lo, c, v = wk[k]
            m50, m200 = ma.get(d, (None, None))
            rd = lambda x: None if x is None else round(x, 4 if x < 10 else 2)  # noqa: E731
            rows.append([d.isoformat(), rd(o), rd(h), rd(lo), rd(c), int(v), rd(m50), rd(m200)])
        if len(rows) < 12:
            continue
        # how it did in each S&P fall, and the six months after the low (daily closes)
        def px(d: dt.date):
            for j in range(8):
                x = closes.get(d - dt.timedelta(days=j))
                if x is not None:
                    return float(x)
            return None
        ep_out = []
        for e in episodes:
            p, lw = dt.date.fromisoformat(e["peak"]), dt.date.fromisoformat(e["low"])
            a, b = px(p), px(lw)
            if a is None or b is None or p < days[0]:
                continue
            after = lw + dt.timedelta(days=182)
            row = {"peak": e["peak"], "low": e["low"], "spx_pct": e["depth_pct"], "stock_pct": round((b / a - 1) * 100, 1)}
            if after <= last:
                s0, s1, c1 = asof(spx_d, lw), asof(spx_d, after), px(after)
                if s0 and s1 and c1:
                    row["spx_after_pct"], row["stock_after_pct"] = round((s1 / s0 - 1) * 100, 1), round((c1 / b - 1) * 100, 1)
            ep_out.append(row)
        # five-year weekly link to the market, rates, dollar and oil
        sr = wk_ret(closes)
        ks = [k for k in sorted(sr) if k in mkt and k in d10 and k in usd and k in wti and week_key(since) <= k]
        link = None
        if len(ks) >= 100:
            fit = ols([sr[k] for k in ks], [[mkt[k] for k in ks], [d10[k] for k in ks], [usd[k] for k in ks], [wti[k] for k in ks]])
            if fit:
                b, t, r2 = fit
                link = {"weeks": len(ks), "r2": round(r2, 2),
                        "market": {"beta": round(b[0], 2), "t": round(t[0], 1)},
                        # per 0.10-point rise in the 10-year yield in a week, the stock's move beyond what the market explains (percent)
                        "rates": {"per_10bp_pct": round(b[1] * 0.10 * 100, 2), "t": round(t[1], 1)},
                        "dollar": {"beta": round(b[2], 2), "t": round(t[2], 1)},
                        "oil": {"beta": round(b[3], 2), "t": round(t[3], 1)}}
        name = safe(sym) + ".json"
        keep.add(name)
        payload = {"symbol": sym, "asof": rows[-1][0], "cols": ["date", "open", "high", "low", "close", "volume", "ma50", "ma200"], "weeks": rows,
                   "falls": ep_out, "link": link}
        (OUT / name).write_text(json.dumps(payload, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8")
        written += 1
    # Self-check before keeping the new files: the S&P fund must have about five years of weeks ending at the latest close.
    try:
        chk = json.loads((OUT / "SPY.json").read_text(encoding="utf-8"))
        assert len(chk["weeks"]) >= 250 and chk["weeks"][-1][0] == asof_s and len(macro_rows) >= 250, "history too short or stale"
    except Exception as exc:  # noqa: BLE001
        print(f"::warning::stock history failed its check ({exc}); keeping the last published files")
        import subprocess
        subprocess.run(["git", "checkout", "--", "data/history"], cwd=ROOT, check=False)
        return 1
    for p in OUT.glob("*.json"):  # symbols dropped from the list
        if p.name not in keep:
            p.unlink()
    print(f"stock history: {written} symbols, {len(weeks)} weeks from {weeks and spx_w[weeks[0]][0]}, {len(episodes)} S&P falls of 10%+")
    return 0 if written else 1


if __name__ == "__main__":
    sys.exit(main())
