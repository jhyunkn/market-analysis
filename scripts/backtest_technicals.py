#!/usr/bin/env python3
"""Do the common technical signals tell us anything about what a stock does next? Writes data/technicals.json:
each signal's track record on every rated stock and fund since 2017 (not crypto), and each stock's readings today.

Signals (textbook definitions and expected direction fixed before testing; dated the day they happen, no peeking):
  macd_bull / macd_bear    MACD(12,26) crosses above / below its 9-day signal line          + / -
  golden / death           50-day average crosses above / below the 200-day                 + / -
  above200 / below200      close crosses above / below the 200-day average                  + / -
  bb_low / bb_high         close moves below the lower / above the upper Bollinger band (20, 2)   + / -  (snap back)
  high52 / low52           first 52-week closing high / low in 20 days                      + / -  (momentum)
  vol_up / vol_down        volume 2x its 50-day average on a day up / down 3% or more       + / -
  adx_up / adx_down        ADX(14) crosses above 25 with buyers / sellers in control         + / -
Measure: return over the next 21 trading days (and 63) minus the average return of all these stocks over the same
days, so a market-wide move does not count. Signals are grouped by month and the t-statistic uses monthly averages.
"Works" (fixed in advance, same bar as the RSI test): ahead of the market in the expected direction in both halves
(split 2022-01-01) and |t| >= 2 at 21 days. Standard library only; reads the OHLC cache build_data.py fills.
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
OUT = ROOT / "data" / "technicals.json"
SPLIT = "2022-01-01"
HS = (21, 63)
SIG = {
    "macd_bull": ("MACD crosses above its signal line", 1), "macd_bear": ("MACD crosses below its signal line", -1),
    "golden": ("50-day average crosses above the 200-day (golden cross)", 1), "death": ("50-day average crosses below the 200-day (death cross)", -1),
    "above200": ("Price crosses above the 200-day average", 1), "below200": ("Price crosses below the 200-day average", -1),
    "bb_low": ("Price drops below the lower Bollinger band", 1), "bb_high": ("Price rises above the upper Bollinger band", -1),
    "high52": ("New 52-week high", 1), "low52": ("New 52-week low", -1),
    "vol_up": ("Heavy volume (2x normal) on a 3%+ up day", 1), "vol_down": ("Heavy volume (2x normal) on a 3%+ down day", -1),
    "adx_up": ("Strong trend starts (ADX above 25), buyers in control", 1), "adx_down": ("Strong trend starts (ADX above 25), sellers in control", -1),
}


def load(sym: str):
    try:
        d = json.loads((CACHE / f"{sym.replace('^', '_')}_ohlc.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    ks = sorted(k for k, v in d.items() if v and all(x is not None for x in v[:4]) and v[3] > 0)
    if len(ks) < 300:
        return None
    return ks, *[[float(d[k][j] or 0) for k in ks] for j in range(5)]


def ema(x: list[float], n: int) -> list[float]:
    a, out = 2 / (n + 1), []
    for i, v in enumerate(x):
        out.append(v if i == 0 else out[-1] + a * (v - out[-1]))
    return out


def sma(x: list[float], n: int) -> list[float | None]:
    out, s = [None] * len(x), 0.0
    for i, v in enumerate(x):
        s += v
        if i >= n:
            s -= x[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def rsi(c: list[float], n: int = 14) -> list[float | None]:
    out: list[float | None] = [None] * len(c)
    ag = al = 0.0
    for i in range(1, len(c)):
        ch = c[i] - c[i - 1]
        g, l = max(ch, 0), max(-ch, 0)
        if i <= n:
            ag += g / n; al += l / n
        else:
            ag = (ag * (n - 1) + g) / n; al = (al * (n - 1) + l) / n
        if i >= n:
            out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def adx(h, l, c, n: int = 14):
    """Wilder's ADX with +DI / -DI"""
    L = len(c)
    pdi, mdi, ax = [None] * L, [None] * L, [None] * L
    tr = pdm = mdm = 0.0
    dxs = []
    for i in range(1, L):
        up, dn = h[i] - h[i - 1], l[i - 1] - l[i]
        p = up if up > dn and up > 0 else 0.0
        m = dn if dn > up and dn > 0 else 0.0
        t = max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
        if i <= n:
            tr += t; pdm += p; mdm += m
        else:
            tr = tr - tr / n + t; pdm = pdm - pdm / n + p; mdm = mdm - mdm / n + m
        if i >= n and tr > 0:
            pdi[i], mdi[i] = 100 * pdm / tr, 100 * mdm / tr
            s = pdi[i] + mdi[i]
            dx = 100 * abs(pdi[i] - mdi[i]) / s if s else 0.0
            dxs.append(dx)
            if len(dxs) == n:
                ax[i] = sum(dxs) / n
            elif len(dxs) > n:
                ax[i] = (ax[i - 1] * (n - 1) + dx) / n
    return ax, pdi, mdi


def indicators(ks, o, h, l, c, v):
    m12, m26 = ema(c, 12), ema(c, 26)
    macd = [a - b for a, b in zip(m12, m26)]
    sig = ema(macd, 9)
    ma20, ma50, ma200, vol50 = sma(c, 20), sma(c, 50), sma(c, 200), sma(v, 50)
    sd20 = [None] * len(c)
    for i in range(19, len(c)):
        w = c[i - 19:i + 1]
        m = sum(w) / 20
        sd20[i] = math.sqrt(sum((x - m) ** 2 for x in w) / 20)
    ax, pdi, mdi = adx(h, l, c)
    return {"macd": macd, "sig": sig, "ma20": ma20, "ma50": ma50, "ma200": ma200, "vol50": vol50, "sd20": sd20,
            "adx": ax, "pdi": pdi, "mdi": mdi, "rsi": rsi(c)}


def signals_at(i: int, c, v, I, last52: dict) -> list[str]:
    out = []
    if i < 260:
        return out
    mc, sg = I["macd"], I["sig"]
    if mc[i - 1] <= sg[i - 1] and mc[i] > sg[i]:
        out.append("macd_bull")
    if mc[i - 1] >= sg[i - 1] and mc[i] < sg[i]:
        out.append("macd_bear")
    a50, a200 = I["ma50"], I["ma200"]
    if a50[i - 1] <= a200[i - 1] and a50[i] > a200[i]:
        out.append("golden")
    if a50[i - 1] >= a200[i - 1] and a50[i] < a200[i]:
        out.append("death")
    if c[i - 1] <= a200[i - 1] and c[i] > a200[i]:
        out.append("above200")
    if c[i - 1] >= a200[i - 1] and c[i] < a200[i]:
        out.append("below200")
    lo_b, hi_b = I["ma20"][i] - 2 * I["sd20"][i], I["ma20"][i] + 2 * I["sd20"][i]
    plo, phi = I["ma20"][i - 1] - 2 * I["sd20"][i - 1], I["ma20"][i - 1] + 2 * I["sd20"][i - 1]
    if c[i - 1] >= plo and c[i] < lo_b:
        out.append("bb_low")
    if c[i - 1] <= phi and c[i] > hi_b:
        out.append("bb_high")
    w = c[i - 252:i]
    if c[i] > max(w) and i - last52.get("h", -99) > 20:
        out.append("high52"); last52["h"] = i
    if c[i] < min(w) and i - last52.get("l", -99) > 20:
        out.append("low52"); last52["l"] = i
    r = c[i] / c[i - 1] - 1
    if I["vol50"][i - 1] and v[i] >= 2 * I["vol50"][i - 1] > 0:
        if r >= 0.03:
            out.append("vol_up")
        elif r <= -0.03:
            out.append("vol_down")
    ax = I["adx"]
    if ax[i] is not None and ax[i - 1] is not None and ax[i - 1] <= 25 < ax[i]:
        out.append("adx_up" if I["pdi"][i] > I["mdi"][i] else "adx_down")
    return out


def swings(h, l, c, i, look=126, k=5):
    """support: swing lows (lowest low within k bars each side) below price; resistance: swing highs above"""
    sup, res = [], []
    for j in range(max(k, i - look), i - k + 1):
        if l[j] == min(l[j - k:j + k + 1]) and l[j] < c[i]:
            sup.append(l[j])
        if h[j] == max(h[j - k:j + k + 1]) and h[j] > c[i]:
            res.append(h[j])
    return sorted(sup, reverse=True)[:2], sorted(res)[:2]


def main() -> int:
    summ = json.loads((ROOT / "data" / "outlook_summary.json").read_text(encoding="utf-8"))
    syms = [r["symbol"] for r in summ["rows"] if r.get("group") != "Crypto"]
    data, fwd = {}, {H: {} for H in HS}
    for s in syms:
        x = load(s)
        if not x:
            continue
        ks, o, h, l, c, v = x
        data[s] = x
        for H in HS:
            for i in range(len(c) - H):
                fwd[H].setdefault(ks[i], []).append(c[i + H] / c[i] - 1)
    avg = {H: {d: statistics.fmean(v) for d, v in fwd[H].items() if len(v) >= 50} for H in HS}
    events = {k: [] for k in SIG}
    today = {}
    for s, (ks, o, h, l, c, v) in data.items():
        I = indicators(ks, o, h, l, c, v)
        last52: dict = {}
        recent = []
        for i in range(260, len(c)):
            sg = signals_at(i, c, v, I, last52)
            for k in sg:
                ex = {}
                for H in HS:
                    if i + H < len(c) and ks[i] in avg[H]:
                        ex[H] = c[i + H] / c[i] - 1 - avg[H][ks[i]]
                if ex:
                    events[k].append((ks[i], ex))
                if i >= len(c) - 10:
                    recent.append({"signal": k, "date": ks[i]})
        i = len(c) - 1
        sup, res = swings(h, l, c, i)
        a200, a50 = I["ma200"][i], I["ma50"][i]
        today[s] = {
            "asof": ks[i], "close": round(c[i], 4), "rsi": round(I["rsi"][i], 1) if I["rsi"][i] is not None else None,
            "macd_above_signal": I["macd"][i] > I["sig"][i],
            "vs_ma50_pct": round((c[i] / a50 - 1) * 100, 1) if a50 else None, "vs_ma200_pct": round((c[i] / a200 - 1) * 100, 1) if a200 else None,
            "ma50_above_ma200": (a50 > a200) if a50 and a200 else None,
            "bb_pos": round((c[i] - (I["ma20"][i] - 2 * I["sd20"][i])) / (4 * I["sd20"][i]), 2) if I["sd20"][i] else None,
            "adx": round(I["adx"][i], 1) if I["adx"][i] is not None else None,
            "buyers_in_control": (I["pdi"][i] > I["mdi"][i]) if I["pdi"][i] is not None else None,
            "vol_ratio": round(v[i] / I["vol50"][i], 2) if I["vol50"][i] else None,
            "support": [round(x, 4) for x in sup], "resistance": [round(x, 4) for x in res],
            "recent": recent[-6:],
        }
    track = {}
    for k, (name, exp) in SIG.items():
        ev = events[k]
        res = {"name": name, "expect": "up" if exp > 0 else "down", "signals": len(ev)}
        for H in HS:
            by_m: dict = {}
            for d, ex in ev:
                if H in ex:
                    by_m.setdefault(d[:7], []).append(ex[H])
            ms = sorted(by_m)
            mv = [statistics.fmean(by_m[m]) for m in ms]
            if len(mv) < 12:
                continue
            mean, sd = statistics.fmean(mv), statistics.stdev(mv)
            t = mean / (sd / math.sqrt(len(mv))) if sd else 0.0
            h1 = [statistics.fmean(by_m[m]) for m in ms if m < SPLIT[:7]]
            h2 = [statistics.fmean(by_m[m]) for m in ms if m >= SPLIT[:7]]
            allx = [x for m in ms for x in by_m[m]]
            res[str(H)] = {"months": len(mv), "excess_pct": round(mean * 100, 2), "t_stat": round(t, 2),
                           "first_half_pct": round(statistics.fmean(h1) * 100, 2) if h1 else None,
                           "second_half_pct": round(statistics.fmean(h2) * 100, 2) if h2 else None,
                           "beat_pct": round(sum(x > 0 for x in allx) / len(allx) * 100)}
        r21 = res.get("21")
        res["works"] = bool(r21 and r21["first_half_pct"] is not None and r21["second_half_pct"] is not None
                            and exp * r21["first_half_pct"] > 0 and exp * r21["second_half_pct"] > 0 and exp * r21["t_stat"] >= 2)
        # opposite of expected, consistently: worth saying (the textbook reading would mislead)
        res["reversed"] = bool(r21 and r21["first_half_pct"] is not None and r21["second_half_pct"] is not None
                               and exp * r21["first_half_pct"] < 0 and exp * r21["second_half_pct"] < 0 and exp * r21["t_stat"] <= -2)
        track[k] = res
    out = {"generated": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
           "asof": summ.get("asof"), "stocks": len(data), "split": SPLIT, "signals": track, "rows": today}
    OUT.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    for k, r in track.items():
        x = r.get("21", {})
        print(f"{k:10} n={r['signals']:>6} 21d {x.get('excess_pct'):+} t={x.get('t_stat')} halves {x.get('first_half_pct')}/{x.get('second_half_pct')} "
              f"63d {r.get('63', {}).get('excess_pct')} works={r['works']} reversed={r['reversed']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
