#!/usr/bin/env python3
"""Search for a long-term rating with a real edge: nine published stock-selection rules, tested point in time.
Writes data/candidates_backtest.json.

The current long-term rating's checks showed no edge on SEC history (scripts/backtest_ratings.py). Before replacing it,
nine rules from the research literature were written down with their definitions and one pass bar, before any result was
computed (the list and the bar are fixed below; nothing is re-tuned after seeing results):
  momentum      12-month return skipping the last month                (Jegadeesh & Titman 1993)
  gross_prof    gross profit / total assets                            (Novy-Marx 2013; not Financials or Real Estate)
  earn_yield    trailing net income / market value                     (Basu 1977)
  low_vol       lowest 1-year daily volatility                         (Ang et al. 2006; Blitz & van Vliet 2007)
  low_invest    lowest 1-year growth in total assets                   (Cooper, Gulen & Schill 2008)
  low_accruals  lowest (net income - operating cash flow) / assets     (Sloan 1996)
  near_high     price / 52-week high                                   (George & Hwang 2004)
  quality       average rank of GP/assets, ROA, cash flow/assets, low debt/assets, low volatility (Asness, Frazzini & Pedersen, simplified)
  combo         average rank of momentum, earnings yield and GP/assets (Asness, Moskowitz & Pedersen 2013; Novy-Marx 2013)
Each month end since 2010, stocks are ranked on each rule with only what was known that day (10-K figures once filed,
prices to that close). The top third, equal weight, is held one month and compared with all stocks the rule could score.
Pass bar ("shows an edge"): ahead in both halves (2010-2017 and 2018 on) AND a t-statistic of at least 3 over the whole
period. The bar is 3, not the usual 2, because nine rules are tried at once (Harvey, Liu & Zhu 2016).

Survivorship: the list is today's large companies; stocks that later fell out of it are missing. This tends to flatter
momentum, near-high and low-volatility rules and to understate value; a pass here is weaker evidence than it looks.
Runs weekly (skips when the last result is under 6 days old; --force to rerun). The SEC-based rules need SEC_CONTACT
(see sec_facts.py); without it only the price-based rules are tested.
"""
from __future__ import annotations

import concurrent.futures as cf
import datetime as dt
import json
import math
import statistics
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sec_facts  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".cache" / "market-data"
OUT = ROOT / "data" / "candidates_backtest.json"
SKIP_GROUPS = {"Market & sector ETFs", "Leveraged ETFs", "Crypto"}
NO_GP = {"Financials", "Real Estate"}
START = dt.date(2010, 1, 1)
SPLIT = dt.date(2018, 1, 1)
T_BAR = 3.0
RULES = ["momentum", "gross_prof", "earn_yield", "low_vol", "low_invest", "low_accruals", "near_high", "quality", "combo"]
SEC_RULES = {"gross_prof", "earn_yield", "low_invest", "low_accruals", "quality", "combo"}
NAMES = {"momentum": "12-month momentum", "gross_prof": "Gross profitability", "earn_yield": "Earnings yield (value)", "low_vol": "Low volatility",
         "low_invest": "Low asset growth", "low_accruals": "Low accruals", "near_high": "Near 52-week high", "quality": "Quality composite",
         "combo": "Momentum + value + profitability"}
FLOW = {"net_income": ["NetIncomeLoss", "ProfitLoss"], "gross_profit": ["GrossProfit"], "cost_of_revenue": ["CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold"],
        "revenue": sec_facts.FLOW["revenue"], "cfo": ["NetCashProvidedByUsedInOperatingActivities", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"]}
INSTANT = {"assets": ["Assets"], "lt_debt": ["LongTermDebtNoncurrent", "LongTermDebt"]}


def prices(sym: str) -> dict | None:
    """Daily raw and adjusted closes since 2008 with split dates, from Yahoo (cached 20 hours)."""
    p = CACHE / f"{sym}_cand.json"
    if p.exists() and time.time() - p.stat().st_mtime < 20 * 3600:
        return json.loads(p.read_text())
    p1 = int(dt.datetime(2008, 1, 1, tzinfo=dt.timezone.utc).timestamp())
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?period1={p1}&period2={int(time.time())}"
           "&interval=1d&events=div%2Csplits")
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "market-analysis/1.0"}), timeout=35) as r:
                res = json.load(r)["chart"]["result"][0]
            q, adj = res["indicators"]["quote"][0]["close"], res["indicators"]["adjclose"][0]["adjclose"]
            rows = [[dt.datetime.fromtimestamp(t, dt.timezone.utc).date().isoformat(), c, a] for t, c, a in zip(res["timestamp"], q, adj) if c and a]
            spl = [[dt.datetime.fromtimestamp(int(k), dt.timezone.utc).date().isoformat(), v["numerator"] / v["denominator"]]
                   for k, v in ((res.get("events") or {}).get("splits") or {}).items() if v.get("denominator")]
            out = {"rows": rows, "splits": spl}
            CACHE.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(out))
            return out
        except Exception:  # noqa: BLE001
            time.sleep(2 * (attempt + 1))
    return None


def _d(s: str) -> dt.date:
    return dt.date.fromisoformat(s)


def facts(cik: int) -> dict:
    """Annual 10-K items and cover-page share counts, each with the date it was filed."""
    j = sec_facts._get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json")
    if not j:
        return {}
    gaap, dei = (j.get("facts") or {}).get("us-gaap") or {}, (j.get("facts") or {}).get("dei") or {}
    out: dict[str, list] = {}

    def pick(tags, flow):
        rows = {}
        for tag in tags:
            for x in ((gaap.get(tag) or {}).get("units") or {}).get("USD", []):
                if not str(x.get("form", "")).startswith("10-K") or "end" not in x or "filed" not in x:
                    continue
                if flow and ("start" not in x or not 340 <= (_d(x["end"]) - _d(x["start"])).days <= 380):
                    continue
                rows.setdefault((_d(x["end"]), _d(x["filed"])), float(x["val"]))
        return sorted((e, v, f) for (e, f), v in rows.items())
    for k, t in FLOW.items():
        out[k] = pick(t, True)
    for k, t in INSTANT.items():
        out[k] = pick(t, False)
    sh = [(_d(x["end"]), float(x["val"]), _d(x["filed"])) for x in ((dei.get("EntityCommonStockSharesOutstanding") or {}).get("units") or {}).get("shares", [])
          if "end" in x and "filed" in x and x.get("val")]
    out["shares"] = sorted(sh)
    return out


def known(series, when, n=1, near=None):
    """Latest n fiscal-year values first filed on or before `when` (newest first)."""
    v = sec_facts.known_at(series, when, n)
    if near is not None:
        v = [x for x in v if abs((x[0] - near).days) < 40]
    return v


def pct_ranks(vals: dict[str, float]) -> dict[str, float]:
    ks = sorted(vals, key=lambda k: vals[k])
    n = len(ks)
    return {k: (i + 0.5) / n for i, k in enumerate(ks)} if n else {}


def t_of(x: list[float]) -> float | None:
    return round(statistics.mean(x) / statistics.stdev(x) * math.sqrt(len(x)), 2) if len(x) > 2 and statistics.stdev(x) > 0 else None


def main() -> int:
    if OUT.exists() and "--force" not in sys.argv:
        try:
            age = (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(json.loads(OUT.read_text())["meta"]["generated_at"].replace("Z", "+00:00"))).days
            if age < 6:
                print(f"candidates backtest: built {age} days ago; skipping")
                return 0
        except Exception:  # noqa: BLE001
            pass
    uni = [u for u in json.loads((ROOT / "config/universe.json").read_text())["symbols"] if u["group"] not in SKIP_GROUPS and u.get("research", True)]
    group = {u["symbol"]: u["group"] for u in uni}
    with cf.ThreadPoolExecutor(4) as ex:
        px = dict(zip([u["symbol"] for u in uni], ex.map(prices, [u["symbol"] for u in uni])))
    px = {s: v for s, v in px.items() if v and len(v["rows"]) > 300}
    use_sec = sec_facts.enabled()
    fa: dict[str, dict] = {}
    if use_sec:
        cik = sec_facts.ciks()
        for s in px:
            if s in cik:
                f = facts(cik[s])
                if f.get("assets"):
                    fa[s] = f
    if len(px) < 50:
        print("candidates backtest: not enough price history; skipping")
        return 0
    rules = [r for r in RULES if use_sec or r not in SEC_RULES]
    # per stock arrays
    days = {s: [_d(r[0]) for r in v["rows"]] for s, v in px.items()}
    raw = {s: [r[1] for r in v["rows"]] for s, v in px.items()}
    adj = {s: [r[2] for r in v["rows"]] for s, v in px.items()}
    splits = {s: [(_d(a), b) for a, b in v["splits"]] for s, v in px.items()}
    spy = prices("SPY")
    sd = [_d(r[0]) for r in spy["rows"]] if spy else sorted({d for v in days.values() for d in v})
    ends = [d for i, d in enumerate(sd) if d >= START and (i + 1 == len(sd) or sd[i + 1].month != d.month)]

    def idx(s, d):
        a = days[s]
        lo, hi = 0, len(a) - 1
        if not a or a[0] > d:
            return None
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if a[mid] <= d:
                lo = mid
            else:
                hi = mid - 1
        return lo if (d - a[lo]).days <= 6 else None

    def score_at(d0: dt.date, d1: dt.date | None):
        """Each rule's score per stock with what was known at d0; forward 1- and 12-month returns when d1 is given."""
        score: dict[str, dict[str, float]] = {r: {} for r in rules}
        fwd: dict[str, float] = {}
        fwd12: dict[str, float] = {}
        vol: dict[str, float] = {}
        q: dict[str, dict] = {}
        for s in px:
            i0 = idx(s, d0)
            i1 = idx(s, d1) if d1 else None
            if i0 is None or i0 < 252 or (d1 and i1 is None):
                continue
            a = adj[s]
            if d1:
                fwd[s] = a[i1] / a[i0] - 1
                if i0 + 252 < len(a):
                    fwd12[s] = a[i0 + 252] / a[i0] - 1
            lr = [math.log(a[k] / a[k - 1]) for k in range(i0 - 251, i0 + 1)]
            vol[s] = statistics.pstdev(lr)
            score["momentum"][s] = a[i0 - 21] / a[i0 - 252] - 1
            score["low_vol"][s] = -vol[s]
            score["near_high"][s] = a[i0] / max(a[i0 - 251:i0 + 1])
            f = fa.get(s)
            if not f:
                continue
            ni = known(f["net_income"], d0)
            if not ni or (d0 - ni[0][0]).days > 550:
                continue
            end = ni[0][0]
            at = known(f["assets"], d0, 2)
            at0 = at[0][1] if at and abs((at[0][0] - end).days) < 40 else None
            at1 = at[1][1] if len(at) > 1 and abs((at[1][0] - end).days) > 300 else None
            gp = known(f["gross_profit"], d0, 1, end)
            if not gp:
                rv, cr = known(f["revenue"], d0, 1, end), known(f["cost_of_revenue"], d0, 1, end)
                gp = [(end, rv[0][1] - cr[0][1])] if rv and cr else []
            cfo = known(f["cfo"], d0, 1, end)
            ltd = known(f["lt_debt"], d0, 1, end)
            n_i = ni[0][1]
            if at0:
                if gp and group[s] not in NO_GP:
                    score["gross_prof"][s] = gp[0][1] / at0
                if at1:
                    score["low_invest"][s] = -(at0 / at1 - 1)
                if cfo:
                    score["low_accruals"][s] = -((n_i - cfo[0][1]) / at0)
            # market value: latest cover-page share count filed by d0, carried through every split since its date,
            # because Yahoo's close is already adjusted for all later splits (fixed 2026-11-29; before, shares were
            # only carried to d0, which understated market value before a split and overstated earnings yield)
            sh = [(e, v) for e, v, fl in f.get("shares", []) if fl <= d0]
            if sh:
                e, n = max(sh)
                n *= math.prod(r for dd, r in splits[s] if e < dd)
                mv = raw[s][i0] * n
                if mv > 0:
                    score["earn_yield"][s] = n_i / mv
            if at0:
                parts = {"roa": n_i / at0, "lev": -((ltd[0][1] if ltd else 0.0) / at0)}
                if cfo:
                    parts["cfoa"] = cfo[0][1] / at0
                if s in score["gross_prof"]:
                    parts["gpa"] = score["gross_prof"][s]
                q[s] = parts
        if "quality" in rules:
            rk = {k: pct_ranks({s: p[k] for s, p in q.items() if k in p}) for k in ("roa", "lev", "cfoa", "gpa")}
            rv = pct_ranks({s: -vol[s] for s in q if s in vol})
            for s in q:
                parts = [rk[k][s] for k in rk if s in rk[k]] + ([rv[s]] if s in rv else [])
                if len(parts) >= 4:
                    score["quality"][s] = statistics.mean(parts)
        if "combo" in rules:
            rm, re_, rg = pct_ranks(score["momentum"]), pct_ranks(score["earn_yield"]), pct_ranks(score["gross_prof"])
            for s in rm:
                parts = [x[s] for x in (rm, re_, rg) if s in x]
                if len(parts) >= 2 and s in re_:
                    score["combo"][s] = statistics.mean(parts)
        return score, fwd, fwd12

    def top_third(sc: dict[str, float]) -> tuple[list[str], list[str], list[str]]:
        order = sorted(sc, key=lambda s: sc[s], reverse=True)
        k = len(order) // 3
        return order, order[:k], order[-k:]

    gaps = {r: [] for r in rules}
    spreads = {r: [] for r in rules}
    counts = {r: [] for r in rules}
    # robustness, reported (not used to pick): within-sector top third, without financials and property, a 12-month hold
    rob = {r: {"sector": [], "ex_fin": [], "hold12": []} for r in rules}
    for d0, d1 in zip(ends, ends[1:]):
        score, fwd, fwd12 = score_at(d0, d1)
        if len(fwd) < 50:
            continue
        for r in rules:
            sc = {s: v for s, v in score[r].items() if s in fwd}
            if len(sc) < 40:
                continue
            order, top, bot = top_third(sc)
            base = statistics.mean(fwd[s] for s in order)
            gaps[r].append((d1, statistics.mean(fwd[s] for s in top) - base))
            spreads[r].append(statistics.mean(fwd[s] for s in top) - statistics.mean(fwd[s] for s in bot))
            counts[r].append(len(order))
            picks = []
            for g in {group[s] for s in order}:
                gs = {s: sc[s] for s in order if group[s] == g}
                if len(gs) >= 6:
                    picks += top_third(gs)[1]
            if picks:
                rob[r]["sector"].append((d1, statistics.mean(fwd[s] for s in picks) - base))
            xf = {s: v for s, v in sc.items() if group[s] not in NO_GP}
            if len(xf) >= 30:
                o2, t2, _ = top_third(xf)
                rob[r]["ex_fin"].append((d1, statistics.mean(fwd[s] for s in t2) - statistics.mean(fwd[s] for s in o2)))
            o12 = [s for s in order if s in fwd12]
            if len(o12) >= 40:
                o3, t3, _ = top_third({s: sc[s] for s in o12})
                rob[r]["hold12"].append((d1, statistics.mean(fwd12[s] for s in t3) - statistics.mean(fwd12[s] for s in o3)))
    out = {}
    for r in rules:
        rows = gaps[r]
        if not rows:
            continue
        g = [x for _, x in rows]
        h1, h2 = [x for d, x in rows if d < SPLIT], [x for d, x in rows if d >= SPLIT]
        ann = lambda x: round(statistics.mean(x) * 12 * 100, 2) if x else None  # noqa: E731
        t = t_of(g)
        out[r] = {"name": NAMES[r], "months": len(g), "from": rows[0][0].isoformat(), "avg_stocks": round(statistics.mean(counts[r])),
                  "gap_pct": ann(g), "t_stat": t, "first_half_gap_pct": ann(h1), "second_half_gap_pct": ann(h2),
                  "top_minus_bottom_pct": ann(spreads[r]), "top_minus_bottom_t": t_of(spreads[r]),
                  "ahead_months_pct": round(sum(x > 0 for x in g) / len(g) * 100),
                  "works": bool(h1 and h2 and statistics.mean(h1) > 0 and statistics.mean(h2) > 0 and t is not None and t >= T_BAR)}
        yrs: dict[int, list[float]] = {}
        for d, x in rows:
            yrs.setdefault(d.year, []).append(x)
        out[r]["years"] = {str(y): round((math.prod(1 + v for v in xs) - 1) * 100, 1) for y, xs in sorted(yrs.items())}
        rb = rob[r]
        out[r]["robust"] = {
            "within_sector_gap_pct": ann([x for _, x in rb["sector"]]), "within_sector_t": t_of([x for _, x in rb["sector"]]),
            "ex_financials_gap_pct": ann([x for _, x in rb["ex_fin"]]), "ex_financials_t": t_of([x for _, x in rb["ex_fin"]]),
            # 12-month holds start every month, so they overlap; the t-statistic is divided by sqrt(12) to allow for that
            "hold_12m_gap_pct": round(statistics.mean([x for _, x in rb["hold12"]]) * 100, 2) if rb["hold12"] else None,
            "hold_12m_t": round(t_of([x for _, x in rb["hold12"]]) / math.sqrt(12), 2) if len(rb["hold12"]) > 2 and t_of([x for _, x in rb["hold12"]]) is not None else None}
    # today's standing on every rule that passed, for the page's rating
    current = {}
    today = sd[-1]
    score, _, _ = score_at(today, None)
    for r, v in out.items():
        if not v["works"]:
            continue
        sc = score[r]
        if len(sc) < 40:
            continue
        order, top, bot = top_third(sc)
        n = len(order)
        current[r] = {"asof": today.isoformat(), "scored": n,
                      "stocks": {s: {"rank": i + 1, "third": 1 if i < n // 3 else 3 if i >= n - n // 3 else 2, "value": round(sc[s], 4)} for i, s in enumerate(order)}}
    payload = {"rows": [{"rules": out, "current": current}], "meta": {
        "generated_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("Z", "").replace("+00:00", "Z"),
        "generator": "scripts/backtest_candidates.py", "stocks": len(px), "sec_stocks": len(fa), "sec_used": use_sec, "split": SPLIT.isoformat(),
        "rule": f"ahead of all scored stocks in both halves and t >= {T_BAR:g} over the whole period (nine rules tried at once)",
        "untested": [NAMES[r] for r in RULES if r not in rules], "method": __doc__.split("\n", 2)[2].strip()}}
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, separators=(",", ":"), allow_nan=False))
    tmp.replace(OUT)
    print("candidates backtest:", "; ".join(f"{r} {v['gap_pct']:+} pts t {v['t_stat']} ({v['first_half_gap_pct']:+}/{v['second_half_gap_pct']:+}){' PASS' if v['works'] else ''} robust {v['robust']}"
                                           for r, v in out.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
