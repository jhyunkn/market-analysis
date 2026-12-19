#!/usr/bin/env python3
"""TQQQ entry check: is today's TQQQ price a low one, and does waiting for a dip buy cheaper? Writes data/tqqq_entry.json.
Run after build_data.py (price cache) with FRED reachable (T-bills). Same TQQQ record as the TQQQ lab: the real fund from
its 2010 launch, rebuilt from QQQ day by day before that (3x the daily return minus financing and fees).

1) Where today sits. TQQQ's fall from its high since launch and from its 1-year high, QQQ's fall from its 1-year high,
   QQQ against its 200-day average, TQQQ's 14-day RSI, and how often TQQQ (since 2010) or QQQ (since 1999) was lower.
2) What happened next from similar spots. Every trading day is put in a bucket by how far QQQ was below its highest close
   of the past year (under 5%, 5-10%, 10-20%, 20-30%, 30% or more), over the rebuilt record and over the real fund's life.
   (The first run measured falls from the all-time high; the 2000 bubble peak then made 2002-2015 count as one long 30%
   fall, so the 1-year high is used instead, for the buckets and the dip rules alike. Changed after seeing that run.) For each bucket: TQQQ's return over the next year and next three
   years (median, share that gained, worst) and how much lower TQQQ went within the next year before any recovery.
   Days overlap heavily, so the honest sample size is the number of separate falls (high to new high) behind each bucket.
   "episodes" also counts each fall once (its first day in the band), with the worst from any day kept beside it.
3) Saving up for a dip vs buying every month (written down before running). $1 arrives on the first trading day of each
   month; cash waits in T-bills. Rules:
     monthly   buy with each $1 the day it arrives.
     dip10 / dip20 / dip30   keep the cash until QQQ closes 10% / 20% / 30% below its 1-year high, then buy with all of it.
     rsi30     keep the cash until TQQQ's 14-day RSI is under 30, then buy with all of it.
     trend     buy only while QQQ is above its 200-day average; otherwise wait.
     hindsight the ceiling nobody can reach: each dollar is spent on the cheapest day from its arrival to the end of the
               period (counting T-bill interest earned while waiting), so no buy-and-hold timing can end with more.
               (Maggiulli 2019 used the lowest close before each new high; that version can be beaten, so it is not used.)
   Costs 0.10% of each purchase. Measured as the final value (shares plus unspent cash) compared with monthly buying.
   A rule "beats monthly buying" only if it ends ahead in the real fund's life (2010 on), in both halves of the rebuilt
   record, and in at least 60% of rolling 5-year windows. Past results do not guarantee future ones; not investment advice.
"""
from __future__ import annotations

import datetime as dt
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_strategies as bs  # noqa: E402
from backtest_rsi import rsi  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "tqqq_entry.json"
COST = bs.COST
LIVE_SINCE = "2026-11-29"  # the dip rules were written and first published on this date; the live record starts here
BUCKETS = [("Under 5% off its high", 0.0, 0.05), ("5–10% off", 0.05, 0.10), ("10–20% off", 0.10, 0.20), ("20–30% off", 0.20, 0.30), ("30% or more off", 0.30, 9.0)]
RULES = {"monthly": "Buy every month", "dip10": "Wait for QQQ 10% off its high", "dip20": "Wait for QQQ 20% off its high",
         "dip30": "Wait for QQQ 30% off its high", "rsi30": "Wait for TQQQ's RSI under 30", "trend": "Buy only above the 200-day average",
         "hindsight": "Perfect hindsight (impossible)"}


def build_series() -> tuple[list[dt.date], dict, dict, dict] | None:
    tb = bs.fred("TB3MS")
    qqq, real = bs.daily("QQQ"), bs.daily("TQQQ")
    if not tb or len(qqq) < 5000 or not real:
        return None
    syn = bs.leveraged(qqq, 3, 0.0084, tb)
    first = min(d for d in real if d in syn)
    k = syn[first] / real[first]
    tq = {d: (v if d < first else real[d] * k) for d, v in syn.items() if d < first or d in real}
    ds = sorted(d for d in tq if d in qqq)
    return ds, {d: tq[d] for d in ds}, {d: qqq[d] for d in ds}, tb, k


def sim(rule: str, ds: list[dt.date], tq: dict, sig: dict, tb: dict) -> dict:
    last_bill = tb[max(tb)]
    starts = {d for i, d in enumerate(ds) if i == 0 or ds[i - 1].month != d.month}
    cash = sh = put = spent = 0.0
    god_days: set[dt.date] = set()
    if rule == "hindsight":
        # a dollar waiting from day a to day d grows by B(d)/B(a) in T-bills and buys B(d)/B(a)/tq[d] shares, so the best day
        # is the one with the lowest tq/B from a onward. Spending all cash on each day whose tq/B is below every later day's
        # gives every dollar exactly that day.
        b, grow = 1.0, {}
        for i, d in enumerate(ds):
            if i:
                b *= 1 + tb.get(bs._ym(d), last_bill) / 100 / 252
            grow[d] = b
        low = float("inf")
        for d in reversed(ds):
            v = tq[d] / grow[d]
            if v <= low:
                god_days.add(d); low = v
    for i, d in enumerate(ds):
        if i:
            cash *= 1 + tb.get(bs._ym(d), last_bill) / 100 / 252
        if d in starts:
            cash += 1; put += 1
        if rule == "monthly":
            go = True
        elif rule.startswith("dip"):
            go = sig["qdd"][d] <= -int(rule[3:]) / 100
        elif rule == "rsi30":
            go = sig["rsi"].get(d) is not None and sig["rsi"][d] < 30
        elif rule == "trend":
            go = sig["above"].get(d) is True
        else:
            go = d in god_days
        if go and cash > 1e-12:
            sh += cash * (1 - COST) / tq[d]; spent += cash; cash = 0.0
    val = sh * tq[ds[-1]] + cash
    return {"final": val, "put": put, "avg_cost": spent / sh if sh else None, "left_cash": cash}


def main() -> int:
    got = build_series()
    if not got:
        print("tqqq entry: price or T-bill history missing; skipping")
        return 0
    ds, tq, qqq, tb, k = got
    # signals known at each close; "off its high" = below the highest close of the past year (252 trading days), so the
    # 2000 bubble peak does not make 2002-2015 all count as one long fall
    launch = min(d for d in ds if d >= dt.date(2010, 2, 11))
    qdd, tdd, above, seg_id = {}, {}, {}, {}
    sid, prev_new_high = 0, True
    ql = [qqq[d] for d in ds]
    tl = [tq[d] for d in ds]
    real_hi = 0.0
    for i, d in enumerate(ds):
        qh = max(ql[max(0, i - 251):i + 1])
        new_high = ql[i] >= qh
        if new_high and not prev_new_high:
            sid += 1
        prev_new_high = new_high
        qdd[d], seg_id[d] = ql[i] / qh - 1, sid
        if d >= launch:
            real_hi = max(real_hi, tl[i])
            tdd[d] = tl[i] / real_hi - 1
        if i >= 199:
            above[d] = ql[i] > statistics.fmean(ql[i - 199:i + 1])
    r = rsi(tl)
    rs = {d: r[i] for i, d in enumerate(ds)}
    sig = {"qdd": qdd, "above": above, "rsi": rs}

    # 1) today
    t = ds[-1]
    i = len(ds) - 1
    t52 = tl[i] / max(tl[i - 251:]) - 1
    now = {"asof": t.isoformat(), "tqqq_off_high_pct": round(tdd[t] * 100, 1), "tqqq_off_52w_pct": round(t52 * 100, 1),
           "qqq_off_52w_pct": round(qdd[t] * 100, 1),
           "qqq_vs_200d_pct": round((qqq[t] / statistics.fmean(ql[i - 199:]) - 1) * 100, 1), "tqqq_rsi": round(rs[t], 1) if rs[t] is not None else None,
           "real_days_deeper_pct": round(sum(tdd[d] < tdd[t] for d in tdd) / len(tdd) * 100),
           "qqq_days_deeper_pct": round(sum(qdd[d] < qdd[t] for d in ds) / len(ds) * 100),
           "bucket": next(n for n, a, b in BUCKETS if a <= -qdd[t] < b),
           "would_buy_today": [k for k in ("dip10", "dip20", "dip30", "rsi30", "trend")
                               if (qdd[t] <= -int(k[3:]) / 100 if k.startswith("dip") else (rs[t] or 99) < 30 if k == "rsi30" else above.get(t))]}

    # 2) forward returns by bucket, over the rebuilt record and over the real fund's life
    idx = {d: i for i, d in enumerate(ds)}
    buckets: dict[str, list] = {}
    for win, d0 in (("rebuilt", ds[0]), ("real", launch)):
        rows = []
        for name, a, b in BUCKETS:
            days = [d for d in ds if d >= d0 and a <= -qdd[d] < b]
            row = {"name": name, "days": len(days), "falls": len({seg_id[d] for d in days if qdd[d] < 0}), "is_now": name == now["bucket"]}
            for h, key in ((252, "y1"), (756, "y3")):
                f = [tq[ds[idx[d] + h]] / tq[d] - 1 for d in days if idx[d] + h < len(ds)]
                if len(f) >= 50:
                    fs = sorted(f)
                    row[key] = {"median_pct": round(statistics.median(f) * 100, 1), "gained_pct": round(sum(x > 0 for x in f) / len(f) * 100),
                                "worst_pct": bs_pct(fs[0]), "best_pct": round(fs[-1] * 100), "n": len(f)}
            lows = [min(tl[idx[d]:idx[d] + 253]) / tq[d] - 1 for d in days if idx[d] + 252 < len(ds)]
            if len(lows) >= 50:
                row["further_drop_median_pct"] = round(statistics.median(lows) * 100, 1)
                row["further_drop_worst_pct"] = bs_pct(min(lows))
            row["episodes"] = episode_stats(days, ds, idx, tq, tl, qdd, seg_id)
            rows.append(row)
        buckets[win] = rows

    # 4) the same in dollars: today's real TQQQ price, its high, and price levels to watch
    px = tq[t] / k
    hi_d = max(tdd, key=lambda d: tq[d])
    q52 = max(ql[i - 251:])
    rb = next(b for b in buckets["real"] if b["is_now"])
    levels = []
    for f in (0.20, 0.30):
        qt = q52 * (1 - f)
        if qt < qqq[t]:
            # rough: 3x QQQ's remaining fall (daily resetting makes real falls somewhat deeper)
            levels.append({"label": f"QQQ {int(f * 100)}% below its 1-year high", "qqq": round(qt, 2), "tqqq": round(px * max(0.01, 1 + 3 * (qt / qqq[t] - 1)), 2), "rough": True})
    if rb.get("further_drop_median_pct") is not None:
        levels.append({"label": "Typical further dip after days like today (since 2010)", "tqqq": round(px * (1 + rb["further_drop_median_pct"] / 100), 2)})
        levels.append({"label": "Worst further dip after days like today (since 2010)", "tqqq": round(px * (1 + rb["further_drop_worst_pct"] / 100), 2)})
    # price zones: how far below its running high TQQQ was on a given share of days since 2010, turned into today's dollars
    dds = sorted(tdd.values())
    qv = lambda f: dds[int(f * (len(dds) - 1))]  # noqa: E731
    hp = tq[hi_d] / k
    zones = [{"name": "Very low", "share": 10, "below": round(hp * (1 + qv(0.10)), 2)},
             {"name": "Low", "share": 25, "below": round(hp * (1 + qv(0.25)), 2)},
             {"name": "Middle", "share": 50, "below": round(hp * (1 + qv(0.50)), 2)},
             {"name": "High", "share": 100, "below": round(hp, 2)}]
    zone = next((z["name"] for z in zones if px <= z["below"]), "New high")
    now.update({"zones": zones, "zone": zone})
    now.update({"tqqq_price": round(px, 2), "tqqq_high_price": round(tq[hi_d] / k, 2), "tqqq_high_date": hi_d.isoformat(),
                "tqqq_52w_low_price": round(min(tl[i - 251:]) / k, 2), "qqq_price": round(qqq[t], 2), "qqq_52w_high": round(q52, 2), "levels": levels})
    # the T-bill rate that waiting cash earns, frozen into each logged decision on the page (FRED TB3MS or Treasury's own rate)
    tb_month = max(tb)
    now.update({"tbill_pct": tb[tb_month], "tbill_month": tb_month})

    # 3) saving for a dip vs monthly buying
    mid = ds[len(ds) // 2]
    windows = {"real": [d for d in ds if d >= launch], "rebuilt": ds, "half1": [d for d in ds if d < mid], "half2": [d for d in ds if d >= mid]}
    res: dict[str, dict] = {k: {} for k in RULES}
    for w, wd in windows.items():
        base = sim("monthly", wd, tq, sig, tb)
        for k in RULES:
            s = base if k == "monthly" else sim(k, wd, tq, sig, tb)
            res[k][w] = {"from": wd[0].isoformat(), "to": wd[-1].isoformat(), "per_dollar": round(s["final"] / s["put"], 2),
                         "vs_monthly_pct": round((s["final"] / base["final"] - 1) * 100, 1),
                         "avg_cost_vs_monthly_pct": round((s["avg_cost"] / base["avg_cost"] - 1) * 100, 1) if s["avg_cost"] else None,
                         "cash_left_pct": round(s["left_cash"] / s["final"] * 100) if s["final"] else None}
    # rolling 5-year windows, a new one every quarter
    starts = [d for j, d in enumerate(ds) if (j == 0 or ds[j - 1].month != d.month) and d.month in (1, 4, 7, 10)]
    roll: dict[str, list[float]] = {k: [] for k in RULES}
    for s0 in starts:
        e0 = s0.replace(year=s0.year + 5)
        wd = [d for d in ds if s0 <= d < e0]
        if not wd or wd[-1] < e0 - dt.timedelta(days=10):
            break
        base = sim("monthly", wd, tq, sig, tb)["final"]
        for k in RULES:
            if k != "monthly":
                roll[k].append(sim(k, wd, tq, sig, tb)["final"] / base - 1)
    for k in RULES:
        if k == "monthly":
            continue
        x = roll[k]
        res[k]["rolling5"] = {"windows": len(x), "ahead_pct": round(sum(v > 0 for v in x) / len(x) * 100) if x else None,
                              "median_vs_monthly_pct": round(statistics.median(x) * 100, 1) if x else None}
        res[k]["beats_monthly"] = bool(k != "hindsight" and x and all(res[k][w]["vs_monthly_pct"] > 0 for w in ("real", "half1", "half2"))
                                       and res[k]["rolling5"]["ahead_pct"] >= 60)
    rules = {k: {"name": RULES[k], **res[k]} for k in RULES}
    payload = {"rows": [{"now": now, "buckets": buckets, "rules": rules, "launch": launch.isoformat(), "start": ds[0].isoformat(), "mid": mid.isoformat(),
                         "live_since": LIVE_SINCE}],
               "meta": {"generated_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
                        "generator": "scripts/build_tqqq_entry.py",
                        "rule": "ahead of monthly buying in the real fund's life, in both halves of the rebuilt record and in at least 60% of rolling 5-year windows",
                        "method": __doc__.split("\n", 2)[2].strip()}}
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, separators=(",", ":"), allow_nan=False))
    tmp.replace(OUT)
    print("now:", now)
    for b in buckets["rebuilt"] + buckets["real"]:
        print(f"{b['name']:24s} days {b['days']:5d} falls {b['falls']:3d} 1y {b.get('y1')} 3y {b.get('y3')} drop {b.get('further_drop_median_pct')}/{b.get('further_drop_worst_pct')}")
    for k, v in rules.items():
        print(f"{k:9s} real {v['real']['vs_monthly_pct']:+6.1f}% h1 {v['half1']['vs_monthly_pct']:+6.1f}% h2 {v['half2']['vs_monthly_pct']:+6.1f}% "
              f"rebuilt {v['rebuilt']['vs_monthly_pct']:+6.1f}% cost {v['real']['avg_cost_vs_monthly_pct']} roll {v.get('rolling5')} {'BEATS' if v.get('beats_monthly') else ''}")
    return 0


def episode_stats(days: list[dt.date], ds: list[dt.date], idx: dict, tq: dict, tl: list[float], qdd: dict, seg_id: dict) -> dict:
    """Each separate fall counted once: the first day of each fall on which QQQ was in this band."""
    first: dict[int, dt.date] = {}
    for d in days:
        if qdd[d] < 0 and seg_id[d] not in first:
            first[seg_id[d]] = d
    out: dict = {"falls": len(first)}
    for h, key in ((252, "y1"), (756, "y3")):
        f = [tq[ds[idx[d] + h]] / tq[d] - 1 for d in first.values() if idx[d] + h < len(ds)]
        if f:
            out[key] = {"median_pct": round(statistics.median(f) * 100, 1), "gained": sum(x > 0 for x in f), "of": len(f), "worst_pct": bs_pct(min(f))}
    lows = [min(tl[idx[d]:idx[d] + 253]) / tq[d] - 1 for d in first.values() if idx[d] + 252 < len(ds)]
    if lows:
        out["further_drop_median_pct"] = round(statistics.median(lows) * 100, 1)
        out["further_drop_of"] = len(lows)
    return out


def bs_pct(x: float) -> float:
    v = round(x * 100, 1)
    return -99.9 if v <= -100 and x > -1 else v


if __name__ == "__main__":
    sys.exit(main())
