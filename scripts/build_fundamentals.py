#!/usr/bin/env python3
"""Business trends, valuation against each stock's own history and against its sector, from SEC filings and prices.
Writes data/fund/<SYMBOL>.json (one per stock, loaded when that stock is shown) and data/fund/index.json (every stock's
latest figures, for the peer table and the test result).

Needs SEC_CONTACT (see sec_facts.py); without it, or when the last run is under 6 days old (filings change quarterly),
it skips and leaves the files as they are. --force reruns.

Quarterly figures: revenue (the largest of the revenue lines a company tags, so a sub-total is not taken for the
total), gross profit, operating income (where none is tagged: revenue minus total costs and expenses, or else pre-tax income plus
interest expense), net income, operating cash flow, capital spending,
depreciation & amortization (10-Q and 10-K XBRL; second, third and fourth quarters are worked out from year-to-date
totals where a company reports only those), debt, cash, equity and shares. Trend charts use each quarter's latest
filed value (restatements included).

Valuation history, month by month since 2012, point in time: only figures already filed by that month, the price that
day times the shares on the latest cover page; both are put on today's share basis (Yahoo's prices are already
adjusted for later splits, so share counts are carried through every split since their date).
Market value, EV = market value + debt - cash. P/E = market value / last-four-quarters net income (only when positive);
P/S; EV/EBIT (operating income, positive only; planned as EV/EBITDA, but depreciation is missing from many companies'
quarterly filings, so operating income alone is used); free-cash-flow yield = (operating cash flow - capital spending)
/ market value; P/B for banks and property firms, where EV is not meaningful.

"Cheap against its own history" (test written down before running; a 10th rule after the 9 in the candidates test, so
the same bar): each month, a stock's EV/sales and EV/EBIT (P/B and P/E for banks and insurers, which report no
operating income) are ranked against that stock's own previous 60 months (at least 36 needed); the score is the
average of the two percentiles. Two corrections after the first run, before its result could be trusted: share
counts were not carried through later splits (which made pre-split stocks look far cheaper than they were), and
card networks, exchanges and asset managers were valued like banks; a third, after the second run (-1.5% a year,
t -0.8): EV/EBIT replaced EV/EBITDA, and a few share-count and quarter-length errors were fixed. Earlier results are
superseded; because the metric changed after results were seen, treat this test with extra suspicion.
The cheapest third against their own history versus all scored stocks, next month's return (dividends included),
from 2015. Counts only if ahead in both halves (split 2021-01-01) and t >= 3 on monthly differences. Also shown
within sectors. Same caveats as the other tests: today's company list (survivorship), not investment advice.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sec_facts  # noqa: E402
from backtest_candidates import prices, SKIP_GROUPS  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "data" / "fund"
INDEX = OUT_DIR / "index.json"
BANKLIKE = {"Financials", "Real Estate"}
START_VAL = dt.date(2012, 1, 1)
START_TEST = dt.date(2015, 1, 1)
SPLIT = dt.date(2021, 1, 1)
FAR = dt.date(2100, 1, 1)
PREDECESSOR = {"XOM": 34088}  # Exxon Mobil Corp, before the 2026 holding-company reorganisation
CLASS_A_EQUIV = {"BRK-B": 1500}  # one Berkshire class A share = 1,500 class B
PRETAX = ["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
          "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"]
T_BAR = 3.0

FLOW = {"revenue": sec_facts.FLOW["revenue"] + ["RevenuesNetOfInterestExpense", "InterestAndDividendIncomeOperating"],
        "gross_profit": ["GrossProfit"], "cost_of_revenue": sec_facts.FLOW["cost_of_revenue"],
        "op_income": ["OperatingIncomeLoss"], "net_income": ["NetIncomeLoss", "ProfitLoss", "NetIncomeLossAvailableToCommonStockholdersBasic"],
        "cfo": ["NetCashProvidedByUsedInOperatingActivities", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"],
        "capex": ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets", "PaymentsForCapitalImprovements"],
        "da": ["DepreciationDepletionAndAmortization", "DepreciationAmortizationAndOther", "DepreciationAmortizationAndAccretionNet", "DepreciationAndAmortization", "Depreciation"]}
INSTANT = {"cash": ["CashAndCashEquivalentsAtCarryingValue", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"],
           "debt_nc": ["LongTermDebtNoncurrent"], "debt_cur": ["LongTermDebtCurrent", "DebtCurrent"], "debt_all": ["LongTermDebt"],
           "st_borrow": ["ShortTermBorrowings", "CommercialPaper"], "equity": ["StockholdersEquity"]}



def implausible_shares(summary: dict) -> str | None:
    """The same bound validate_extra.check_fund enforces; returns why a stock's share count is impossible, else None."""
    if not summary.get("price"):
        return None
    shares = summary["mcap_b"] * 1e9 / summary["price"]
    return None if 2e5 < shares < 3e10 else f"implies {shares:,.0f} shares"


def billions(v: float) -> float:
    """Dollars to billions at 4 places. At 1 place a $20M company (AIFC, Dec 2026) saved as 0.0, implied zero shares and
    failed validation, which froze the whole business-figures file from Dec 11 to Dec 17."""
    return round(v / 1e9, 4)

def _d(s: str) -> dt.date:
    return dt.date.fromisoformat(s)


def safe(sym: str) -> str:
    return "".join(c if c.isalnum() or c == "-" else "_" for c in sym)


class Facts:
    """Every USD fact for the tags of one item: {(start or None, end): [(filed, value), ...]} (all filings kept)."""

    def __init__(self, gaap: dict, tags: list[str], flow: bool, largest: bool = False, unit: str = "USD"):
        self.m: dict[tuple, list[tuple[dt.date, float]]] = {}
        for tag in tags:  # earlier tags win for a period already seen (or, with largest, the biggest total wins)
            seen = set()
            for x in ((gaap.get(tag) or {}).get("units") or {}).get(unit, []):
                if "end" not in x or "filed" not in x or not str(x.get("form", "")).startswith(("10-K", "10-Q")):
                    continue
                if flow and "start" not in x:
                    continue
                k = (_d(x["start"]) if flow else None, _d(x["end"]))
                if k in self.m and k not in seen:
                    if not (largest and float(x["val"]) > self.m[k][-1][1]):
                        continue
                    del self.m[k]
                seen.add(k)
                self.m.setdefault(k, []).append((_d(x["filed"]), float(x["val"])))
        for k in self.m:
            self.m[k].sort()

    def first(self, k):
        return self.m[k][0] if k in self.m else None

    def last(self, k):
        return self.m[k][-1] if k in self.m else None


def quarters(f: Facts, direct_only: bool = False) -> dict[dt.date, tuple[float, float, dt.date]]:
    """Quarter end -> (latest value, first-filed value, date first known)."""
    out: dict[dt.date, tuple[float, float, dt.date]] = {}
    by_start: dict[dt.date, list[dt.date]] = {}
    for (s, e) in f.m:
        by_start.setdefault(s, []).append(e)
    for (s, e) in f.m:
        n = (e - s).days
        if 80 <= n <= 100:
            fl, fv = f.first((s, e)); _, lv = f.last((s, e))
            out.setdefault(e, (lv, fv, fl))
    for s, ends in ([] if direct_only else by_start.items()):
        ends = sorted(ends)
        for e in ends:
            if e in out or (e - s).days < 150:  # from six months (24-week halves included)
                continue
            prev = [e2 for e2 in ends if 80 <= (e - e2).days <= 120 and (e2 - s).days >= 80]  # 16-week fourth quarters (Costco)
            if not prev:
                continue
            e2 = prev[-1]
            a1, b1 = f.first((s, e)), f.first((s, e2))
            out[e] = (f.last((s, e))[1] - f.last((s, e2))[1], a1[1] - b1[1], max(a1[0], b1[0]))
    # merge ends a few days apart (52/53-week years)
    res: dict[dt.date, tuple[float, float, dt.date]] = {}
    for e in sorted(out):
        if res and (e - max(res)).days < 20:
            continue
        res[e] = out[e]
    return res


def instants(f: Facts) -> dict[dt.date, tuple[float, float, dt.date]]:
    return {e: (f.last((None, e))[1], f.first((None, e))[1], f.first((None, e))[0]) for (_, e) in f.m}


def ttm(q: dict, end: dt.date, which: int, known_by: dt.date | None = None):
    """Sum of the four quarters ending at `end` (consecutive), using value index `which` (0 latest, 1 first-filed)."""
    ends = sorted(e for e in q if e <= end)[-4:]
    if len(ends) < 4 or ends[-1] != end or (ends[-1] - ends[0]).days > 300:
        return None
    if known_by and any(q[e][2] > known_by for e in ends):
        return None
    return sum(q[e][which] for e in ends)


def at(inst: dict, when: dt.date, which: int = 1, known_by: dt.date | None = None):
    ks = [e for e in inst if e <= when and (known_by is None or inst[e][2] <= known_by)]
    return inst[max(ks)][which] if ks else None


def pctile(hist: list[float], v: float) -> float:
    return sum(h < v for h in hist) / len(hist) * 100


def one(s: str, grp: str, u: dict, cik: dict):
    """Build one stock's files; returns (summary, (group, monthly valuations), monthly returns) or None."""
    j = sec_facts._get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik[s]:010d}.json")
    if j and s in PREDECESSOR:  # a new holding company: add the old company's filings (its history)
        old = sec_facts._get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{PREDECESSOR[s]:010d}.json")
        if old:
            for ns in ("us-gaap", "dei"):
                a, b = j.setdefault("facts", {}).setdefault(ns, {}), (old.get("facts") or {}).get(ns) or {}
                for t, v in b.items():
                    for un, rows in (v.get("units") or {}).items():
                        a.setdefault(t, {}).setdefault("units", {}).setdefault(un, []).extend(rows)
    px = prices(s)
    if not j or not px or len(px["rows"]) < 500:
        return None
    gaap, dei = (j.get("facts") or {}).get("us-gaap") or {}, (j.get("facts") or {}).get("dei") or {}
    Q = {k: quarters(Facts(gaap, t, True, largest=(k == "revenue"))) for k, t in FLOW.items()}
    I = {k: instants(Facts(gaap, t, False)) for k, t in INSTANT.items()}
    if "gross_profit" in Q and not Q["gross_profit"] and Q["cost_of_revenue"]:
        Q["gross_profit"] = {e: (Q["revenue"][e][0] - c[0], Q["revenue"][e][1] - c[1], max(Q["revenue"][e][2], c[2]))
                             for e, c in Q["cost_of_revenue"].items() if e in Q["revenue"]}
    if len(Q["revenue"]) < 8 and len(Q["net_income"]) < 8:
        return None
    # shares on cover pages (summed across lines filed together), and diluted weighted shares as a check
    cov: dict[tuple, float] = {}
    for x in ((dei.get("EntityCommonStockSharesOutstanding") or {}).get("units") or {}).get("shares", []):
        if "end" in x and "filed" in x and x.get("val"):
            k = (_d(x["end"]), _d(x["filed"]), x.get("accn"))
            cov[k] = cov.get(k, 0.0) + float(x["val"])
    shares = sorted((e, v, fl) for (e, fl, _), v in cov.items())
    dil = quarters(Facts(gaap, ["WeightedAverageNumberOfDilutedSharesOutstanding"], True, unit="shares"), direct_only=True)
    if not dil:  # no share count tagged (several share classes): net income / diluted earnings per share
        eps = quarters(Facts(gaap, ["EarningsPerShareDiluted"], True, unit="USD/shares"), direct_only=True)
        dil = {e: (n[0] / eps[e][0], n[1] / eps[e][1], max(n[2], eps[e][2])) for e, n in Q["net_income"].items()
               if e in eps and abs(eps[e][0]) > 0.05 and abs(eps[e][1]) > 0.05 and n[0] / eps[e][0] > 0 and n[1] / eps[e][1] > 0}
    if not dil:  # still none (earnings per share tagged only by class): dividends paid / dividend per share
        dps = quarters(Facts(gaap, ["CommonStockDividendsPerShareCashPaid", "CommonStockDividendsPerShareDeclared"], True, unit="USD/shares"))
        paid = quarters(Facts(gaap, ["PaymentsOfDividendsCommonStock", "PaymentsOfDividends"], True))
        dil = {e: (p[0] / dps[e][0], p[1] / dps[e][1], max(p[2], dps[e][2])) for e, p in paid.items()
               if e in dps and dps[e][0] > 0.01 and dps[e][1] > 0.01 and p[0] > 0 and p[1] > 0}
    dil = {e: tuple(x * 1e6 if i < 2 and x < 1e5 and s not in CLASS_A_EQUIV else x for i, x in enumerate(v)) for e, v in dil.items()}  # tagged in millions by mistake
    if s in CLASS_A_EQUIV:  # counts reported in class A equivalents; the ticker is a class B share
        shares = []
        dil = {e: (v[0] * CLASS_A_EQUIV[s], v[1] * CLASS_A_EQUIV[s], v[2]) for e, v in dil.items()}
    splits = sorted((_d(d), r) for d, r in px.get("splits", []))
    raw = {_d(r[0]): r[1] for r in px["rows"]}
    adj = {_d(r[0]): r[2] for r in px["rows"]}
    days = sorted(raw)

    def split_factor(a: dt.date, b: dt.date) -> float:
        f = 1.0
        for d, r in splits:
            if a < d <= b:
                f *= r
        return f

    def shares_at(when: dt.date) -> float | None:
        c = [(e, v) for e, v, fl in shares if fl <= when and e <= when and (when - e).days < 550]
        v = None
        if c:
            e, v = max(c)
            v *= split_factor(e, FAR)
        d = [(e, x) for e, x in dil.items() if x[2] <= when and (when - e).days < 550]
        if d:
            e2, x2 = max(d)
            w = x2[1] * split_factor(x2[2], FAR)
            if w > 1e6 and (v is None or v / w < 0.6):  # cover page missing or listing only one share class
                v = w
        return v

    # banks, insurers and similar: no operating income line, so EV and free cash flow mean little; card networks,
    # exchanges and asset managers in Financials report operating income and are valued like other companies
    bank = grp in BANKLIKE and len(Q["op_income"]) < 8
    ce = quarters(Facts(gaap, ["CostsAndExpenses"], True))
    for e, c in ce.items():
        if e not in Q["op_income"] and e in Q["revenue"] and not bank:
            r_ = Q["revenue"][e]
            Q["op_income"][e] = (r_[0] - c[0], r_[1] - c[1], max(r_[2], c[2]))
    if not bank:  # still missing: EBIT = pre-tax income + interest expense
        pt = quarters(Facts(gaap, PRETAX, True, largest=True))
        ie = quarters(Facts(gaap, ["InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt"], True))
        for e, x in pt.items():
            if e not in Q["op_income"]:
                i_ = ie.get(e, (0.0, 0.0, x[2]))
                Q["op_income"][e] = (x[0] + i_[0], x[1] + i_[1], max(x[2], i_[2]))
    # month-end valuation history, point in time (first-filed values only)
    mends = [d for i, d in enumerate(days) if d >= START_VAL and (i + 1 == len(days) or days[i + 1].month != d.month)]
    vals = []
    for m in mends:
        qe = [e for e in Q["revenue"] if Q["revenue"][e][2] <= m] or [e for e in Q["net_income"] if Q["net_income"][e][2] <= m]
        if not qe:
            continue
        e = max(qe)
        sh = shares_at(m)
        if not sh:
            continue
        mcap = raw[m] * sh
        rev, ni, op, da = (ttm(Q[k], e, 1, m) for k in ("revenue", "net_income", "op_income", "da"))
        cfo, cap = ttm(Q["cfo"], e, 1, m), ttm(Q["capex"], e, 1, m)
        cash = at(I["cash"], m, 1, m) or 0.0
        dnc = at(I["debt_nc"], m, 1, m)
        debt = (dnc + (at(I["debt_cur"], m, 1, m) or 0.0)) if dnc is not None else (at(I["debt_all"], m, 1, m) or 0.0)
        debt += at(I["st_borrow"], m, 1, m) or 0.0
        ev = mcap + debt - cash
        eq = at(I["equity"], m, 1, m)
        row = {"m": m, "price": raw[m], "mcap": mcap, "ev": ev,
               "pe": mcap / ni if ni and ni > 0 else None, "ps": mcap / rev if rev and rev > 0 else None,
               "ev_sales": ev / rev if rev and rev > 0 and not bank else None,
               "ev_ebit": ev / op if op and op > 0 and not bank else None,
               "fcf_yield": (cfo - (cap or 0.0)) / mcap * 100 if cfo is not None and not bank else None,
               "pb": mcap / eq if eq and eq > 0 else None}
        vals.append(row)
    if len(vals) < 24:
        return None
    # quarterly trends (latest-filed values) for the last 10 years
    qends = sorted(Q["revenue"] or Q["net_income"])[-40:]
    qrows = []
    for e in qends:
        g = lambda k: Q[k][e][0] if e in Q[k] else None  # noqa: E731
        cash, dnc = at(I["cash"], e, 0), at(I["debt_nc"], e, 0)
        debt = (dnc + (at(I["debt_cur"], e, 0) or 0.0)) if dnc is not None else at(I["debt_all"], e, 0)
        if debt is not None:
            debt += at(I["st_borrow"], e, 0) or 0.0
        d = [x for x in dil if abs((x - e).days) < 20]
        qrows.append([e.isoformat(), g("revenue"), g("gross_profit"), g("op_income"), g("net_income"), g("cfo"), g("capex"),
                      dil[d[0]][1] * split_factor(dil[d[0]][2], FAR) if d else None, debt, cash])
    last = vals[-1]
    hist5 = vals[-61:-1]
    keys = ["pe", "ps", "ev_sales", "ev_ebit", "fcf_yield", "pb"]
    hist = {}
    for k in keys:
        h = [v[k] for v in vals if v[k] is not None]
        if len(h) >= 24 and last[k] is not None:
            hs = sorted(h)
            hist[k] = {"now": round(last[k], 2), "min": round(hs[0], 2), "p25": round(hs[len(hs) // 4], 2), "median": round(statistics.median(hs), 2),
                       "p75": round(hs[3 * len(hs) // 4], 2), "max": round(hs[-1], 2), "pctile": round(pctile(h, last[k])), "months": len(h),
                       "from": next(v["m"] for v in vals if v[k] is not None).isoformat()}
    e_last = max(Q["revenue"]) if Q["revenue"] else max(Q["net_income"])
    r_now, r_prev = ttm(Q["revenue"], e_last, 0), None
    pe = [e for e in Q["revenue"] if 350 <= (e_last - e).days <= 380]
    if pe:
        r_prev = ttm(Q["revenue"], pe[0], 0)
    op_now, ni_now, cfo_now, cap_now = (ttm(Q[k], e_last, 0) for k in ("op_income", "net_income", "cfo", "capex"))
    summary = {"group": grp, "name": u.get("name"), "quarter": e_last.isoformat(), "price_at": last["m"].isoformat(), "price": round(last["price"], 2),
               "mcap_b": billions(last["mcap"]), "ev_b": billions(last["ev"]),
               "rev_ttm_b": round(r_now / 1e9, 2) if r_now else None,
               "rev_growth_pct": round((r_now / r_prev - 1) * 100, 1) if r_now and r_prev and r_prev > 0 else None,
               "op_margin_pct": round(op_now / r_now * 100, 1) if op_now is not None and r_now else None,
               "net_margin_pct": round(ni_now / r_now * 100, 1) if ni_now is not None and r_now else None,
               "fcf_margin_pct": round((cfo_now - (cap_now or 0)) / r_now * 100, 1) if cfo_now is not None and r_now and not bank else None,
               "valuation": {k: {"now": v["now"], "pctile": v["pctile"], "median": v["median"]} for k, v in hist.items()}, "bank": bank}
    doc = {"symbol": s, "summary": summary, "history": hist,
           "qcols": ["end", "revenue", "gross_profit", "op_income", "net_income", "cfo", "capex", "diluted_shares", "debt", "cash"], "quarters": qrows,
           "vcols": ["month", "price", "pe", "ps", "ev_sales", "ev_ebit", "fcf_yield", "pb"],
           "valuation": [[v["m"].isoformat(), round(v["price"], 2)] + [round(v[k], 3) if v[k] is not None else None for k in keys] for v in vals]}
    (OUT_DIR / f"{safe(s)}.json").write_text(json.dumps(doc, separators=(",", ":"), allow_nan=False))
    # inputs for the test
    mv = (grp, {v["m"]: v for v in vals})
    mret = {}
    mds = [d for i, d in enumerate(days) if i + 1 == len(days) or days[i + 1].month != d.month]
    for a, b in zip(mds, mds[1:]):
        mret[a] = adj[b] / adj[a] - 1
    return summary, mv, mret

def main() -> int:
    if not sec_facts.enabled():
        print("fundamentals: no SEC_CONTACT; skipping")
        return 0
    if INDEX.exists() and "--force" not in sys.argv:
        try:
            g = json.loads(INDEX.read_text())["meta"]["generated_at"]
            if (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(g.replace("Z", "+00:00"))).days < 6:
                print("fundamentals: last run under 6 days old; skipping (use --force)")
                return 0
        except (OSError, ValueError, KeyError):
            pass
    uni = [u for u in json.loads((ROOT / "config/universe.json").read_text())["symbols"] if u["group"] not in SKIP_GROUPS]
    cik = sec_facts.ciks()
    if len(cik) < 1000:
        print("fundamentals: SEC ticker list unavailable; skipping")
        return 0
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    index, monthly_val, monthly_ret, banks, dropped = {}, {}, {}, {}, {}
    for u in uni:
        s, grp = u["symbol"], u["group"]
        if s not in cik:
            continue
        try:
            built = one(s, grp, u, cik)
        except Exception as ex:  # noqa: BLE001
            print(f"fundamentals: {s} failed: {type(ex).__name__}: {ex}")
            continue
        if built:
            bad = implausible_shares(built[0])
            if bad:  # one broken SEC share count must not freeze every other stock's figures (LOAR, Dec 2026)
                print(f"fundamentals: {s} dropped: {bad}")
                dropped[s] = bad
                continue
            index[s], monthly_val[s], monthly_ret[s] = built
            banks[s] = built[0]["bank"]

    if len(index) < 80:
        print(f"fundamentals: only {len(index)} stocks built; keeping the previous files")
        return 0

    # ---- the test: cheap against its own history ----
    months = sorted({m for _, (_, v) in monthly_val.items() for m in v if m >= START_TEST})
    diffs, within = [], []
    for m in months:
        sc = {}
        for s, (grp, v) in monthly_val.items():
            if m not in v or m not in monthly_ret[s]:
                continue
            past = [x for d, x in v.items() if d < m][-60:]
            if len(past) < 36:
                continue
            ks = ("pb", "pe") if banks.get(s) else ("ev_sales", "ev_ebit")
            ps = [pctile([p[k] for p in past if p[k] is not None], v[m][k]) for k in ks
                  if v[m][k] is not None and sum(p[k] is not None for p in past) >= 36]
            if ps:
                sc[s] = statistics.fmean(ps)
        if len(sc) < 60:
            continue
        ranked = sorted(sc, key=lambda s: sc[s])
        top = ranked[: len(ranked) // 3]
        allr = statistics.fmean(monthly_ret[s][m] for s in sc)
        diffs.append((m, statistics.fmean(monthly_ret[s][m] for s in top) - allr))
        # within sectors: cheapest third of each sector against that sector
        gd = []
        for grp in {monthly_val[s][0] for s in sc}:
            g = sorted((s for s in sc if monthly_val[s][0] == grp), key=lambda s: sc[s])
            if len(g) >= 6:
                gd.append(statistics.fmean(monthly_ret[s][m] for s in g[: len(g) // 3]) - statistics.fmean(monthly_ret[s][m] for s in g))
        if gd:
            within.append(statistics.fmean(gd))

    def t_of(x):
        return round(statistics.mean(x) / statistics.stdev(x) * math.sqrt(len(x)), 2) if len(x) > 2 and statistics.stdev(x) > 0 else None
    x = [d for _, d in diffs]
    h1 = [d for m, d in diffs if m < SPLIT]
    h2 = [d for m, d in diffs if m >= SPLIT]
    yearly: dict[int, list[float]] = {}
    for m, d in diffs:
        yearly.setdefault(m.year, []).append(d)
    test = {"name": "Cheap against its own history", "months": len(x),
            "excess_pct_yr": round(statistics.fmean(x) * 1200, 2) if x else None, "t_stat": t_of(x),
            "first_half_pct_yr": round(statistics.fmean(h1) * 1200, 2) if h1 else None, "second_half_pct_yr": round(statistics.fmean(h2) * 1200, 2) if h2 else None,
            "within_sector_pct_yr": round(statistics.fmean(within) * 1200, 2) if within else None, "within_sector_t": t_of(within),
            "years_ahead": sum(sum(v) > 0 for v in yearly.values()), "years": len(yearly),
            "passed": bool(h1 and h2 and statistics.fmean(h1) > 0 and statistics.fmean(h2) > 0 and (t_of(x) or 0) >= T_BAR)}
    # stale per-stock files
    keep = {f"{safe(s)}.json" for s in index} | {"index.json"}
    for p in OUT_DIR.glob("*.json"):
        if p.name not in keep:
            p.unlink()
    payload = {"rows": [{"stocks": index, "test": test, "split": SPLIT.isoformat(), "start": START_TEST.isoformat()}],
               "meta": {"generated_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
                        "generator": "scripts/build_fundamentals.py", "dropped": dropped, "method": __doc__.split("\n", 2)[2].strip()}}
    tmp = INDEX.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, separators=(",", ":"), allow_nan=False))
    tmp.replace(INDEX)
    print(f"fundamentals: {len(index)} stocks; test {test}")
    for s in ("AAPL", "MSFT", "NVDA", "GOOGL", "AMZN", "META", "JPM", "XOM", "BRK-B", "COST"):
        if s in index:
            v = index[s]
            print(s, v["mcap_b"], "B; rev", v["rev_ttm_b"], "growth", v["rev_growth_pct"], "op", v["op_margin_pct"], "fcf", v["fcf_margin_pct"],
                  {k: (x["now"], x["pctile"]) for k, x in v["valuation"].items()})
    return 0


if __name__ == "__main__":
    t0 = time.time()
    rc = main()
    print(f"fundamentals: {time.time() - t0:.0f}s")
    sys.exit(rc)
