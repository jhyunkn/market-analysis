#!/usr/bin/env python3
"""TQQQ lab: ways to own TQQQ that buy low, sell high or step aside in bear markets, tested day by day.
Writes data/tqqq_lab.json. Run after build_data.py (reads the price cache) and with FRED reachable (T-bills).

Rules (the first seven written down with their settings before testing; the two listed after them were added once
the first results were known; the rebuilt TQQQ's financing spread is calibrated to the real fund):
  hold        Hold TQQQ.
  d200        TQQQ while QQQ's daily close is above its 200-day average, else T-bills; switch at the next close
              (Gayed & Bilello 2016).
  m10         TQQQ while QQQ's month-end close is above its 10-month average, else T-bills (Faber 2007).
  ninesig     9Sig (Jason Kelly, The 3% Signal, 2015; 9% version for TQQQ): start 60% TQQQ / 40% safe; each quarter the
              TQQQ side's target is last quarter's TQQQ balance + 9%; sell any excess into the safe side, buy any shortfall
              from it (as far as it lasts). "30 down, stick around": after a quarter that ends with the S&P 500 30%+ below
              its high, the next four sell signals are skipped. When the safe side passes 60% of the account at a quarter
              end, the account is reset to 60/40. Safe side = T-bills here (Kelly uses a bond fund).
  fixed50     Half TQQQ, half T-bills, rebalanced back to 50/50 at each quarter end (buying after falls, selling after rises).
  volman      Volatility-managed (Moreira & Muir 2017): each month TQQQ weight = QQQ's long-run average monthly variance /
              last month's variance, capped at 100%, the rest T-bills.
  laoer       Laoer's infinite buying, V4.0, 40 parts (as in the strategy lab).
  Benchmarks: hold QQQ, hold SPY.
Added after the first results, at the reader's request (rebalance to buy low and sell high, but step aside in big bear
markets); treat them with more suspicion, since the first results were already known:
  ninesig_trend  9Sig while QQQ closes above its 200-day average; below it, everything to T-bills (switch at the next
              close); on the way back in, restart at 60/40 with a fresh target.
  fixed50_trend  50/50 TQQQ and T-bills rebalanced quarterly while QQQ is above its 200-day average; below it, all T-bills.
Windows: the real fund's life (from 2010-02-11, real TQQQ prices) and a rebuilt record from 1999 (TQQQ rebuilt from QQQ
day by day before 2010: 3x the daily return minus financing and fees, checked against the real fund), which adds the
2000-2002 bust and 2008. Costs 0.10% of value traded; idle cash earns 3-month T-bills.
Which is best was decided by a rule fixed in advance: the highest yearly growth over the rebuilt record since 1999 (two
busts and a long boom), among rules that also beat holding QQQ in both halves of it. Past results do not guarantee
future ones; not investment advice.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_strategies as bs  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "tqqq_lab.json"
LAUNCH = dt.date(2010, 2, 11)
COST = bs.COST
NAMES = {"hold": "Hold TQQQ", "d200": "200-day trend (daily)", "m10": "10-month trend (monthly)", "ninesig": "9Sig quarterly rebalancing",
         "fixed50": "50/50 TQQQ and T-bills, rebalanced quarterly", "volman": "Volatility-managed TQQQ", "laoer": "Laoer's infinite buying",
         "ninesig_trend": "9Sig with the 200-day exit", "fixed50_trend": "50/50 rebalanced, with the 200-day exit",
         "qqq": "Hold QQQ (benchmark)", "spy": "Hold SPY (benchmark)"}
HOW = {"hold": "Buy TQQQ and never sell.",
       "d200": "Own TQQQ while QQQ closes above its 200-day average; otherwise T-bills. Checked daily, switching at the next close.",
       "m10": "Own TQQQ while QQQ's month-end close is above its 10-month average; otherwise T-bills. Checked once a month.",
       "ninesig": "Start 60% TQQQ / 40% T-bills. Each quarter the TQQQ side should be 9% bigger than last quarter: sell the excess after rises, buy the shortfall after falls. After a quarter with the S&P 30%+ off its high, skip the next four sells.",
       "fixed50": "Keep half in TQQQ and half in T-bills; at each quarter end, sell some TQQQ after it rose or buy more after it fell, back to 50/50.",
       "volman": "Each month, own less TQQQ after a volatile month and more after a calm one (up to 100%); the rest in T-bills.",
       "laoer": "Buy TQQQ in 40 small slices as it falls below your average cost, sell a quarter above a target line and everything 15% above cost; repeat.",
       "ninesig_trend": "9Sig's quarterly buy-low / sell-high while QQQ is above its 200-day average; all to T-bills below it, restarting at 60/40 when it comes back above.",
       "fixed50_trend": "Half TQQQ, half T-bills, rebalanced each quarter while QQQ is above its 200-day average; all T-bills below it.",
       "qqq": "Buy QQQ (the unleveraged Nasdaq 100) and never sell.", "spy": "Buy SPY and never sell."}


def qends(ds: list[dt.date]) -> set[dt.date]:
    return {d for i, d in enumerate(ds) if d.month in (3, 6, 9, 12) and (i + 1 == len(ds) or ds[i + 1].month != d.month)}


def mends(ds: list[dt.date]) -> set[dt.date]:
    return {d for i, d in enumerate(ds) if i + 1 == len(ds) or ds[i + 1].month != d.month}


STATE: dict[str, dict] = {}


def run(rule: str, ds: list[dt.date], tq: dict, qqq: dict, spy: dict, tb: dict) -> dict[dt.date, float]:
    """Daily account value (starts at 1) for one rule on dates ds."""
    last_bill = tb[max(tb)]
    bill = lambda d: tb.get(bs._ym(d), last_bill) / 100 / 252  # noqa: E731
    qe, me = qends(ds), mends(ds)
    base = rule.replace("_trend", "")
    trend = rule.endswith("_trend")
    out_mkt = trend  # trend overlays start in T-bills until the first 200-day reading
    a_tq, a_cash = (0.6, 0.4) if base == "ninesig" else (0.5, 0.5) if base == "fixed50" else (1.0, 0.0) if rule in ("hold", "d200", "m10") else (0.0, 1.0)
    if rule in ("d200", "m10"):
        a_tq, a_cash = 0.0, 1.0  # start in cash until the first signal
    eq: dict[dt.date, float] = {}
    qh = [qqq[d] for d in ds]
    want = None  # d200: signal from yesterday's close
    spy_hi, skip_sells, target = 0.0, 0, None
    # volatility-managed: monthly variance of QQQ daily returns
    mv: dict[str, float] = {}
    for a, b in zip(ds, ds[1:]):
        mv[bs._ym(b)] = mv.get(bs._ym(b), 0.0) + (qqq[b] / qqq[a] - 1) ** 2
    seen_var: list[float] = []

    def set_w(w: float):
        nonlocal a_tq, a_cash
        tot = a_tq + a_cash
        new_tq = tot * w
        traded = abs(new_tq - a_tq)
        tot -= traded * COST
        a_tq, a_cash = tot * w, tot * (1 - w)

    month_closes: list[float] = []
    for i, d in enumerate(ds):
        if i:
            p = ds[i - 1]
            a_tq *= tq[d] / tq[p]
            a_cash *= 1 + bill(d)
        spy_hi = max(spy_hi, spy[d])
        if trend:
            if want is not None:
                if not want and not out_mkt:
                    set_w(0.0); out_mkt = True
                elif want and out_mkt:
                    set_w(0.6 if base == "ninesig" else 0.5); out_mkt = False; target = None; skip_sells = 0
            want = i >= 199 and qqq[d] > statistics.fmean(qh[i - 199:i + 1])
            if out_mkt:
                eq[d] = a_tq + a_cash
                continue
        if rule == "d200":
            if want is not None and (want and a_cash > 1e-12 or not want and a_tq > 1e-12):
                set_w(1.0 if want else 0.0)
            want = i >= 199 and qqq[d] > statistics.fmean(qh[i - 199:i + 1])
        elif rule == "m10" and d in me:
            month_closes.append(qqq[d])
            if len(month_closes) >= 10:
                set_w(1.0 if qqq[d] > statistics.fmean(month_closes[-10:]) else 0.0)
        elif rule == "volman" and d in me:
            v = mv.get(bs._ym(d))
            if v:
                seen_var.append(v)
            if len(seen_var) >= 24:
                set_w(min(1.0, statistics.fmean(seen_var) / seen_var[-1]))
        elif base == "fixed50" and d in qe:
            set_w(0.5)
        elif base == "ninesig" and d in qe:
            if target is None:
                target = a_tq * 1.09
            else:
                if a_tq > target:
                    if skip_sells > 0:
                        skip_sells -= 1
                    else:
                        x = a_tq - target
                        a_tq -= x; a_cash += x * (1 - COST)
                elif a_tq < target:
                    x = min(target - a_tq, a_cash)
                    a_cash -= x; a_tq += x * (1 - COST)
                if spy[d] <= spy_hi * 0.7:
                    skip_sells = 4
                if a_cash > 0.6 * (a_tq + a_cash):
                    set_w(0.6)
                target = a_tq * 1.09
        eq[d] = a_tq + a_cash
    STATE[rule] = {"tqqq_pct": round(a_tq / (a_tq + a_cash) * 100, 1), "in_market": not out_mkt if trend else a_tq > 1e-9,
                   "next_target_tqqq_pct": round(target / (a_tq + a_cash) * 100, 1) if base == "ninesig" and target else None,
                   "skip_sells_left": skip_sells if base == "ninesig" else None}
    return eq


def stats(eq: dict[dt.date, float], d0: dt.date, d1: dt.date | None = None) -> dict | None:
    ds = [d for d in sorted(eq) if d >= d0 and (d1 is None or d <= d1)]
    if len(ds) < 250:
        return None
    yrs = (ds[-1] - ds[0]).days / 365.25
    g = eq[ds[-1]] / eq[ds[0]]
    pk, dd, ddp, ddt = 0.0, 0.0, None, None
    for d in ds:
        if eq[d] > pk:
            pk, cur_pk = eq[d], d
        x = eq[d] / pk - 1
        if x < dd:
            dd, ddp, ddt = x, cur_pk, d
    rets = [eq[b] / eq[a] - 1 for a, b in zip(ds, ds[1:])]
    sd = statistics.pstdev(rets) * math.sqrt(252)
    yearly: dict[int, float] = {}
    prev = eq[ds[0]]
    for i, d in enumerate(ds):
        if i + 1 == len(ds) or ds[i + 1].year != d.year:
            yearly[d.year] = eq[d] / prev - 1
            prev = eq[d]
    cagr = g ** (1 / yrs) - 1
    worst = min(yearly.items(), key=lambda kv: kv[1])
    return {"from": ds[0].isoformat(), "to": ds[-1].isoformat(), "years": round(yrs, 1), "cagr_pct": round(cagr * 100, 1), "growth_of_1": round(g, 2),
            "max_dd_pct": pct1(dd), "dd_from": ddp.isoformat() if ddp else None, "dd_to": ddt.isoformat() if ddt else None,
            "vol_pct": round(sd * 100), "return_per_risk": round(cagr / sd, 2) if sd else None,
            "worst_year": worst[0], "worst_year_pct": round(worst[1] * 100, 1)}


def pct1(x: float) -> float:
    """Percent to one decimal, never rounding a partial loss to a total one (-99.97% shows as -99.9, not -100)."""
    v = round(x * 100, 1)
    return -99.9 if v <= -100 and x > -1 else v


def drop(eq: dict, a: dt.date, b: dt.date) -> float | None:
    """Change from a to b (nearest earlier trading days)."""
    def at(d):
        ks = [k for k in eq if k <= d]
        return eq[max(ks)] if ks else None
    x, y = at(a), at(b)
    return pct1(y / x - 1) if x and y else None


BEARS = [("Dot-com bust", dt.date(2000, 3, 24), dt.date(2002, 10, 9)), ("2008 crisis", dt.date(2007, 10, 31), dt.date(2009, 3, 9)),
         ("2020 crash", dt.date(2020, 2, 19), dt.date(2020, 3, 23)), ("2022 bear market", dt.date(2021, 11, 19), dt.date(2022, 12, 28))]


def main() -> int:
    tb = bs.fred("TB3MS")
    qqq, spy, real = bs.daily("QQQ"), bs.daily("SPY"), bs.daily("TQQQ")
    if not tb or len(qqq) < 5000 or not real:
        print("tqqq lab: price or T-bill history missing; skipping")
        return 0
    syn = bs.leveraged(qqq, 3, 0.0084, tb)
    first = min(d for d in real if d in syn)
    k = syn[first] / real[first]
    tq = {d: (v if d < first else real[d] * k) for d, v in syn.items() if d < first or d in real}
    ds = sorted(d for d in tq if d in qqq and d in spy)
    curves, out = {}, {}
    for r in ["hold", "d200", "m10", "ninesig", "fixed50", "volman", "laoer", "ninesig_trend", "fixed50_trend", "qqq", "spy"]:
        if r == "qqq":
            eq = {d: qqq[d] for d in ds}
        elif r == "spy":
            eq = {d: spy[d] for d in ds}
        elif r == "laoer":
            eq = bs.laoer({d: tq[d] for d in ds}, tb)[0]
        else:
            eq = run(r, ds, tq, qqq, spy, tb)
        # the real-fund window starts fresh on launch day (each rule's own start-up, e.g. 9Sig's 60/40, from there)
        dr = [d for d in ds if d >= first]
        if r in ("qqq", "spy", "hold"):
            eq_r = {d: eq[d] for d in dr}
        elif r == "laoer":
            eq_r = bs.laoer({d: tq[d] for d in dr}, tb)[0]
        else:
            eq_r = run(r, dr, tq, qqq, spy, tb)
        mid = ds[len(ds) // 2]
        out[r] = {"name": NAMES[r], "how": HOW[r], "real": stats(eq_r, first), "rebuilt": stats(eq, ds[0]),
                  "rebuilt_halves": [stats(eq, ds[0], mid), stats(eq, mid)],
                  "bears": [{"name": n, "from": a.isoformat(), "to": b.isoformat(), "pct": drop(eq, a, b)} for n, a, b in BEARS]}
        # weekly curves for the chart, both windows, normalised to 1
        def weekly(e, d0):
            ks = [d for d in sorted(e) if d >= d0]
            pts, last_w = [], None
            for i, d in enumerate(ks):
                w = d.isocalendar()[:2]
                if i + 1 == len(ks) or ks[i + 1].isocalendar()[:2] != w:
                    pts.append([d.isoformat(), round(e[d] / e[ks[0]], 4)])
            return pts
        curves[r] = {"real": weekly(eq_r, first), "rebuilt": weekly(eq, ds[0])}
    q = out["qqq"]["rebuilt_halves"]
    POST_HOC = {"ninesig_trend", "fixed50_trend"}
    eligible = [r for r in out if r not in ("qqq", "spy") and all(h and qh and h["cagr_pct"] > qh["cagr_pct"] for h, qh in zip(out[r]["rebuilt_halves"], q))]
    best = max(eligible, key=lambda r: out[r]["rebuilt"]["cagr_pct"]) if eligible else None
    pre = [r for r in eligible if r not in POST_HOC]
    best_preset = max(pre, key=lambda r: out[r]["rebuilt"]["cagr_pct"]) if pre else None
    best_real = max((r for r in out if r not in ("qqq", "spy")), key=lambda r: out[r]["real"]["cagr_pct"])
    # where the daily 200-day rule stands today
    i = len(ds) - 1
    line = statistics.fmean([qqq[d] for d in ds[i - 199:i + 1]])
    now = {"asof": ds[-1].isoformat(), "qqq": round(qqq[ds[-1]], 2), "qqq_200d": round(line, 2), "gap_pct": round((qqq[ds[-1]] / line - 1) * 100, 1),
           "qqq_off_high_pct": round((qqq[ds[-1]] / max(qqq[d] for d in ds) - 1) * 100, 1)}
    # how often the 200-day signal flips (each flip is a trade for the trend rules), and its latest flips
    flips, prev = [], None
    for j in range(199, len(ds)):
        above = qqq[ds[j]] > statistics.fmean([qqq[d] for d in ds[j - 199:j + 1]])
        if prev is not None and above != prev:
            flips.append((ds[j], "in" if above else "out"))
        prev = above
    since = [f for f in flips if f[0] >= first]
    yrs = (ds[-1] - first).days / 365.25
    now["signal"] = {"above": bool(prev), "switches_per_year": round(len(since) / yrs, 1), "exits_since_launch": sum(1 for f in since if f[1] == "out"),
                     "recent": [{"date": d.isoformat(), "to": t} for d, t in flips[-6:]]}
    # today's position for each rule, from the real-fund run (the last run of each rule was on the real-fund window)
    for r in out:
        out[r]["post_hoc"] = r in POST_HOC
        if r in STATE:
            out[r]["now"] = STATE[r]
    payload = {"rows": [{"rules": out, "best": best, "best_preset": best_preset, "best_eligible": eligible, "best_real": best_real, "now": now, "curves": curves,
                         "launch": first.isoformat(), "start": ds[0].isoformat(), "model_check": {"real_cagr_pct": stats({d: real[d] for d in ds if d >= first}, first)["cagr_pct"],
                                                                                              "model_cagr_pct": stats({d: syn[d] for d in ds if d >= first}, first)["cagr_pct"]}}],
               "meta": {"generated_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"), "generator": "scripts/build_tqqq_lab.py",
                        "pick_rule": "highest yearly growth over the rebuilt record since 1999, among rules that beat holding QQQ in both halves of it",
                        "method": __doc__.split("\n", 2)[2].strip()}}
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, separators=(",", ":"), allow_nan=False))
    tmp.replace(OUT)
    for r, v in out.items():
        print(f"{r:8s} real {v['real']['cagr_pct']:6.1f}%/yr dd {v['real']['max_dd_pct']:6.1f} | rebuilt {v['rebuilt']['cagr_pct']:6.1f}%/yr dd {v['rebuilt']['max_dd_pct']:6.1f} "
              f"halves {v['rebuilt_halves'][0]['cagr_pct']:6.1f}/{v['rebuilt_halves'][1]['cagr_pct']:6.1f} bears {[b['pct'] for b in v['bears']]}")
    print("best (pre-set rule):", best, "eligible:", eligible, "| best since launch:", best_real)
    return 0


if __name__ == "__main__":
    sys.exit(main())
