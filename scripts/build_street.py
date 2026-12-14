#!/usr/bin/env python3
"""What the street says about each stock: analyst consensus and its trend over the past year, the latest rating
changes by named banks and brokers (parsed from headlines in data/news.json), and a check of whether a rising or
falling analyst view was followed by beating the average stock. Writes data/street.json. Standard library only.

Sources: config/analyst_targets.json (Nasdaq consensus, with monthly Buy/Hold/Sell history), data/news.json,
the daily price cache. Full research notes from banks are paywalled and are not read or copied; only public headlines
(title, publisher, link) and consensus counts are used.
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
OUT = ROOT / "data" / "street.json"

BROKERS = ["JPMorgan", "J.P. Morgan", "Goldman Sachs", "Goldman", "Morgan Stanley", "Bank of America", "BofA", "Citigroup", "Citi",
           "Barclays", "UBS", "Deutsche Bank", "Wells Fargo", "Jefferies", "Bernstein", "Evercore ISI", "Evercore", "Piper Sandler",
           "Needham", "Mizuho", "KeyBanc", "Raymond James", "RBC Capital", "RBC", "BMO Capital", "BMO", "TD Cowen", "TD Securities",
           "Oppenheimer", "Truist", "Stifel", "Baird", "Wedbush", "HSBC", "Macquarie", "Cantor Fitzgerald", "Loop Capital", "Rosenblatt",
           "Guggenheim", "Susquehanna", "Benchmark", "Morningstar", "Argus", "DA Davidson", "D.A. Davidson", "Citizens JMP", "Citizens",
           "William Blair", "Redburn", "BNP Paribas", "Exane", "Daiwa", "Nomura", "Craig-Hallum", "Northland", "Roth", "B. Riley",
           "H.C. Wainwright", "Wolfe Research", "Melius", "Seaport", "Scotiabank", "CIBC", "Canaccord", "Leerink", "Bernstein SocGen",
           "Erste", "Arete", "New Street", "Tigress", "Monness", "Lake Street", "Northcoast", "Telsey", "Wolfe", "Rothschild", "Kepler"]
BRK = re.compile(r"\b(" + "|".join(re.escape(b) for b in sorted(BROKERS, key=len, reverse=True)) + r")\b")
ACT = [("upgrade", re.compile(r"\bupgrades?\b|\bupgraded\b", re.I)), ("downgrade", re.compile(r"\bdowngrades?\b|\bdowngraded\b|\bcuts? .{0,40}\bto (underweight|underperform|sell|neutral|hold|equal|market perform|sector perform|in-line|reduce)\b", re.I)),
       ("initiate", re.compile(r"\binitiat(es?|ed|ing)\b|\bstarts? (coverage|at)\b|\bbegins? coverage|\bresumes? coverage", re.I)),
       ("target up", re.compile(r"\b(raises?|lifts?|boosts?|hikes?|ups) .{0,40}(price target|target|pt)\b|price target .{0,20}\braised\b", re.I)),
       ("target down", re.compile(r"\b(cuts?|lowers?|trims?|reduces?|slashes?) .{0,40}(price target|target|pt)\b|price target .{0,20}\b(cut|lowered)\b", re.I)),
       ("target change", re.compile(r"\b(adjusts?|resets?|sets?|updates?) .{0,40}(price target|target)\b", re.I)),
       ("reiterate", re.compile(r"\breiterat|\bmaintains?\b|\bkeeps?\b.{0,30}\b(buy|overweight|outperform|neutral|hold)", re.I))]
RATING = r"(Strong Buy|Buy|Overweight|Outperform|Market Outperform|Sector Outperform|Accumulate|Add|Positive|Neutral|Hold|Equal[- ]?[Ww]eight|Market Perform|Sector Perform|Peer Perform|In[- ]Line|Sector Weight|Underweight|Underperform|Sell|Reduce|Negative)"
TO_FROM = re.compile(r"\bto " + RATING + r"(?: from " + RATING + r")?", re.I)
AT = re.compile(r"\b(?:at|with an?|with) " + RATING, re.I)
PT = re.compile(r"\$\s?([\d,]+(?:\.\d+)?)(?: from (?:CA)?\$\s?([\d,]+(?:\.\d+)?))?", re.I)
PT_FROM_TO = re.compile(r"from (?:CA)?\$\s?([\d,]+(?:\.\d+)?) to (?:CA)?\$\s?([\d,]+(?:\.\d+)?)", re.I)
BULL = {"strong buy", "buy", "overweight", "outperform", "market outperform", "sector outperform", "accumulate", "add", "positive"}
BEAR = {"underweight", "underperform", "sell", "reduce", "negative"}


def name_keys(sym: str, name: str) -> list[str]:
    words = [w for w in re.split(r"[\s,().]+", name or "") if w and w.lower() not in {"inc", "corp", "co", "the", "class", "holdings", "group", "company", "plc", "ltd", "a", "b"}]
    keys = [sym]
    if words:
        keys.append(words[0])
        if len(words[0]) <= 3 and len(words) > 1:
            keys.append(words[0] + " " + words[1])
    return keys


def parse(title: str, sym: str, name: str) -> dict | None:
    act = next((k for k, rx in ACT if rx.search(title)), None)
    if not act:
        return None
    b = BRK.search(title)
    if not b:
        return None
    keys = name_keys(sym, name)
    rest = BRK.sub(" ", title)  # the broker's own name must not count as a mention (JPMorgan, Goldman, Citi, BofA...)
    if not any(re.search(r"\b" + re.escape(k) + r"\b", rest, re.I) for k in keys):
        return None
    # a headline about several companies: keep only the clause naming this one
    clauses = re.split(r",| and |;", BRK.sub(" ", title))
    mine_i = next((i for i, c in enumerate(clauses) if any(re.search(r"\b" + re.escape(k) + r"\b", c, re.I) for k in keys)), None)
    others = [c for c in clauses if re.search(r"\b(upgrades?|downgrades?|cuts?|raises?|lowers?)\b", c, re.I)]
    if len(others) > 1 and mine_i is not None:  # several companies, each with its own verb: use this company's clause only
        mine = clauses[mine_i]
        if re.search(r"\bupgrades?\b", mine, re.I):
            act = "upgrade"
        elif re.search(r"\bdowngrades?\b|\bcuts?\b", mine, re.I) and not re.search(r"target", mine, re.I):
            act = "downgrade"
        elif not next((k for k, rx in ACT if rx.search(mine)), None):
            return None
    else:
        mine = title
    out = {"broker": b.group(1).replace("J.P. Morgan", "JPMorgan").replace("Goldman", "Goldman Sachs").replace("Goldman Sachs Sachs", "Goldman Sachs"),
           "action": act}
    m = TO_FROM.search(mine) or AT.search(mine)
    if m:
        out["rating"] = m.group(1).title()
        if m.lastindex and m.lastindex >= 2 and m.group(2):
            out["from"] = m.group(2).title()
    if re.search(r"target|\bpt\b", title, re.I):
        ft, p = PT_FROM_TO.search(title), PT.search(title)
        if ft:
            out["target_from"], out["target"] = float(ft.group(1).replace(",", "")), float(ft.group(2).replace(",", ""))
        elif p:
            out["target"] = float(p.group(1).replace(",", ""))
            if p.group(2):
                out["target_from"] = float(p.group(2).replace(",", ""))
    if out["action"] in ("target change", "reiterate", "target up", "target down") and "target" in out and "target_from" in out and out["target"] != out["target_from"]:
        out["action"] = "target up" if out["target"] > out["target_from"] else "target down"
    return out


def month_closes(sym: str) -> dict[str, float]:
    try:
        d = json.loads((CACHE / f"{sym.replace('^', '_')}_ohlc.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out = {}
    for k in sorted(d):
        if d[k] and d[k][3]:
            out.setdefault(k[:7], float(d[k][3]))  # first close of each month
    return out


def consensus_test(targets: dict) -> dict:
    """Did a rising share of Buy ratings (3-month change) come before beating the average stock the next month?"""
    pts = []  # (month, change in buy share, next-month return)
    for s, t in targets.items():
        h = t.get("history") or []
        mc = month_closes(s)
        for i in range(3, len(h)):
            n0, n1 = sum(h[i - 3][k] for k in ("buy", "hold", "sell")), sum(h[i][k] for k in ("buy", "hold", "sell"))
            if n0 < 3 or n1 < 3:
                continue
            m, nxt = h[i]["date"][:7], None
            y, mo = int(m[:4]), int(m[5:])
            nxt = f"{y + (mo == 12)}-{1 if mo == 12 else mo + 1:02d}"
            if m in mc and nxt in mc:
                pts.append((m, h[i]["buy"] / n1 - h[i - 3]["buy"] / n0, mc[nxt] / mc[m] - 1))
    by_m: dict = {}
    for m, ch, r in pts:
        by_m.setdefault(m, []).append((ch, r))
    spreads = []
    for m, v in sorted(by_m.items()):
        if len(v) < 30:
            continue
        v.sort()
        k = len(v) // 3
        spreads.append(statistics.fmean(r for _, r in v[-k:]) - statistics.fmean(r for _, r in v[:k]))
    if len(spreads) < 3:
        return {"months": len(spreads), "enough": False}
    mean, sd = statistics.fmean(spreads), statistics.stdev(spreads)
    return {"months": len(spreads), "spread_pct": round(mean * 100, 2), "t_stat": round(mean / (sd / math.sqrt(len(spreads))), 2) if sd else 0.0,
            "ahead_months": sum(x > 0 for x in spreads), "enough": len(spreads) >= 36,
            "note": "rising-Buy third minus falling-Buy third, next month's return; needs 36+ months to count"}


def main() -> int:
    summ = json.loads((ROOT / "data" / "outlook_summary.json").read_text(encoding="utf-8"))
    tg = json.loads((ROOT / "config" / "analyst_targets.json").read_text(encoding="utf-8")).get("targets", {})
    news = json.loads((ROOT / "data" / "news.json").read_text(encoding="utf-8"))
    news = {r["symbol"]: r for r in (news["rows"] if isinstance(news, dict) else news)}
    rows = {}
    for r in summ["rows"]:
        s, t = r["symbol"], tg.get(r["symbol"]) or {}
        acts, seen = [], set()
        for h in (news.get(s) or {}).get("headlines", []):
            a = parse(h.get("title") or "", s, r.get("name") or "")
            if not a:
                continue
            key = (a["broker"], a["action"], (h.get("published") or "")[:10])
            if key in seen:
                continue
            seen.add(key)
            a.update({"date": (h.get("published") or "")[:10], "publisher": h.get("publisher"), "link": h.get("link"), "title": h.get("title")})
            acts.append(a)
        acts.sort(key=lambda a: a["date"], reverse=True)
        hist = t.get("history") or []
        def share(x):
            n = x["buy"] + x["hold"] + x["sell"]
            return round(100 * x["buy"] / n) if n else None
        trend = None
        if len(hist) >= 4:
            trend = {"now": share(hist[-1]), "m3": share(hist[-4]), "m12": share(hist[0]), "from": hist[0]["date"], "to": hist[-1]["date"],
                     "analysts_now": hist[-1]["buy"] + hist[-1]["hold"] + hist[-1]["sell"], "analysts_then": hist[0]["buy"] + hist[0]["hold"] + hist[0]["sell"]}
        if not t and not acts:
            continue
        up = sum(a["action"] in ("upgrade", "target up") or (a["action"] == "initiate" and (a.get("rating") or "").lower() in BULL) for a in acts)
        dn = sum(a["action"] in ("downgrade", "target down") or (a["action"] == "initiate" and (a.get("rating") or "").lower() in BEAR) for a in acts)
        # consensus numbers from the same build as the rest of the page, so the card never disagrees with the chart;
        # the Buy / Hold / Sell split only when it adds up to that build's analyst count
        cons = None
        if r.get("target_mean") and r.get("analysts"):
            cons = {"analysts": r["analysts"], "buy_pct": r.get("buy_pct"), "mean": r["target_mean"], "low": r.get("target_low"),
                    "high": r.get("target_high"), "as_of": r.get("analyst_snapshot_date") or r.get("target_date")}
            if t.get("buy") is not None and t.get("buy", 0) + t.get("hold", 0) + t.get("sell", 0) == r["analysts"]:
                cons.update({k: t[k] for k in ("buy", "hold", "sell")})
        if trend and cons and cons.get("buy_pct") is not None:
            trend["now"] = cons["buy_pct"]  # today's figure, the same one the card leads with
        rows[s] = {"consensus": cons,
                   "price": r.get("price"), "trend": trend, "actions": acts[:8], "recent_up": up, "recent_down": dn}
    out = {"generated": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
           "asof": summ.get("asof"), "consensus_test": consensus_test(tg), "rows": rows}
    OUT.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    na = sum(len(r["actions"]) for r in rows.values())
    print(f"street: {len(rows)} stocks, {na} rating actions from headlines; consensus test {out['consensus_test']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
