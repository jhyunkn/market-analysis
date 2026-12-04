#!/usr/bin/env python3
"""Strategy lab: published, rules-only ways to decide WHEN to be invested and WHAT to hold, tested month by month.

Writes data/strategies.json. Standard library only. Run after scripts/build_data.py (it reads the price cache).

Method
- Every rule's settings come from published research and were fixed before testing, and every candidate is shown,
  including the ones that lost. One model input is calibrated, not fixed in advance: the financing spread inside the
  rebuilt leveraged funds (T-bills + 0.6%) was chosen so the model matches real UPRO and TQQQ over their lives (the
  calibration window, targets and tracking error are published with the results). The settings were also chosen with
  this history visible, so none of these results is fully out of sample except the record after each publication date. Decisions use month-end closes only (adjusted for
  dividends and splits) and take effect for the next month. Out of the market means 3-month T-bills (FRED TB3MS).
  Costs: 0.10% of the value traded at each rebalance.
- Candidates
  1. Hold SPY: the benchmark.
  2. 60/40: 60% SPY, 40% TLT (20-year Treasuries), rebalanced monthly.
  3. Trend SPY (Faber 2007): SPY while its month-end close is above its 10-month average, else T-bills.
  4. Dual momentum (Antonacci 2014): if SPY's 12-month return beats T-bills, hold whichever of SPY or EFA (developed
     markets outside the US) did better over 12 months; otherwise TLT. (Antonacci uses aggregate bonds; TLT is the
     closest long-history bond fund here and is more rate-sensitive.)
  5. Sector momentum (Moskowitz and Grinblatt 1999): the 3 of the 9 original S&P sector funds with the best 12-month
     return excluding the latest month, equal weight.
  6. Sector momentum with trend: the same, but only while SPY is above its 10-month average; otherwise T-bills.
  7. Five-asset trend (Faber 2007, five asset classes): 20% each in SPY, EFA, EEM, TLT, GLD, each held only while above
     its own 10-month average, otherwise that 20% sits in T-bills.
  8. Leveraged trend (Gayed and Bilello 2016): a 2x or 3x S&P fund, or a 2x Nasdaq 100 fund, on Faber's monthly
     10-month signal; and the rule as the paper published it, a 1x, 2x or 3x S&P fund or TQQQ while the index's DAILY
     close is above its 200-day average, switching at the next day's close. As published (the paper's footnote 15), the
     S&P line is drawn on the total-return series (dividend-adjusted SPY; before 1993 the index with dividends added
     back). The price-index line is shown as a labelled variant: in October 1987 the two exit on different days, which
     changes the 1951-1992 result a lot. 2x and 3x on one signal count as one finding, not two. A 2x S&P fund held
     with no timing (similar volatility to the 3x rule) shows what comes from borrowing rather than timing.
     Sensitivities: a 150- or 250-day line, acting one day later, and 0.30% per switch instead of 0.10%.
  9. Volatility-managed S&P (Moreira and Muir 2017): exposure = long-run average variance / last month's, capped at
     2x or 1.5x, the rest in T-bills.
  10. Hold QQQ, hold TQQQ, and Laoer's infinite buying method on TQQQ (V4.0, 40 parts, run on daily closes).
- Leveraged funds are rebuilt daily from their index (leverage x the daily return, minus financing at T-bills + 0.6%
  and the fund's fee) and checked against real UPRO and TQQQ. Before 1993 the S&P 500 index is used with a flat
  3.5% dividend yield added back.
- Each is scored over its whole history and separately over each half, so a rule that only worked in one era shows
  it. Worst drops are measured on daily closes (the month-end figure is kept beside it). Daily rules report exposure,
  turnover, switches and costs from their own trade ledger. Survivorship: the ETFs here all still exist; sector and index funds are little affected.
- Taxable-account view: the same rule with FIFO tax lots, gains taxed when realized (under 12 months short-term) at
  illustrative federal rates of 32% short-term and 15% long-term, losses offset and carried forward, tax paid from the
  account each year end. Dividends and interest are left out for every rule, so it isolates the tax caused by selling.
- New money: every month-end start since 1993, $1 into SPY all at once, spread over 6 or 12 months, held until the
  trend rule is in, or held until a 10% drop from the highest month-end close (12-month limit); value 24 months later,
  with cash waiting in T-bills. Also shown for starts that came after a 5%+ pullback.
- Plan checks: for each rule, how far the latest close is from changing it at the coming month-end. A subscribable
  calendar (data/decisions.ics) lists the decision dates (last NYSE trading day of each month) with a heads-up.
- Live record: each month-end, every rule's holdings are logged and graded the following month, so the record keeps
  growing out of sample from 2026-11 on.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import statistics
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
CACHE = ROOT / ".cache" / "market-data"
NOW = dt.datetime.now(dt.timezone.utc)
COST = 0.001
SECTORS = ["XLB", "XLE", "XLF", "XLI", "XLK", "XLP", "XLU", "XLV", "XLY"]
ASSETS = sorted(set(SECTORS + ["SPY", "TLT", "EFA", "EEM", "GLD", "QQQ"]))
CASH = "T-bills"
FIN_SPREAD = 0.006  # borrowing cost above T-bills inside leveraged funds; makes the model match UPRO and TQQQ
# Leveraged funds rebuilt from their index: symbol -> (index, leverage, expense ratio of the real fund it stands for)
LEV = {"SPY2x": ("SPY", 2, 0.0089), "SPY3x": ("SPY", 3, 0.0091), "QQQ2x": ("QQQ", 2, 0.0095), "QQQ3x": ("QQQ", 3, 0.0084)}
LEV_CHECK = {"UPRO": ("SPY", 3, 0.0091), "TQQQ": ("QQQ", 3, 0.0084)}
VOL_MIN_MONTHS = 24
TQQQ_ERA = "2010-03"  # first full month of the real TQQQ (launched 2010-02-11)
OLD_DIV_YIELD = 0.035  # flat dividend yield added to the 1951-1992 index, a little under its actual average


def fred(series: str) -> dict[str, float]:
    req = urllib.request.Request(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}", headers={"User-Agent": "curl/8.7.1"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                rows = r.read().decode().splitlines()[1:]
            return {d[:7]: float(v) for d, _, v in (x.partition(",") for x in rows) if v not in (".", "")}
        except Exception:  # noqa: BLE001
            time.sleep(2 * (attempt + 1))
    return {}


def daily(sym: str) -> dict[dt.date, float]:
    for tag in ("_long", ""):
        p = CACHE / f"{sym}{tag}.json"
        if p.exists():
            return {dt.date.fromisoformat(k): v for k, v in json.loads(p.read_text()).items()}
    return {}


def _ym(d: dt.date) -> str:
    return f"{d.year}-{d.month:02d}"


def leveraged(raw: dict[dt.date, float], lev: float, fee: float, tb: dict) -> dict[dt.date, float]:
    """A daily-reset leveraged fund rebuilt from its index: each day lev x the index return, minus financing on the
    borrowed part (T-bills + FIN_SPREAD) and the fund's expense ratio. Checked against real UPRO and TQQQ (meta)."""
    ds = sorted(raw)
    out, v = {ds[0]: 1.0}, 1.0
    last_bill = tb[max(tb)]
    for a, b in zip(ds, ds[1:]):
        bill = tb.get(_ym(b), last_bill) / 100
        v *= 1 + lev * (raw[b] / raw[a] - 1) - (lev - 1) * (bill + FIN_SPREAD) / 252 - fee / 252
        out[b] = v
    return out


def laoer(raw: dict[dt.date, float], tb: dict, n: int = 40, star0: float = 15.0, sell_pct: float = 15.0) -> tuple[dict, dict]:
    """Laoer's infinite buying method, V4.0 normal mode with reverse mode (2026-03, as documented on quantstack.app), on
    daily closes. Cash is split into n parts; T counts parts used. Star line = average cost x (1 + (15 - 0.75T)%) for 40
    parts. Each day: if the close is at least 15% above average cost, sell everything (cycle ends, all cash restarts the
    next cycle, compounding); else if it is at or above the star line, sell a quarter (T x 0.75); else buy: in the first
    half (T < n/2) half a part if the close is below the star line and half a part if it is at or below average cost,
    in the second half a whole part; a part = cash / (n - T). When T passes n - 1 (cash used up), reverse mode: sell
    1/20 of shares at the close on day one, then 1/20 on closes above the 5-day average close or buy with a quarter of
    the cash on closes below it; back to normal once the close is within 15% of average cost. A new cycle's first buy
    fills unless the close is 12% above the day before. Simplifications: every order is judged on the daily close (no
    intraday limit fills), fractional shares, 0.10% per trade, idle cash earns T-bills."""
    ds = sorted(raw)
    cash, sh, avg, t, mode, rday = 1.0, 0.0, 0.0, 0.0, "normal", 0
    eq, hist, prev = {}, [], None
    info = {"cycles": 0, "reverse_spells": 0, "reverse_days": 0}
    pos, turn, traded = {}, {}, 0.0  # ledger: stock share of the account at each close, and turnover each day
    last_bill = tb[max(tb)]
    for d in ds:
        c = raw[d]
        if prev is not None:
            cash *= 1 + tb.get(_ym(d), last_bill) / 100 / 252

        traded = 0.0

        def buy(amt):
            nonlocal cash, sh, avg, traded
            amt = min(amt, cash)
            if amt <= 0:
                return
            q = amt * (1 - COST) / c
            avg = (avg * sh + amt * (1 - COST)) / (sh + q)
            sh += q; cash -= amt; traded += amt

        def sell(q):
            nonlocal cash, sh, traded
            q = min(q, sh); cash += q * c * (1 - COST); sh -= q; traded += q * c

        if mode == "normal":
            if sh <= 1e-12:
                if prev is None or c <= prev * 1.12:
                    info["cycles"] += 1; avg = 0.0
                    buy(cash / n); t = 1.0
            else:
                star = avg * (1 + (star0 - star0 / (n / 2) * t) / 100)
                if c >= avg * (1 + sell_pct / 100):
                    sell(sh); t = 0.0
                elif c >= star:
                    sell(sh / 4); t *= 0.75
                else:
                    unit = cash / max(n - t, 1)
                    if t < n / 2:
                        buy(unit / 2); t += 0.5  # star-line half: the close is below the star line here
                        if c <= avg:
                            buy(unit / 2); t += 0.5
                    else:
                        buy(unit); t += 1
                if t > n - 1 and sh > 0:
                    mode, rday = "reverse", 0; info["reverse_spells"] += 1
        else:
            info["reverse_days"] += 1
            star = statistics.mean(hist[-5:])
            if rday == 0:
                sell(sh / 20); t *= 0.95
            elif c > star:
                sell(sh / 20); t *= 0.95
            elif c < star and cash > 0:
                buy(cash / 4); t += (n - t) * 0.25
            rday += 1
            if sh > 0 and c > avg * (1 - sell_pct / 100):
                mode = "normal"
        hist.append(c); prev = c
        eq[d] = cash + sh * c
        pos[d] = sh * c / eq[d] if eq[d] else 0.0
        if traded:
            turn[d] = 2 * traded / eq[d]  # sum of weight changes, as in the monthly engine
    star = avg * (1 + (star0 - star0 / (n / 2) * t) / 100) if mode == "normal" and sh > 0 else (statistics.mean(hist[-5:]) if sh > 0 else None)
    info.update({"asof": ds[-1].isoformat(), "close": round(raw[ds[-1]], 2), "mode": mode, "t": round(t, 2), "parts": n,
                 "avg_cost": round(avg, 2) if sh > 0 else None, "stock_pct": round(sh * raw[ds[-1]] / eq[ds[-1]] * 100, 1),
                 "star": round(star, 2) if star else None, "sell_all_at": round(avg * (1 + sell_pct / 100), 2) if sh > 0 else None,
                 "back_to_normal_above": round(avg * (1 - sell_pct / 100), 2) if mode == "reverse" else None})
    info["ledger"] = {"pos": pos, "trades": [], "turn": turn, "cost": COST}
    return eq, info


WHIPSAW_DAYS = 63  # an exit followed by re-entry within this many trading days at a higher signal close is a whipsaw


def trend_daily(sig: dict[dt.date, float], fund: dict[dt.date, float], tb: dict, n: int = 200, delay: int = 1,
                cost: float = COST) -> tuple[dict, dict]:
    """Gayed and Bilello (2016): hold the fund while the index's daily close is above its n-day average, otherwise
    T-bills, checked every trading day. The switch is made `delay` closes after the signal (1 = the NEXT day's close, no
    same-close trading; 2 = a day later than that), at `cost` per switch. info["ledger"] holds each day's position and
    every switch, so exposure, turnover and costs can be reconciled with the equity curve."""
    ds = sorted(d for d in fund if d in sig)
    eq, v, on, hist, switches = {}, 1.0, False, [], 0
    want: list[bool] = []
    pos: dict[dt.date, bool] = {}
    trades: list[tuple[dt.date, bool]] = []
    last = tb[max(tb)]
    for i, d in enumerate(ds):
        if i:
            a = ds[i - 1]
            v *= (fund[d] / fund[a]) if on else (1 + tb.get(_ym(d), last) / 100 / 252)
        target = want[i - delay] if i >= delay else False
        if target != on:  # act on the signal from `delay` closes ago at today's close
            v *= 1 - cost; on = target; switches += 1; trades.append((d, on))
        hist.append(sig[d])
        want.append(len(hist) >= n and sig[d] > statistics.fmean(hist[-n:]))
        eq[d] = v; pos[d] = on  # position held from this close to the next
    line = statistics.fmean(hist[-n:])
    years = (ds[-1] - ds[0]).days / 365.25
    # whipsaws: an exit, then a re-entry within WHIPSAW_DAYS trading days at a higher signal close than the exit's
    ix = {d: i for i, d in enumerate(ds)}
    whips = []
    for j, (d, now_in) in enumerate(trades):
        if now_in or j + 1 >= len(trades):
            continue
        r = trades[j + 1][0]
        if ix[r] - ix[d] <= WHIPSAW_DAYS and sig[r] > sig[d]:
            whips.append({"exit": d.isoformat(), "reentry": r.isoformat(), "index_pct": round((sig[r] / sig[d] - 1) * 100, 2),
                          "fund_pct": round((fund[r] / fund[d] - 1) * 100, 2)})
    info = {"asof": ds[-1].isoformat(), "close": round(sig[ds[-1]], 2), "line": round(line, 2), "gap_pct": round((sig[ds[-1]] / line - 1) * 100, 1),
            "in_fund": on, "signal_in": want[-1], "switches_per_year": round(switches / years, 1) if years else None,
            "ledger": {"pos": pos, "trades": trades, "switches": switches, "cost": cost, "whipsaws": whips}}
    return eq, info


def ledger_stats(led: dict, start: str, end: str) -> dict:
    """Exposure, turnover, switches, costs and whipsaws from a daily rule's own ledger between two months (inclusive).
    Turnover uses the monthly engine's measure (sum of weight changes), so one full switch counts 200%."""
    days = [d for d in led["pos"] if start <= _ym(d) <= end]
    if not days:
        return {}
    tr = [(d, x) for d, x in led["trades"] if start <= _ym(d) <= end]
    per_m: dict[str, float] = {}
    for d in days:
        per_m.setdefault(_ym(d), 0.0)
    for d, _ in tr:
        per_m[_ym(d)] += 2.0
    if "turn" in led:  # rules that trade in slices (Laoer): the measured daily turnover
        per_m = {m: 0.0 for m in per_m}
        for d, t in led["turn"].items():
            if _ym(d) in per_m:
                per_m[_ym(d)] += t
    months = sorted(per_m)
    yrs = (days[-1] - days[0]).days / 365.25
    exp = [led["pos"][d] for d in days]
    out = {"in_market_pct": round(statistics.fmean(float(x) for x in exp) * 100), "tbills_pct": round(100 - statistics.fmean(float(x) for x in exp) * 100),
           "avg_turnover_pct": round(statistics.fmean(per_m[m] for m in months[1:]) * 100) if len(months) > 1 else None,
           "switches": len(tr), "switches_per_year": round(len(tr) / yrs, 1) if yrs else None,
           "costs_paid_pct": round((1 - (1 - led["cost"]) ** len(tr)) * 100, 1) if "turn" not in led else None}
    if "whipsaws" in led:
        w = [x for x in led["whipsaws"] if start <= x["exit"][:7] <= end]
        out["whipsaws"] = {"count": len(w), "index_cost_pct": round(sum(x["index_pct"] for x in w), 1),
                           "fund_cost_pct": round(sum(x["fund_pct"] for x in w), 1), "window_days": WHIPSAW_DAYS}
    return out


# Which S&P 500 series the daily 200-day line is drawn on. Gayed and Bilello (2016), footnote 15: "We use daily closing
# prices of the total return series to calculate the Moving Average for the S&P 500." So the total-return series
# (dividend-adjusted SPY from 1993; the index with dividends added back before) is the published rule and the primary
# result; the price-index line (what a price chart shows) is kept as a labelled variant. The page reads the label from
# the data, and a test checks that the label matches this setting.
SIGNAL_SOURCE = "total_return"
SIGNAL_LABEL = {"total_return": "S&P 500 total return (dividends included), as Gayed and Bilello published",
                "price": "S&P 500 price index (a variant of Gayed and Bilello, who used total return)"}
# Daily-signal rules: px key -> (index, fund from LEV or the index itself, signal source)
OTHER_SOURCE = "price" if SIGNAL_SOURCE == "total_return" else "total_return"
DAILY_TREND = {"D200_SPY1x": ("SPY", "SPY", SIGNAL_SOURCE), "D200_SPY2x": ("SPY", "SPY2x", SIGNAL_SOURCE), "D200_SPY3x": ("SPY", "SPY3x", SIGNAL_SOURCE),
               "D200V_SPY2x": ("SPY", "SPY2x", OTHER_SOURCE), "D200V_SPY3x": ("SPY", "SPY3x", OTHER_SOURCE),
               "D200_QQQ3x": ("QQQ", "QQQ3x", SIGNAL_SOURCE)}


def signal_series(idx: str, source: str = SIGNAL_SOURCE) -> tuple[dict, str]:
    """The series the 200-day line is drawn on (see SIGNAL_SOURCE). QQQ has no free daily Nasdaq 100 index here, so its
    rule uses QQQ itself (dividends under 1% a year, small effect)."""
    if idx == "SPY":
        if source == "price":
            p = CACHE / "_GSPC_long1950.json"  # the full-length index series (the short "_GSPC" cache can start late)
            g = {dt.date.fromisoformat(k): v for k, v in json.loads(p.read_text()).items()} if p.exists() else {}
            if g and max(g) >= max(daily("SPY")) and min(g) <= min(daily("SPY")):
                return g, SIGNAL_LABEL["price"]
            print("::warning::S&P 500 price index missing the latest day; the price-index variant falls back to adjusted SPY")
        return daily("SPY"), SIGNAL_LABEL["total_return"]
    return daily(idx), idx
DAILY_RULES = {"lev1_200d": "D200_SPY1x", "lev2_200d": "D200_SPY2x", "lev3_200d": "D200_SPY3x", "lev2_200d_px": "D200V_SPY2x",
               "lev3_200d_px": "D200V_SPY3x", "tqqq_200d": "D200_QQQ3x"}
# Rules on the same signal are one finding, not several (2x and 3x of one rule passing are not independent passes).
FAMILY = {"lev1_200d": "spy_200d", "lev2_200d": "spy_200d", "lev3_200d": "spy_200d", "lev2_200d_px": "spy_200d", "lev3_200d_px": "spy_200d",
          "lev2_trend": "spy_10m", "lev3_trend": "spy_10m", "trend_spy": "spy_10m", "vol_managed_2x": "volman", "vol_managed_15x": "volman"}


def month_var(raw: dict[dt.date, float]) -> dict[str, tuple[float, int]]:
    """Sum of squared daily returns in each calendar month (its realized variance) and the number of days."""
    ds = sorted(raw)
    out: dict[str, tuple[float, int]] = {}
    for a, b in zip(ds, ds[1:]):
        s, n = out.get(_ym(b), (0.0, 0))
        out[_ym(b)] = (s + (raw[b] / raw[a] - 1) ** 2, n + 1)
    return out


def monthly(sym: str, raw: dict | None = None) -> tuple[dict[str, float], str | None, dict]:
    """Completed month-end closes; the current month counts once its last weekday's close is in."""
    raw = raw if raw is not None else daily(sym)
    if not raw:
        return {}, None, {}
    by: dict[str, tuple[dt.date, float]] = {}
    for d in sorted(raw):
        by[f"{d.year}-{d.month:02d}"] = (d, raw[d])
    last_day = max(raw)
    nxt = last_day + dt.timedelta(days=1)
    while nxt.weekday() >= 5:
        nxt += dt.timedelta(days=1)
    months = {k: v[1] for k, v in by.items()}
    partial = None
    if nxt.month == last_day.month:
        partial = f"{last_day.year}-{last_day.month:02d}"
    latest = {"date": last_day.isoformat(), "close": raw[last_day]}
    return months, partial, latest


def ret(px: dict, sym: str, m: str, back: int, months: list[str], skip: int = 0) -> float | None:
    i = months.index(m)
    if i - back < 0:
        return None
    a, b = months[i - back], months[i - skip]
    if a not in px[sym] or b not in px[sym]:
        return None
    return px[sym][b] / px[sym][a] - 1


def sma_above(px: dict, sym: str, m: str, months: list[str], n: int = 10) -> bool | None:
    i = months.index(m)
    window = months[i - n + 1:i + 1]
    if i - n + 1 < 0 or any(k not in px[sym] for k in window):
        return None
    return px[sym][m] > statistics.mean(px[sym][k] for k in window)


def bill_12m(tb: dict, m: str, months: list[str]) -> float:
    i = months.index(m)
    return sum(tb.get(k, 0) / 100 / 12 for k in months[max(0, i - 11):i + 1])


def vol_exposure(rv: dict, m: str, months: list[str], cap: float) -> float | None:
    """Moreira and Muir (2017): exposure = (average past monthly variance) / (this month's variance), capped. Calm
    months mean more stock next month, turbulent ones less. The average uses only months up to m (no look-ahead)."""
    i = months.index(m)
    past = [rv[k][0] / rv[k][1] for k in months[:i + 1] if k in rv and rv[k][1] >= 5]
    if len(past) < VOL_MIN_MONTHS or m not in rv or rv[m][1] < 1:
        return None
    now = rv[m][0] / rv[m][1]
    return min(cap, statistics.mean(past) / now) if now > 0 else cap


def rules(px: dict, tb: dict, months: list[str], rv: dict | None = None, only: set | None = None) -> dict:
    """Each rule maps a decision month to target weights for the next month (None = not enough history yet)."""
    def hold_spy(m):
        return {"SPY": 1.0} if m in px["SPY"] else None

    def hold(sym):
        return lambda m: {sym: 1.0} if m in px.get(sym, {}) else None

    def trend_into(sig, asset):
        def f(m):
            a = sma_above(px, sig, m, months) if sig in px else None
            if a is None or m not in px.get(asset, {}):
                return None
            return {asset: 1.0} if a else {CASH: 1.0}
        return f

    def vol_managed(cap):
        def f(m):
            if rv is None or "SPY2x" not in px or m not in px["SPY"]:
                return None
            w = vol_exposure(rv, m, months, cap)
            if w is None:
                return None
            w = round(w, 2)  # whole percentage points; avoids trading on noise
            if w <= 1:
                return {"SPY": w, CASH: round(1 - w, 2)} if w < 1 else {"SPY": 1.0}
            return {"SPY2x": round(w - 1, 2), "SPY": round(2 - w, 2)}  # e.g. 1.4x = 40% in a 2x fund + 60% SPY
        return f

    def sixty_forty(m):
        return {"SPY": 0.6, "TLT": 0.4} if m in px["SPY"] and m in px["TLT"] else None

    def trend_spy(m):
        a = sma_above(px, "SPY", m, months)
        return None if a is None else ({"SPY": 1.0} if a else {CASH: 1.0})

    def dual(m):
        rs, re_, rt = ret(px, "SPY", m, 12, months), ret(px, "EFA", m, 12, months), ret(px, "TLT", m, 12, months)
        if None in (rs, re_, rt):
            return None
        if rs <= bill_12m(tb, m, months):
            return {"TLT": 1.0}
        return {"SPY": 1.0} if rs >= re_ else {"EFA": 1.0}

    def sector_mom(m, filtered=False):
        scores = [(ret(px, s, m, 12, months, skip=1), s) for s in SECTORS]
        if any(v is None for v, _ in scores):
            return None
        if filtered:
            a = sma_above(px, "SPY", m, months)
            if a is None:
                return None
            if not a:
                return {CASH: 1.0}
        top = [s for _, s in sorted(scores, reverse=True)[:3]]
        return {s: 1 / 3 for s in top}

    def five_trend(m):
        w = {}
        for s in ("SPY", "EFA", "EEM", "TLT", "GLD"):
            a = sma_above(px, s, m, months)
            if a is None:
                return None
            k = s if a else CASH
            w[k] = w.get(k, 0) + 0.2
        return w

    out = {
        "hold_spy": ("Hold SPY", "Buy the S&P 500 and never trade. The benchmark every other rule has to beat.", hold_spy),
        "vol_managed_2x": ("Volatility-managed S&P, up to 2x", "Each month-end, set S&P exposure to the long-run average volatility divided by this month's: more stock after calm months (up to 2x, using a 2x S&P fund such as SSO), less after turbulent ones, the rest in T-bills (Moreira and Muir 2017).", vol_managed(2.0)),
        "vol_managed_15x": ("Volatility-managed S&P, up to 1.5x", "The same rule with exposure capped at 1.5x: less borrowing, so a smaller edge and smaller drops.", vol_managed(1.5)),
        "lev2_trend": ("2x S&P with trend", "A 2x S&P fund (such as SSO) while SPY's month-end close is above its 10-month average, otherwise T-bills (Gayed and Bilello 2016, with Faber's monthly signal).", trend_into("SPY", "SPY2x")),
        "lev3_trend": ("3x S&P with trend", "A 3x S&P fund (such as UPRO) on the same signal. The same idea with more borrowing.", trend_into("SPY", "SPY3x")),
        "qqq2_trend": ("2x Nasdaq 100 with trend", "A 2x Nasdaq 100 fund (such as QLD) while QQQ's month-end close is above its 10-month average, otherwise T-bills.", trend_into("QQQ", "QQQ2x")),
        "lev1_200d": ("S&P, daily 200-day trend (no leverage)", "SPY while the S&P 500's daily total-return close is above its 200-day average, otherwise T-bills; checked every day, switching at the next day's close. The timing rule alone, with no borrowing.", hold("D200_SPY1x")),
        "lev2_200d": ("2x S&P, daily 200-day trend", "A 2x S&P fund (such as SSO) on the same daily 200-day signal (Gayed and Bilello 2016, as published: the line is drawn on the S&P 500 total-return series).", hold("D200_SPY2x")),
        "lev3_200d": ("3x S&P, daily 200-day trend", "A 3x S&P fund (such as UPRO) while the S&P 500's daily total-return close is above its 200-day average, otherwise T-bills; checked every day, switching at the next day's close (Gayed and Bilello 2016, as published).", hold("D200_SPY3x")),
        "lev2_200d_px": ("2x S&P, daily 200-day trend (price-index variant)", "The same 2x rule with the line drawn on the S&P 500 price index instead of total return: a variant, not the published rule.", hold("D200V_SPY2x")),
        "lev3_200d_px": ("3x S&P, daily 200-day trend (price-index variant)", "The same 3x rule with the line drawn on the S&P 500 price index instead of total return: a variant, not the published rule.", hold("D200V_SPY3x")),
        "hold_spy2x": ("2x S&P, no timing", "A 2x S&P fund held all the time. About the same volatility as the 3x timing rule, so the two together show what comes from timing and what from borrowing.", hold("SPY2x")),
        "tqqq_200d": ("TQQQ, daily 200-day trend", "TQQQ while QQQ's daily close is above its 200-day average, otherwise T-bills; checked every day, switching at the next day's close. Gayed and Bilello's rule applied to the Nasdaq 100. Rebuilt from QQQ before 2010.", hold("D200_QQQ3x")),
        "laoer_tqqq": ("Laoer's infinite buying, TQQQ", "Laoer's method (V4.0, 40 parts): buy TQQQ a slice each day while it sits below the star line, sell a quarter above it, sell everything 15% above average cost and start again; when the cash runs out, sell slowly until the price recovers. Run daily on closes.", hold("LAOER")),
        "hold_tqqq": ("Hold TQQQ", "Buy a 3x Nasdaq 100 fund and never trade. Rebuilt from QQQ before TQQQ launched in 2010.", hold("QQQ3x")),
        "hold_qqq": ("Hold Nasdaq 100", "Buy QQQ and never trade: a bet that large growth companies keep beating the wider market.", hold("QQQ")),
        "sixty_forty": ("60/40 stocks and bonds", "60% SPY and 40% long Treasuries (TLT), rebalanced each month.", sixty_forty),
        "trend_spy": ("Trend: S&P or T-bills", "SPY while its month-end close is above its 10-month average, otherwise T-bills (Faber 2007).", trend_spy),
        "dual_momentum": ("Dual momentum", "If US stocks beat T-bills over 12 months, hold the stronger of US (SPY) or developed markets outside the US (EFA); otherwise long Treasuries (TLT) (Antonacci 2014).", dual),
        "sector_momentum": ("Sector momentum", "The 3 strongest of the 9 original S&P sectors over the past 12 months (skipping the latest month), equal weight (Moskowitz and Grinblatt 1999).", lambda m: sector_mom(m)),
        "sector_momentum_trend": ("Sector momentum with trend", "The same 3 strongest sectors, but only while SPY is above its 10-month average; otherwise T-bills.", lambda m: sector_mom(m, True)),
        "five_asset_trend": ("Five-asset trend", "20% each in US stocks, developed and emerging markets, long Treasuries and gold, each held only while above its own 10-month average, otherwise T-bills (Faber 2007).", five_trend),
    }
    return {k: v for k, v in out.items() if only is None or k in only}


def simulate(fn, px: dict, tb: dict, months: list[str]) -> dict | None:
    rets, dates, prev_w, turnovers, in_mkt, weights, bases = [], [], {}, [], [], [], []
    for i in range(len(months) - 1):
        m, nxt = months[i], months[i + 1]
        w = fn(m)
        if w is None:
            continue
        r = 0.0
        for s, wt in w.items():
            if s == CASH:
                r += wt * tb.get(nxt, 0) / 100 / 12
            else:
                if nxt not in px[s]:
                    r = None
                    break
                r += wt * (px[s][nxt] / px[s][m] - 1)
        if r is None:
            continue
        keys = set(w) | set(prev_w)
        to = sum(abs(w.get(k, 0) - prev_w.get(k, 0)) for k in keys) if prev_w else 1.0
        r -= COST * to
        # drift weights to month end so next month's turnover is measured from what is actually held
        grown = {s: wt * ((tb.get(nxt, 0) / 100 / 12 + 1) if s == CASH else px[s][nxt] / px[s][m]) for s, wt in w.items()}
        tot = sum(grown.values())
        prev_w = {s: v / tot for s, v in grown.items()}
        rets.append(r); dates.append(nxt); turnovers.append(to); in_mkt.append(1 - w.get(CASH, 0)); weights.append(w); bases.append(m)
    if len(rets) < 36:
        return None
    return {"rets": rets, "dates": dates, "turnover": turnovers, "in_mkt": in_mkt, "weights": weights, "bases": bases}


def by_month(dpx: dict) -> dict:
    """symbol -> month -> [(date, close), ...] for daily marking."""
    out: dict = {}
    for s, ser in dpx.items():
        m: dict = {}
        for d in sorted(ser):
            m.setdefault(_ym(d), []).append((d, ser[d]))
        out[s] = m
    return out


def daily_marks(sim: dict, bm: dict, tb: dict, clock: str = "SPY") -> list[tuple[dt.date, str, float]]:
    """The monthly rule's value at every daily close: weights set at a month-end close drift with each holding's daily
    close until the next month-end (cash accrues T-bill interest day by day). At each month-end it equals the monthly
    engine's value exactly, so worst drops can be measured on daily closes instead of month-ends only."""
    out, v = [], 1.0
    for w, m, nxt, r, to in zip(sim["weights"], sim["bases"], sim["dates"], sim["rets"], sim["turnover"]):
        held = [s for s in w if s != CASH]
        if not out:  # the starting point: the close the first decision was made at
            ref = bm[held[0] if held else clock].get(m) or bm[clock].get(m)
            out.append((ref[-1][0] if ref else dt.date(int(m[:4]), int(m[5:]), 28), m, 1.0))
        days = sorted({d for s in (held or [clock]) for d, _ in bm[s].get(nxt, [])})
        base = {s: bm[s][m][-1][1] for s in held}
        cur = dict(base)
        it = {s: iter(bm[s].get(nxt, [])) for s in held}
        nxt_px = {s: next(it[s], None) for s in held}
        for k, d in enumerate(days, 1):
            for s in held:
                while nxt_px[s] is not None and nxt_px[s][0] <= d:
                    cur[s] = nxt_px[s][1]; nxt_px[s] = next(it[s], None)
            g = sum(wt * (1 + tb.get(nxt, 0) / 1200 * k / len(days)) if s == CASH else wt * cur[s] / base[s] for s, wt in w.items())
            out.append((d, nxt, v * (g - COST * to)))
        v *= 1 + r
        if out[-1][1] == nxt:
            out[-1] = (out[-1][0], nxt, v)  # exact month-end value (guards against rounding in the daily path)
    return out


def daily_dd(marks: list, start: str, end: str) -> float | None:
    """Worst fall on daily closes over the months start..end, measured from the close before start."""
    if not marks:
        return None
    pts = [x for x in marks if start <= x[1] <= end]
    before = [x for x in marks if x[1] < start]
    seq = ([before[-1][2]] if before else []) + [x[2] for x in pts]
    if len(seq) < 2:
        return None
    pk, dd = seq[0], 0.0
    for x in seq:
        pk = max(pk, x); dd = min(dd, x / pk - 1)
    return dd


def fmt_dd(dd: float) -> float:
    return (max(round(dd * 100, 1), -99.9) if dd > -1 else -100.0) if dd < -0.99 else round(dd * 100)


def stats(rets: list[float], dates: list[str], tb: dict, in_mkt: list[float] | None = None, marks: list | None = None) -> dict:
    eq, pk, dd, curve = 1.0, 1.0, 0.0, []
    for r, d in zip(rets, dates):
        eq *= 1 + r; pk = max(pk, eq); dd = min(dd, eq / pk - 1); curve.append((d, eq))
    yrs = len(rets) / 12
    ex = [r - tb.get(d, 0) / 100 / 12 for r, d in zip(rets, dates)]
    sd = statistics.pstdev(rets) * math.sqrt(12)
    years = {}
    for r, d in zip(rets, dates):
        years[d[:4]] = years.get(d[:4], 1.0) * (1 + r)
    full_years = {y: v for y, v in years.items() if sum(1 for d in dates if d[:4] == y) == 12}
    out = {"start": dates[0], "end": dates[-1], "years": round(yrs, 1), "cagr_pct": round((eq ** (1 / yrs) - 1) * 100, 1),
           "max_dd_pct": (max(round(dd * 100, 1), -99.9) if dd > -1 else -100.0) if dd < -0.99 else round(dd * 100), "vol_pct": round(sd * 100), "sharpe": round(statistics.mean(ex) * 12 / sd, 2) if sd else None,
           "worst_year_pct": round((min(full_years.values()) - 1) * 100) if full_years else None,
           "worst_year": min(full_years, key=full_years.get) if full_years else None, "growth_of_1": round(eq, 2)}
    if in_mkt:
        out["in_market_pct"] = round(statistics.mean(in_mkt) * 100)
    # Volatility from daily closes when the daily path is known (monthly returns understate it), and return per unit of
    # that risk (CAGR / volatility), the comparison that leverage alone cannot improve.
    if marks:
        pts = [x[2] for x in marks if dates[0] <= x[1] <= dates[-1]]
        dr = [b / a - 1 for a, b in zip(pts, pts[1:])]
        if len(dr) > 250:
            out["vol_monthly_pct"] = out["vol_pct"]
            out["vol_pct"] = round(statistics.pstdev(dr) * math.sqrt(252) * 100, 1)
    out["return_per_vol"] = round(out["cagr_pct"] / out["vol_pct"], 2) if out["vol_pct"] else None
    # Worst drop on daily closes when the daily path is known; the month-end figure is kept beside it (it misses falls
    # that recover before a month ends).
    out["max_dd_month_end_pct"] = out["max_dd_pct"]
    dd_d = daily_dd(marks, dates[0], dates[-1]) if marks else None
    if dd_d is not None:
        out["max_dd_pct"] = fmt_dd(min(dd_d, dd))
        out["dd_basis"] = "daily"
    else:
        out["dd_basis"] = "month-end"
    return out, curve


# When the exact version of each rule run here was published: the record after that date was out of sample for its
# authors. A test fails if any date here is earlier than the publication of the version actually simulated.
PUBLISHED = {"vol_managed_2x": ("2017-08", "Moreira and Muir, 2017"), "vol_managed_15x": ("2017-08", "Moreira and Muir, 2017"),
             "lev2_trend": ("2016-01", "Gayed and Bilello, 2016"), "lev3_trend": ("2016-01", "Gayed and Bilello, 2016"),
             "qqq2_trend": ("2016-01", "Gayed and Bilello, 2016"), "lev2_200d": ("2016-01", "Gayed and Bilello, 2016"),
             "lev3_200d": ("2016-01", "Gayed and Bilello, 2016"), "tqqq_200d": ("2016-01", "Gayed and Bilello, 2016"),
             "lev1_200d": ("2016-01", "Gayed and Bilello, 2016"), "lev2_200d_px": ("2016-01", "Gayed and Bilello, 2016 (the idea; this price-index line is a variant)"),
             "lev3_200d_px": ("2016-01", "Gayed and Bilello, 2016 (the idea; this price-index line is a variant)"),
             # the V4.0 rules run here were published in March 2026; earlier versions (V2.0, 2021) differ, so the
             # out-of-sample record for these exact rules starts in 2026 and is too short to score yet
             "laoer_tqqq": ("2026-03", "Laoer, V4.0, 2026"),
             "trend_spy": ("2007-01", "Faber, 2007"), "five_asset_trend": ("2007-01", "Faber, 2007"),
             "dual_momentum": ("2015-01", "Antonacci, 2014"), "sector_momentum": ("2000-01", "Moskowitz and Grinblatt, 1999"),
             "sector_momentum_trend": ("2007-01", "the trend filter, Faber, 2007")}
# Publication month of the exact version of each rule simulated here (tests check PUBLISHED never starts earlier).
VERSION_DATE = {"vol_managed_2x": "2017-08", "vol_managed_15x": "2017-08", "lev2_trend": "2016-01", "lev3_trend": "2016-01", "qqq2_trend": "2016-01",
                "lev1_200d": "2016-01", "lev2_200d": "2016-01", "lev3_200d": "2016-01", "lev2_200d_px": "2016-01", "lev3_200d_px": "2016-01",
                "tqqq_200d": "2016-01", "laoer_tqqq": "2026-03", "trend_spy": "2007-01", "five_asset_trend": "2007-01", "dual_momentum": "2014-01",
                "sector_momentum": "1999-08", "sector_momentum_trend": "2007-01"}
TRACKING_TOLERANCE = {"tracking_error_pct": 4.0, "cagr_gap_pct": 1.0}  # the build warns if the rebuilt funds drift further
ST_RATE, LT_RATE = 0.32, 0.15  # illustrative federal rates for the tax view; the page says so


def _net_tax(a: float, b: float, carry: float, sr: float, lr: float) -> tuple[float, float]:
    """Tax on a year's short-term (a) and long-term (b) gains after netting and any loss carried forward."""
    if carry < 0:
        use = max(carry, -max(a, 0)); a += use; carry -= use
        use = max(carry, -max(b, 0)); b += use; carry -= use
    if a < 0 < b:
        b += a; a = 0
    elif b < 0 < a:
        a += b; b = 0
    if a + b < 0 or (a <= 0 and b <= 0):
        return 0.0, carry + min(a, 0) + min(b, 0)
    return sr * max(a, 0) + lr * max(b, 0), carry


TAX_FED = [(12, 0), (22, 15), (24, 15), (32, 15), (35, 20), (37, 20)]  # federal ordinary / long-term rate pairs
TAX_STATE = [0, 5, 10]


def tax_sim(fn, px: dict, tb: dict, months: list[str], start: str, sr: float = None, lr: float = None) -> dict | None:
    """Same rule in a taxable account: FIFO lots, gains taxed in the year they are realized (held under 12 months =
    short-term), losses offset gains and carry forward, tax paid from the account at each year end. Dividends and
    T-bill interest are left out for every rule, so this isolates the tax caused by selling. Unsold gains stay deferred."""
    sr = ST_RATE if sr is None else sr
    lr = LT_RATE if lr is None else lr
    if start not in months:
        return None
    i0 = months.index(start) - 1
    cidx, c = {}, 1.0
    for m in months:
        c *= 1 + tb.get(m, 0) / 100 / 12
        cidx[m] = c
    price = lambda s, m: cidx[m] if s == CASH else px[s].get(m)  # noqa: E731
    lots: dict[str, list[list[float]]] = {}
    st = lt = carry = 0.0
    st_gross = lt_gross = 0.0
    sale_months = 0
    v0 = None
    for i in range(i0, len(months) - 1):
        m = months[i]
        w = fn(m)
        if w is None or any(s != CASH and m not in px[s] for s in w):
            return None
        val = {s: sum(u * price(s, m) for _, u, _ in ls) for s, ls in lots.items()}
        V = sum(val.values()) if lots else 1.0
        if v0 is None:
            v0 = V
        target = {s: V * wt for s, wt in w.items()}
        sells = {s: val.get(s, 0) - target.get(s, 0) for s in set(val) | set(target) if val.get(s, 0) - target.get(s, 0) > 1e-12}
        buys = {s: target.get(s, 0) - val.get(s, 0) for s in set(val) | set(target) if target.get(s, 0) - val.get(s, 0) > 1e-12}
        sold_taxable = False
        for s, amt in sells.items():
            p, left = price(s, m), amt
            for lot in lots.get(s, []):
                if left <= 1e-12:
                    break
                lv = lot[1] * p
                take = min(lv, left)
                frac = take / lv if lv else 0
                gain = take - lot[2] * frac
                if s != CASH:
                    sold_taxable = True
                    if i - lot[0] < 12:
                        st += gain; st_gross += max(gain, 0)
                    else:
                        lt += gain; lt_gross += max(gain, 0)
                lot[1] *= 1 - frac; lot[2] *= 1 - frac
                left -= take
            lots[s] = [lt_ for lt_ in lots.get(s, []) if lt_[1] > 1e-12]
        sale_months += sold_taxable
        tot_buy = sum(buys.values())
        cost = COST * (sum(sells.values()) + tot_buy)
        for s, amt in buys.items():
            spend = amt - cost * amt / tot_buy if tot_buy else amt
            lots.setdefault(s, []).append([i, spend / price(s, m), spend])
        if m.endswith("-12") or i == len(months) - 2:
            tax, carry = _net_tax(st, lt, carry, sr, lr)
            st = lt = 0.0
            Vn = sum(u * price(s, m) for s, ls in lots.items() for _, u, _ in ls)
            if tax > 0 and Vn > 0:
                k = 1 - tax / Vn
                for ls in lots.values():
                    for lot in ls:
                        lot[1] *= k; lot[2] *= k
    end = months[-1]
    Vend = sum(u * price(s, end) for s, ls in lots.items() for _, u, _ in ls)
    yrs = (len(months) - 1 - i0) / 12
    g = st_gross + lt_gross
    # If everything were sold at the end: tax the unrealized gains too
    a = b = 0.0
    iend = len(months) - 1
    for sym, ls in lots.items():
        if sym == CASH:
            continue
        for e, u, basis in ls:
            gain = u * price(sym, end) - basis
            if iend - e < 12:
                a += gain
            else:
                b += gain
    tax_end, _ = _net_tax(a, b, carry, sr, lr)
    return {"after_tax_cagr_pct": round(((Vend / v0) ** (1 / yrs) - 1) * 100, 1),
            "sold_at_end_cagr_pct": round((((Vend - tax_end) / v0) ** (1 / yrs) - 1) * 100, 1), "sale_months_per_year": round(sale_months / yrs, 1),
            "short_term_share_pct": round(st_gross / g * 100) if g > 0 else None}


def new_money(spx: dict, tb: dict, months: list[str], horizon: int = 24, asset: dict | None = None) -> dict:
    """Putting a lump of new cash in: all at once, spread over 6 or 12 months, wait for the trend rule, or wait for a
    10% drop. Every month-end start with enough history; value after `horizon` months; cash waiting earns T-bills.
    The money goes into SPY, or into `asset` (a rule's month-end value series) when given; the waiting signals are
    always read on SPY, as the plan card states them."""
    sm = [m for m in months if m in spx]
    above_m, peak_m, hi = {}, {}, 0.0
    for j, m in enumerate(sm):
        hi = max(hi, spx[m]); peak_m[m] = hi
        if j >= 9:
            above_m[m] = spx[m] > statistics.mean(spx[k] for k in sm[j - 9:j + 1])
    src = asset if asset is not None else spx
    ms = [m for m in sm if m in src]
    p = [src[m] for m in ms]
    s = [spx[m] for m in ms]
    bill = [tb.get(m, 0) / 100 / 12 for m in ms]
    above = [above_m.get(m) for m in ms]
    peak = [peak_m[m] for m in ms]

    def run(k, plan):
        cash, units = 1.0, 0.0
        for j in range(k, k + horizon + 1):
            if j > k:
                cash *= 1 + bill[j]
            amt = plan(k, j, cash)
            if amt > 0:
                units += amt / p[j]; cash -= amt
        return units * p[k + horizon] + cash - 1

    def spread(n):
        return lambda k, j, cash: cash / (n - (j - k)) if j - k < n else 0.0

    approaches = [
        ("lump", "All at once", "Invest everything at the month-end close.", lambda k, j, cash: cash if j == k else 0.0),
        ("dca6", "Spread over 6 months", "One sixth each month-end, the rest waiting in T-bills.", spread(6)),
        ("dca12", "Spread over 12 months", "One twelfth each month-end.", spread(12)),
        ("trend", "Wait for the trend rule", "Invest at the first month-end close above the 10-month average (at once if it already is); otherwise wait in T-bills.",
         lambda k, j, cash: cash if above[j] else 0.0),
        ("dip", "Wait for a 10% drop", "Invest once SPY closes a month 10% or more below its highest month-end close; if that has not happened within 12 months, invest anyway.",
         lambda k, j, cash: cash if (s[j] <= 0.9 * peak[j] or j - k >= 12) else 0.0),
    ]
    starts = [k for k in range(len(ms) - horizon) if above[k] is not None]
    res = {a[0]: [run(k, a[3]) for k in starts] for a in approaches}
    down5 = [i for i, k in enumerate(starts) if s[k] <= 0.95 * peak[k]]
    out = []
    for key, name, how, _ in approaches:
        r, l = res[key], res["lump"]
        def summ(idx):
            if not idx:
                return None
            rr = [r[i] for i in idx]
            return {"median_pct": round(statistics.median(rr) * 100, 1), "worst_pct": round(min(rr) * 100, 1),
                    "beat_lump_pct": round(sum(r[i] > l[i] + 0.0005 for i in idx) / len(idx) * 100) if key != "lump" else None,
                    "same_pct": round(sum(abs(r[i] - l[i]) <= 0.0005 for i in idx) / len(idx) * 100) if key != "lump" else None,
                    "avg_vs_lump_pct": round(statistics.mean(r[i] - l[i] for i in idx) * 100, 1) if key != "lump" else None, "n": len(idx)}
        out.append({"key": key, "name": name, "how": how, "all": summ(list(range(len(starts)))), "after_pullback": summ(down5)})
    return {"horizon_months": horizon, "first_start": ms[starts[0]], "last_start": ms[starts[-1]], "starts": len(starts),
            "pullback_starts": len(down5), "approaches": out}


def _easter(y: int) -> dt.date:
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l_ = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_) // 451
    mo = (h + l_ - 7 * m + 114) // 31
    return dt.date(y, mo, (h + l_ - 7 * m + 114) % 31 + 1)


def _nth_weekday(y: int, mo: int, wd: int, n: int) -> dt.date:
    d = dt.date(y, mo, 1)
    d += dt.timedelta(days=(wd - d.weekday()) % 7)
    if n > 0:
        return d + dt.timedelta(weeks=n - 1)
    last = (dt.date(y, mo, 28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)
    return last - dt.timedelta(days=(last.weekday() - wd) % 7)


def _observed(d: dt.date) -> dt.date:
    return d - dt.timedelta(days=1) if d.weekday() == 5 else d + dt.timedelta(days=1) if d.weekday() == 6 else d


def nyse_holidays(y: int) -> set[dt.date]:
    h = {_nth_weekday(y, 1, 0, 3), _nth_weekday(y, 2, 0, 3), _easter(y) - dt.timedelta(days=2), _nth_weekday(y, 5, 0, -1),
         _observed(dt.date(y, 6, 19)), _observed(dt.date(y, 7, 4)), _nth_weekday(y, 9, 0, 1), _nth_weekday(y, 11, 3, 4),
         _observed(dt.date(y, 12, 25))}
    if dt.date(y, 1, 1).weekday() != 5:  # a Saturday New Year is not observed on the prior Friday
        h.add(_observed(dt.date(y, 1, 1)))
    return h


def is_trading_day(d: dt.date) -> bool:
    return d.weekday() < 5 and d not in nyse_holidays(d.year)


def last_trading_day(y: int, mo: int) -> dt.date:
    """Last NYSE trading day of the month."""
    d = (dt.date(y, mo, 28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)
    while not is_trading_day(d):
        d -= dt.timedelta(days=1)
    return d


def write_calendar(first: dt.date, n: int = 12) -> None:
    """data/decisions.ics: a subscribable calendar of month-end decision dates, with a heads-up two trading days before."""
    from zoneinfo import ZoneInfo
    ny, url = ZoneInfo("America/New_York"), "https://jhyunkn.github.io/market-analysis/#strategy"
    stamp = NOW.strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//market-analysis//strategy lab//EN", "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
             "X-WR-CALNAME:Strategy lab decisions", "X-WR-CALDESC:Month-end decision dates for the market-analysis strategy lab",
             "REFRESH-INTERVAL;VALUE=DURATION:P1D", "X-PUBLISHED-TTL:P1D"]
    y, mo = first.year, first.month
    for _ in range(n):
        d = last_trading_day(y, mo)
        start = dt.datetime(d.year, d.month, d.day, 16, 45, tzinfo=ny).astimezone(dt.timezone.utc)
        heads, k = d, 0
        while k < 2:
            heads -= dt.timedelta(days=1)
            k += is_trading_day(heads)
        tag = f"{d.year}{d.month:02d}"
        lines += ["BEGIN:VEVENT", f"UID:decision-{tag}@market-analysis", f"DTSTAMP:{stamp}",
                  f"DTSTART:{start.strftime('%Y%m%dT%H%M%SZ')}", f"DTEND:{(start + dt.timedelta(minutes=30)).strftime('%Y%m%dT%H%M%SZ')}",
                  "SUMMARY:Month-end decision: check your rule",
                  f"DESCRIPTION:The month-end close is in. The page rebuilds about 4:40 PM ET; open it and act only if your rule's holdings changed. {url}",
                  f"URL:{url}", "BEGIN:VALARM", "ACTION:DISPLAY", "DESCRIPTION:Month-end decision", "TRIGGER:PT0M", "END:VALARM", "END:VEVENT",
                  "BEGIN:VEVENT", f"UID:headsup-{tag}@market-analysis", f"DTSTAMP:{stamp}",
                  f"DTSTART;VALUE=DATE:{heads.strftime('%Y%m%d')}", f"DTEND;VALUE=DATE:{(heads + dt.timedelta(days=1)).strftime('%Y%m%d')}",
                  f"SUMMARY:Decision on {d.strftime('%a %b')} {d.day}: see how close your rule is",
                  f"DESCRIPTION:Two trading days to the month-end decision. The strategy lab shows whether each rule would change at today's price. {url}",
                  f"URL:{url}", "TRANSP:TRANSPARENT", "END:VEVENT"]
        y, mo = (y + 1, 1) if mo == 12 else (y, mo + 1)
    lines.append("END:VCALENDAR")
    (DATA / "decisions.ics").write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")


def before_etfs(tb: dict) -> dict:
    """The S&P-only rules on 1951-1992, decades the fund records (from 1993) never saw: the S&P 500 index with dividends
    added back at a flat rate (no free daily total-return series goes back that far), leveraged versions rebuilt from
    it the same way as the fund-era ones."""
    p = CACHE / "_GSPC_long1950.json"
    if not p.exists():
        return {}
    px_only = {dt.date.fromisoformat(k): v for k, v in json.loads(p.read_text()).items() if k < "1993-01-01"}
    if len(px_only) < 2000:
        return {}
    # Add dividends back at a flat OLD_DIV_YIELD a year (the S&P's actual yield averaged about 3.9% over 1951-1992),
    # so leveraged rules are not charged for dividends they would have earned.
    ds_, raw, v = sorted(px_only), {}, 1.0
    raw[ds_[0]] = 1.0
    for a, b in zip(ds_, ds_[1:]):
        v *= px_only[b] / px_only[a] + OLD_DIV_YIELD / 252
        raw[b] = v
    px2, dpx2 = {"SPY": monthly("", raw)[0]}, {"SPY": raw}
    sig_main, sig_var = (raw, px_only) if SIGNAL_SOURCE == "total_return" else (px_only, raw)
    for k in ("SPY2x", "SPY3x"):
        _, lev, fee = LEV[k]
        fund = leveraged(raw, lev, fee, tb)
        px2[k], dpx2[k] = monthly("", fund)[0], fund
        # The published signal (SIGNAL_SOURCE) and the other series as a labelled variant. In 1987 the two exit on
        # different days around October 19, which changes the result a lot.
        for tag, sig_ in (("D200_", sig_main), ("D200V_", sig_var)):
            eq_ = trend_daily(sig_, fund, tb)[0]
            px2[tag + k], dpx2[tag + k] = monthly("", eq_)[0], eq_
    eq_ = trend_daily(sig_main, raw, tb)[0]
    px2["D200_SPY1x"], dpx2["D200_SPY1x"] = monthly("", eq_)[0], eq_
    months2 = sorted(px2["SPY"])
    rs = rules(px2, tb, months2, month_var(raw), only={"hold_spy", "trend_spy", "vol_managed_2x", "vol_managed_15x", "lev2_trend", "lev3_trend",
                                                       "lev1_200d", "lev2_200d", "lev3_200d", "lev2_200d_px", "lev3_200d_px", "hold_spy2x"})
    sims = {k: simulate(fn, px2, tb, months2) for k, (_, _, fn) in rs.items()}
    if not sims.get("hold_spy"):
        return {}
    bm2 = by_month(dpx2)
    marks2 = {k: daily_marks(v, bm2, tb) for k, v in sims.items() if v}
    base = dict(zip(sims["hold_spy"]["dates"], sims["hold_spy"]["rets"]))
    out = {}
    for k, s in sims.items():
        if not s:
            continue
        ds = [d for d in s["dates"] if d in base]
        r = [x for d, x in zip(s["dates"], s["rets"]) if d in base]
        a, _ = stats(r, ds, tb, None, marks2[k])
        b, _ = stats([base[d] for d in ds], ds, tb, None, marks2["hold_spy"])
        worst = min(range(len(r)), key=lambda i: r[i])
        out[k] = {"from": ds[0], "to": ds[-1], "cagr_pct": a["cagr_pct"], "max_dd_pct": a["max_dd_pct"], "max_dd_month_end_pct": a["max_dd_month_end_pct"],
                  "vol_pct": a["vol_pct"], "return_per_vol": a["return_per_vol"], "index_cagr_pct": b["cagr_pct"],
                  "index_max_dd_pct": b["max_dd_pct"], "index_return_per_vol": b["return_per_vol"], "worst_month_pct": round(r[worst] * 100, 1), "worst_month": ds[worst]}
    return out


def leverage_check(tb: dict) -> list[dict]:
    """How closely the rebuilt leveraged funds track real ones over the real funds' whole lives."""
    out = []
    for real, (idx, lev, fee) in LEV_CHECK.items():
        r, base = daily(real), daily(idx)
        if not r or not base:
            continue
        syn = leveraged(base, lev, fee, tb)
        ds = [d for d in sorted(r) if d in syn]
        if len(ds) < 500:
            continue
        y = (ds[-1] - ds[0]).days / 365.25
        cg = lambda a, b: round(((b / a) ** (1 / y) - 1) * 100, 1)  # noqa: E731
        rr = [r[b] / r[a] - 1 for a, b in zip(ds, ds[1:])]
        sr = [syn[b] / syn[a] - 1 for a, b in zip(ds, ds[1:])]
        gap = [x - y for x, y in zip(rr, sr)]
        years_ = {}
        for d_, xr, xs in zip(ds[1:], rr, sr):
            a_ = years_.setdefault(d_.year, [1.0, 1.0]); a_[0] *= 1 + xr; a_[1] *= 1 + xs
        full_y = [v_ for y_, v_ in years_.items() if y_ not in (ds[0].year, ds[-1].year)]
        out.append({"fund": real, "from": ds[0].isoformat(), "to": ds[-1].isoformat(), "real_cagr_pct": cg(r[ds[0]], r[ds[-1]]), "model_cagr_pct": cg(syn[ds[0]], syn[ds[-1]]),
                    "fitted": {"fin_spread_pct": round(FIN_SPREAD * 100, 2), "window": f"{ds[0].isoformat()} to {ds[-1].isoformat()}", "targets": "real UPRO and TQQQ daily closes"},
                    "daily_corr": round(statistics.correlation(rr, sr), 4), "tracking_error_pct": round(statistics.pstdev(gap) * math.sqrt(252) * 100, 2),
                    "annual_gap_pct": {"median": round(statistics.median((a_[0] - a_[1]) * 100 for a_ in full_y), 2),
                                       "worst": round(max(((a_[0] - a_[1]) * 100 for a_ in full_y), key=abs), 2)} if full_y else None})
        o_ = out[-1]
        if o_["tracking_error_pct"] > TRACKING_TOLERANCE["tracking_error_pct"] or abs(o_["real_cagr_pct"] - o_["model_cagr_pct"]) > TRACKING_TOLERANCE["cagr_gap_pct"]:
            print(f"::warning::rebuilt {real} drifts from the real fund: tracking error {o_['tracking_error_pct']}% a year, "
                  f"CAGR {o_['model_cagr_pct']} vs {o_['real_cagr_pct']} (tolerance {TRACKING_TOLERANCE})")
    return out


def plan_checks(px: dict, tb: dict, months: list[str], latest: dict, partial: str | None, rv: dict | None = None) -> dict:
    """For each rule, what decides it at the coming month-end and how far today's price is from changing it."""
    def line(s):  # the month-end close at which price equals its 10-month average (with this month as the 10th)
        return statistics.mean(px[s][m] for m in months[-9:])

    def gap(s):
        ln = line(s)
        return {"symbol": s, "now": round(latest[s]["close"], 2), "line": round(ln, 2), "gap_pct": round((latest[s]["close"] / ln - 1) * 100, 1)}

    out = {"hold_spy": [{"kind": "none"}], "hold_qqq": [{"kind": "none"}], "sixty_forty": [{"kind": "rebalance"}],
           "trend_spy": [{"kind": "line", **gap("SPY")}], "lev2_trend": [{"kind": "line", **gap("SPY")}],
           "lev3_trend": [{"kind": "line", **gap("SPY")}], "qqq2_trend": [{"kind": "line", **gap("QQQ")}],
           "five_asset_trend": [{"kind": "line", **gap(s)} for s in ("SPY", "EFA", "EEM", "TLT", "GLD")]}
    if rv:
        ann = lambda k: math.sqrt(rv[k][0] / rv[k][1] * 252) * 100  # noqa: E731
        past = [k for k in months if k in rv and rv[k][1] >= 5]
        avg = math.sqrt(statistics.mean(rv[k][0] / rv[k][1] for k in past) * 252) * 100
        for key, cap in (("vol_managed_2x", 2.0), ("vol_managed_15x", 1.5)):
            c = {"kind": "vol", "cap": cap, "avg_vol_pct": round(avg, 1), "decided_vol_pct": round(ann(months[-1]), 1),
                 "decided_pct": round(min(cap, (avg / ann(months[-1])) ** 2) * 100)}
            if partial and partial in rv:
                c.update({"month_vol_pct": round(ann(partial), 1), "days": rv[partial][1],
                          "now_pct": round(min(cap, (avg / ann(partial)) ** 2) * 100) if ann(partial) > 0 else round(cap * 100)})
            out[key] = [c]
    if partial:
        pm = months + [partial]
        ppx = {s: {**px[s], partial: latest[s]["close"]} for s in px}
        tbx = {**tb, partial: tb.get(partial, tb[max(tb)])}
        r = lambda s: ret(ppx, s, partial, 12, pm)  # noqa: E731
        out["dual_momentum"] = [{"kind": "compare", "what": "SPY 12-month return vs T-bills", "a": round(r("SPY") * 100, 1), "b": round(bill_12m(tbx, partial, pm) * 100, 1)},
                                {"kind": "compare", "what": "SPY vs EFA, 12-month return", "a": round(r("SPY") * 100, 1), "b": round(r("EFA") * 100, 1)}]
        ranks = sorted(((ret(ppx, s, partial, 12, pm, skip=1), s) for s in SECTORS), reverse=True)
        sec = {"kind": "rank", "top": [s for _, s in ranks[:3]], "fourth": ranks[3][1], "margin_pct": round((ranks[2][0] - ranks[3][0]) * 100, 1), "fixed": True}
        out["sector_momentum"] = [sec]
        out["sector_momentum_trend"] = [{"kind": "line", **gap("SPY")}, sec]
    return out


def main() -> int:
    tb = fred("TB3MS")
    if not tb:
        print("::warning::FRED T-bill series unavailable; strategies not rebuilt")
        return 1
    px, partial, latest = {}, None, {}
    for s in ASSETS:
        m, p, l = monthly(s)
        if not m:
            print(f"::warning::no price history for {s}")
            return 1
        px[s], latest[s] = m, l
        partial = partial or p
    lev_daily = {}
    for k, (idx, lev, fee) in LEV.items():
        lev_daily[k] = leveraged(daily(idx), lev, fee, tb)
        px[k], _, latest[k] = monthly(k, lev_daily[k])
    d200_info, d200_led, dpx = {}, {}, {}
    fund_of = lambda f: lev_daily[f] if f in lev_daily else daily(f)  # noqa: E731
    for k, (idx, fund, src) in DAILY_TREND.items():
        sig_, name_ = signal_series(idx, src)
        eq_, d200_info[k] = trend_daily(sig_, fund_of(fund), tb)
        d200_led[k] = d200_info[k].pop("ledger")
        d200_info[k].update({"symbol": name_, "source": src if idx == "SPY" else "fund"})
        px[k], _, latest[k] = monthly(k, eq_)
        dpx[k] = eq_
    rv = month_var(daily("SPY"))
    tq_daily = leveraged(daily("QQQ"), 3, 0.0084, tb)
    real_tq = daily("TQQQ")
    if real_tq:  # use the real fund once it exists, joined to the rebuilt one on its first day
        first = min(d for d in real_tq if d in tq_daily)
        k = tq_daily[first] / real_tq[first]
        tq_daily = {d: (v if d < first else real_tq[d] * k) for d, v in tq_daily.items() if d < first or d in real_tq}
    else:
        k = 1.0
    laoer_eq, laoer_info = laoer(tq_daily, tb)
    laoer_led = laoer_info.pop("ledger")
    for f in ("close", "avg_cost", "star", "sell_all_at", "back_to_normal_above"):  # back to real TQQQ prices
        if laoer_info.get(f):
            laoer_info[f] = round(laoer_info[f] / k, 2)
    if real_tq:  # the same rules started fresh on the real fund's first day, for the record since 2010
        eq2, _ = laoer(real_tq, tb)
        ds2 = sorted(eq2)
        y2 = (ds2[-1] - ds2[0]).days / 365.25
        spy_d, qqq_d = daily("SPY"), daily("QQQ")
        cg = lambda e: round(((e[ds2[-1]] / e[ds2[0]]) ** (1 / y2) - 1) * 100, 1)  # noqa: E731
        def dd(e):
            pk, m = 0.0, 0.0
            for d in ds2:
                pk = max(pk, e[d]); m = min(m, e[d] / pk - 1)
            return round(m * 100)
        laoer_info["real_fund"] = {"from": ds2[0].isoformat(), "cagr_pct": cg(eq2), "max_dd_pct": dd(eq2), "spy_cagr_pct": cg(spy_d), "spy_max_dd_pct": dd(spy_d),
                                   "qqq_cagr_pct": cg(qqq_d), "tqqq_cagr_pct": cg(real_tq), "tqqq_max_dd_pct": dd(real_tq)}
    px["LAOER"], _, latest["LAOER"] = monthly("LAOER", laoer_eq)
    dpx["LAOER"] = laoer_eq
    for s_ in ASSETS:
        dpx[s_] = daily(s_)
    dpx.update(lev_daily)
    bm = by_month(dpx)
    ledgers = {key: d200_led[pk] for key, pk in DAILY_RULES.items()}
    ledgers["laoer_tqqq"] = laoer_led
    months = sorted(set().union(*[set(v) for v in px.values()]) - ({partial} if partial else set()))
    # Ignore the unfinished month in decisions; the provisional read below shows where it stands now.
    for s in px:
        px[s] = {k: v for k, v in px[s].items() if k in months}
    tb_full = dict(tb)
    rs = rules(px, tb, months, rv)
    sims = {k: simulate(fn, px, tb, months) for k, (_, _, fn) in rs.items()}
    marks = {k: daily_marks(v, bm, tb) for k, v in sims.items() if v}
    common_start = max(v["dates"][0] for v in sims.values() if v)
    out_rows, curves = [], {}
    for key, (name, how, fn) in rs.items():
        sim = sims[key]
        if not sim:
            continue
        mk_, mspy = marks.get(key), marks.get("hold_spy")
        full, curve = stats(sim["rets"], sim["dates"], tb, sim["in_mkt"], mk_)
        idx = [i for i, d in enumerate(sim["dates"]) if d >= common_start]
        same, ccurve = stats([sim["rets"][i] for i in idx], [sim["dates"][i] for i in idx], tb, [sim["in_mkt"][i] for i in idx], mk_)
        half = len(idx) // 2
        first, _ = stats([sim["rets"][i] for i in idx[:half]], [sim["dates"][i] for i in idx[:half]], tb, None, mk_)
        second, _ = stats([sim["rets"][i] for i in idx[half:]], [sim["dates"][i] for i in idx[half:]], tb, None, mk_)
        if key in ledgers:  # daily rules: exposure from their own ledger, not from the wrapped equity curve
            for blk in (full, same):
                blk["in_market_pct"] = ledger_stats(ledgers[key], blk["start"], blk["end"]).get("in_market_pct")
        # 3-year rolling windows on the common period: how often it beat holding SPY
        spy = sims["hold_spy"]
        spy_by = dict(zip(spy["dates"], spy["rets"]))
        mine = [(sim["dates"][i], sim["rets"][i]) for i in idx]
        wins = n = 0
        for j in range(0, len(mine) - 36 + 1, 3):
            win = mine[j:j + 36]
            a = math.prod(1 + r for _, r in win)
            b = math.prod(1 + spy_by[d] for d, _ in win)
            wins += a > b; n += 1
        last_m = months[-1]
        now_w = fn(last_m)
        prev_m = months[-2]
        prev_w = fn(prev_m)
        out_rows.append({"key": key, "name": name, "how": how, "full": full, "common": same, "first_half": first, "second_half": second,
                         "beat_spy_3y_pct": round(wins / n * 100) if n and key != "hold_spy" else None, "windows_3y": n,
                         "avg_turnover_pct": round(statistics.mean(sim["turnover"][1:]) * 100) if len(sim["turnover"]) > 1 else None,
                         "holdings": {k: round(v, 3) for k, v in (now_w or {}).items()}, "decided_at": last_m,
                         "family": FAMILY.get(key, key),
                         "changed": bool(prev_w) and set(k for k, v in (now_w or {}).items() if v > 0) != set(k for k, v in prev_w.items() if v > 0)})
        if key in ledgers:
            lg = ledger_stats(ledgers[key], full["start"], full["end"])
            out_rows[-1]["avg_turnover_pct"] = lg.get("avg_turnover_pct")
            out_rows[-1]["ledger"] = lg
        # Against SPY over this rule's whole history (same months), and over each half of it
        ds_all = [d for d in sim["dates"] if d in spy_by]
        r_all = [r for d, r in zip(sim["dates"], sim["rets"]) if d in spy_by]
        h2 = len(ds_all) // 2
        st = lambda rr, dd, mm=None: stats(rr, dd, tb, None, mm)[0]  # noqa: E731
        me_, sp_ = st(r_all, ds_all, mk_), st([spy_by[d] for d in ds_all], ds_all, mspy)
        m1, s1 = st(r_all[:h2], ds_all[:h2], mk_), st([spy_by[d] for d in ds_all[:h2]], ds_all[:h2], mspy)
        m2, s2 = st(r_all[h2:], ds_all[h2:], mk_), st([spy_by[d] for d in ds_all[h2:]], ds_all[h2:], mspy)
        w3 = n3 = 0
        for j in range(0, len(ds_all) - 36 + 1, 3):
            w3 += math.prod(1 + r for r in r_all[j:j + 36]) > math.prod(1 + spy_by[d] for d in ds_all[j:j + 36]); n3 += 1
        out_rows[-1]["vs_spy"] = {"from": ds_all[0], "to": ds_all[-1], "years": me_["years"], "cagr_pct": me_["cagr_pct"], "spy_cagr_pct": sp_["cagr_pct"],
                                  "max_dd_pct": me_["max_dd_pct"], "spy_max_dd_pct": sp_["max_dd_pct"], "sharpe": me_["sharpe"], "spy_sharpe": sp_["sharpe"],
                                  "vol_pct": me_["vol_pct"], "spy_vol_pct": sp_["vol_pct"], "return_per_vol": me_["return_per_vol"], "spy_return_per_vol": sp_["return_per_vol"],
                                  "max_dd_month_end_pct": me_["max_dd_month_end_pct"], "spy_max_dd_month_end_pct": sp_["max_dd_month_end_pct"], "dd_basis": me_["dd_basis"],
                                  "halves_dd": [[m1["max_dd_pct"], s1["max_dd_pct"]], [m2["max_dd_pct"], s2["max_dd_pct"]]], "worst_year_pct": me_["worst_year_pct"], "worst_year": me_["worst_year"],
                                  "halves": [[m1["cagr_pct"], s1["cagr_pct"], ds_all[0][:4] + "–" + ds_all[h2 - 1][:4]], [m2["cagr_pct"], s2["cagr_pct"], ds_all[h2][:4] + "–" + ds_all[-1][:4]]],
                                  "beat_3y_pct": round(w3 / n3 * 100) if n3 and key != "hold_spy" else None, "growth_of_1": me_["growth_of_1"], "spy_growth_of_1": sp_["growth_of_1"]}
        # Since the real TQQQ launched (first full month March 2010): every rule over the era the leveraged funds actually
        # traded, so hold-TQQQ is judged on its real record as well as on the rebuilt one that includes 2000-2002.
        te = [i for i, d in enumerate(sim["dates"]) if d >= TQQQ_ERA and d in spy_by]
        if len(te) >= 24:
            dd_ = [sim["dates"][i] for i in te]
            me3, sp3 = st([sim["rets"][i] for i in te], dd_, mk_), st([spy_by[d] for d in dd_], dd_, mspy)
            out_rows[-1]["tqqq_era"] = {"from": dd_[0], "to": dd_[-1], "years": me3["years"], "cagr_pct": me3["cagr_pct"], "max_dd_pct": me3["max_dd_pct"],
                                        "sharpe": me3["sharpe"], "worst_year_pct": me3["worst_year_pct"], "worst_year": me3["worst_year"], "growth_of_1": me3["growth_of_1"],
                                        "spy_cagr_pct": sp3["cagr_pct"], "spy_max_dd_pct": sp3["max_dd_pct"], "spy_growth_of_1": sp3["growth_of_1"]}
        curves[key] = [[d, round(v, 4)] for d, v in ccurve]
        va = vb = 1.0
        curves[key + "@full"], curves[key + "@spy"] = [], []
        for d, r in zip(ds_all, r_all):
            va *= 1 + r; vb *= 1 + spy_by[d]
            curves[key + "@full"].append([d, round(va, 4)]); curves[key + "@spy"].append([d, round(vb, 4)])
        if key in PUBLISHED:
            frm, src = PUBLISHED[key]
            idx2 = [i for i, d in enumerate(sim["dates"]) if d >= frm]
            if len(idx2) >= 36:
                ds = [sim["dates"][i] for i in idx2]
                mine2, _ = stats([sim["rets"][i] for i in idx2], ds, tb, None, mk_)
                spy2, _ = stats([spy_by[d] for d in ds if d in spy_by], [d for d in ds if d in spy_by], tb, None, mspy)
                out_rows[-1]["since_published"] = {"from": mine2["start"], "source": src, "cagr_pct": mine2["cagr_pct"], "max_dd_pct": mine2["max_dd_pct"],
                                                   "spy_cagr_pct": spy2["cagr_pct"], "spy_max_dd_pct": spy2["max_dd_pct"], "years": mine2["years"]}
    # Provisional read: what each rule would hold if the current month ended at the latest close.
    prov = None
    if partial:
        ppx = {s: {**px[s], partial: latest[s]["close"]} for s in px}
        pmonths = months + [partial]
        prs = rules(ppx, {**tb_full, partial: tb_full.get(partial, tb_full[max(tb_full)])}, pmonths, rv)
        prov = {"month": partial, "asof": latest["SPY"]["date"],
                "holdings": {k: {s: round(w, 3) for s, w in (fn(partial) or {}).items()} for k, (_, _, fn) in prs.items()}}
    # Momentum table for the sector rule, at the decision month and provisionally now
    sector_table = []
    for s in SECTORS:
        sector_table.append({"symbol": s, "mom_12_1_pct": round(ret(px, s, months[-1], 12, months, skip=1) * 100, 1),
                             "above_10m": sma_above(px, s, months[-1], months)})
    sector_table.sort(key=lambda x: -x["mom_12_1_pct"])
    # Live record: log each rule's holdings per decision month; grade with the next month's actual return.
    path = DATA / "strategies.json"
    live = []
    if path.exists():
        try:
            live = json.loads(path.read_text())["rows"][0].get("live", [])
        except Exception:  # noqa: BLE001
            live = []
    for r in out_rows:
        if not any(x["key"] == r["key"] and x["m"] == r["decided_at"] for x in live):
            live.append({"key": r["key"], "m": r["decided_at"], "w": r["holdings"]})
    for x in live:
        if x.get("ret") is not None or x["m"] not in months:
            continue
        i = months.index(x["m"])
        if i + 1 >= len(months):
            continue
        nxt = months[i + 1]
        r = 0.0
        for s, w in x["w"].items():
            r += w * ((tb.get(nxt, 0) / 100 / 12) if s == CASH else (px[s][nxt] / px[s][x["m"]] - 1))
        x["ret"] = round(r * 100, 2)
    next_end = dt.date(int(months[-1][:4]) + (months[-1][5:] == "12"), int(months[-1][5:]) % 12 + 1, 1)
    me = last_trading_day(next_end.year, next_end.month)
    # Taxable-account view of each rule on the common period
    for r in out_rows:
        if r["key"] == "laoer_tqqq" or r["key"] in DAILY_RULES:  # trade daily; the monthly tax model cannot see those sales
            r["tax"], r["tax_grid"] = None, {}
            continue
        r["tax"] = tax_sim(rs[r["key"]][2], px, tb, months, common_start)
        grid = {}
        for f_st, f_lt in TAX_FED:
            for st_ in TAX_STATE:
                t_ = tax_sim(rs[r["key"]][2], px, tb, months, common_start, (f_st + st_) / 100, (f_lt + st_) / 100)
                if t_:
                    grid[f"{f_st}/{f_lt}/{st_}"] = [t_["after_tax_cagr_pct"], t_["sold_at_end_cagr_pct"]]
        r["tax_grid"] = grid
    checks = plan_checks(px, tb_full, months, latest, partial, rv)
    checks["laoer_tqqq"] = [{"kind": "laoer", **laoer_info}]
    checks["hold_tqqq"] = [{"kind": "none"}]
    for key, pk in DAILY_RULES.items():
        checks[key] = [{"kind": "daily", **d200_info[pk]}]
        # Nearby settings: does the result survive a 150- or 250-day line, acting one day later, or paying 0.30% a switch
        # instead of 0.10%? (These checks were fixed in advance; none of them was used to pick a setting.)
        row = next((r for r in out_rows if r["key"] == key), None)
        if not row:
            continue
        idx, fund, src = DAILY_TREND[pk]
        v = row["vs_spy"]
        spy_m = px["SPY"]
        near = []
        sig_n = signal_series(idx, src)[0]
        for n, delay, cost_, kind in ((150, 1, COST, "days"), (250, 1, COST, "days"), (200, 2, COST, "delay"), (200, 1, 0.003, "cost")):
            m_ = monthly("", trend_daily(sig_n, fund_of(fund), tb, n, delay, cost_)[0])[0]
            ds_ = [d for d in months if v["from"] <= d <= v["to"]]
            h = len(ds_) // 2

            def cg_(seq, ser):
                prev = months[months.index(seq[0]) - 1]
                if prev not in ser or seq[-1] not in ser:
                    return None
                return round(((ser[seq[-1]] / ser[prev]) ** (12 / len(seq)) - 1) * 100, 1)
            res = [cg_(ds_, m_), cg_(ds_[:h], m_), cg_(ds_[h:], m_)]
            spy_ = [cg_(ds_, spy_m), cg_(ds_[:h], spy_m), cg_(ds_[h:], spy_m)]
            if None in res or None in spy_:
                continue
            near.append({"days": n, "kind": kind, "delay_days": delay, "cost_pct": round(cost_ * 100, 2), "cagr_pct": res[0], "halves": [res[1], res[2]], "spy_cagr_pct": spy_[0], "spy_halves": [spy_[1], spy_[2]],
                         "beats_all": all(a > b for a, b in zip(res, spy_))})
        checks[key][0]["nearby"] = near
    pre = before_etfs(tb_full)
    for r in out_rows:
        if r["key"] in pre:
            r["before_etfs"] = pre[r["key"]]
        # The bar this lab sets: more return than holding SPY over the whole record, in each half of it, since the
        # rule was published (when there is a date), and on 1951-1992 (for the S&P-only rules).
        v, sp, be = r["vs_spy"], r.get("since_published"), r.get("before_etfs")
        tests = {"whole_record": v["cagr_pct"] > v["spy_cagr_pct"], "earlier_half": v["halves"][0][0] > v["halves"][0][1],
                 "later_half": v["halves"][1][0] > v["halves"][1][1]}
        if sp:
            tests["since_published"] = sp["cagr_pct"] > sp["spy_cagr_pct"]
        if be and r["key"] != "hold_spy":
            tests["before_1993"] = be["cagr_pct"] > be["index_cagr_pct"]
        r["tests"] = tests if r["key"] != "hold_spy" else {}
        r["beats_spy"] = r["key"] != "hold_spy" and all(tests.values())
        # return per unit of risk (CAGR / volatility) against SPY's, the comparison leverage cannot buy
        r["better_risk_adjusted"] = r["key"] != "hold_spy" and (v.get("return_per_vol") or 0) > (v.get("spy_return_per_vol") or 0)
    nm = new_money(px["SPY"], tb, months)
    nm_rules = {}
    for key, sim in sims.items():
        if not sim:
            continue
        base = months[months.index(sim["dates"][0]) - 1]
        cur, v = {base: 1.0}, 1.0
        for d, rr in zip(sim["dates"], sim["rets"]):
            v *= 1 + rr; cur[d] = v
        res = new_money(px["SPY"], tb, months, asset=cur)
        nm_rules[key] = {"first_start": res["first_start"], "starts": res["starts"], "approaches": {a["key"]: a["all"] for a in res["approaches"]}}
    peak = max(max(px["SPY"].values()), latest["SPY"]["close"])
    spy_ln = statistics.mean(px["SPY"][m] for m in months[-10:])
    nm["now"] = {"asof": latest["SPY"]["date"], "close": round(latest["SPY"]["close"], 2), "below_high_pct": round((latest["SPY"]["close"] / peak - 1) * 100, 1),
                 "dip_line": round(0.9 * peak, 2), "trend_in_decided": px["SPY"][months[-1]] > spy_ln, "trend_line": checks["trend_spy"][0]["line"]}
    try:
        write_calendar(me)
    except Exception as e:  # noqa: BLE001
        print(f"::warning::calendar not written: {e}")
    fams: dict[str, list[str]] = {}
    for r in out_rows:
        if r["beats_spy"]:
            fams.setdefault(r["family"], []).append(r["key"])
    payload = {"rows": [{"decided_at": months[-1], "passing_families": fams, "signal_source": SIGNAL_SOURCE, "signal_label": SIGNAL_LABEL[SIGNAL_SOURCE], "next_decision": me.isoformat(), "common_start": common_start, "strategies": out_rows,
                         "curves": curves, "provisional": prov, "sectors": sector_table, "live": live, "checks": checks, "new_money": nm, "new_money_by_rule": nm_rules,
                         "tax_rates": {"short_term_pct": round(ST_RATE * 100), "long_term_pct": round(LT_RATE * 100)},
                         "leverage_check": leverage_check(tb_full),
                         "names": {s: n for s, n in (("SPY", "S&P 500"), ("QQQ", "Nasdaq 100"), ("SPY2x", "2x S&P fund, such as SSO"), ("SPY3x", "3x S&P fund, such as UPRO"), ("QQQ2x", "2x Nasdaq 100 fund, such as QLD"), ("QQQ3x", "3x Nasdaq 100 fund, TQQQ"), ("D200_SPY2x", "2x S&P fund or T-bills, by the daily 200-day line"), ("D200_SPY3x", "3x S&P fund or T-bills, by the daily 200-day line"), ("D200_QQQ3x", "TQQQ or T-bills, by the daily 200-day line"), ("D200_SPY1x", "SPY or T-bills, by the daily 200-day line"), ("D200V_SPY2x", "2x S&P fund or T-bills, by the daily 200-day price-index line"), ("D200V_SPY3x", "3x S&P fund or T-bills, by the daily 200-day price-index line"), ("LAOER", "TQQQ and cash, Laoer's method"), ("TLT", "20+ year Treasuries"), ("EFA", "Developed markets ex-US"), ("EEM", "Emerging markets"), ("GLD", "Gold"),
                                                     ("XLB", "Materials"), ("XLE", "Energy"), ("XLF", "Financials"), ("XLI", "Industrials"), ("XLK", "Technology"), ("XLP", "Consumer staples"),
                                                     ("XLU", "Utilities"), ("XLV", "Health care"), ("XLY", "Consumer discretionary"), (CASH, "3-month Treasury bills"))}}],
               "meta": {"generated_at": NOW.replace(microsecond=0).isoformat().replace("+00:00", "Z"), "generator": "scripts/build_strategies.py",
                        "sources": ["Yahoo Finance adjusted prices (via the build cache)", "FRED TB3MS"], "method": __doc__.split("Method", 1)[1].strip()}}
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    os.replace(tmp, path)
    for r in out_rows:
        c = r["common"]
        print(f"{r['name']:28s} {c['start']}..{c['end']} cagr {c['cagr_pct']:5.1f} dd {c['max_dd_pct']:4d} sharpe {c['sharpe']} "
              f"halves {r['first_half']['cagr_pct']}/{r['second_half']['cagr_pct']} beat3y {r['beat_spy_3y_pct']} now {r['holdings']}")
    print("provisional", prov)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
