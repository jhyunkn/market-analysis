#!/usr/bin/env python3
"""Full check for every stock: one card that pulls together trend, rating, price and dip odds, chart readings,
analysts and bank calls, earnings, insiders and institutions, SEC filing events, and macro (the backdrop plus how
the last 3 months of market, rates, dollar and oil moves reached this stock given its own measured sensitivity).
Writes data/deepdive.json from files the other builders write; no network. Each area says whether it is a tested
edge, tested with no edge, untested, or an event flag, so the card never presents context as a signal.
"""
from __future__ import annotations

import bisect
import datetime as dt
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
CACHE = ROOT / ".cache" / "market-data"
OUT = DATA / "deepdive.json"


def jl(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def series(name: str):
    d = jl(CACHE / f"{name}.json") or {}
    ks = sorted(k for k, v in d.items() if v is not None)
    vals = [d[k][3] if isinstance(d[k], list) else d[k] for k in ks]
    return ks, vals


def change(name: str, asof: str, days: int = 91, log: bool = True):
    ks, vs = series(name)
    if not ks:
        return None
    j = bisect.bisect_right(ks, asof) - 1
    start = (dt.date.fromisoformat(asof) - dt.timedelta(days=days)).isoformat()
    i = bisect.bisect_right(ks, start) - 1
    if i < 0 or j < 0 or not vs[i] or not vs[j]:
        return None
    return (vs[j] / vs[i] - 1) * 100 if log else vs[j] - vs[i]


def safe(sym: str) -> str:
    return re.sub(r"[^A-Za-z0-9-]", "_", sym)


def lc1(t: str) -> str:
    """lower-case the first letter only when it starts an ordinary word (keeps MACD, ADX)"""
    return t[0].lower() + t[1:] if len(t) > 1 and t[0].isupper() and t[1].islower() else t


def area(key, title, lean, counts, text):
    return {"key": key, "title": title, "lean": lean, "counts": counts, "text": text}


def pct(v, d=0):
    return "n/a" if v is None else f"{v:+.{d}f}%"


def main() -> int:
    summ = jl(DATA / "outlook_summary.json")
    if not summ:
        return 1
    asof = summ.get("asof") or max(r.get("asof") or "" for r in summ["rows"])
    rat = {r["symbol"]: r for r in (jl(DATA / "ratings.json") or {}).get("rows", [])}
    bz = jl(DATA / "buyzone.json") or {}
    tc = jl(DATA / "technicals.json") or {}
    st = (jl(DATA / "street.json") or {}).get("rows", {})
    fl = {r["symbol"]: r for r in (jl(DATA / "flows.json") or {}).get("rows", [])}
    se = jl(DATA / "sec_events.json") or {}
    nw = jl(DATA / "news.json") or {}
    nw = {r["symbol"]: r for r in (nw["rows"] if isinstance(nw, dict) else nw)}
    mr = jl(DATA / "macro_regime.json") or {}
    rsib = ((jl(DATA / "rsi_backtest.json") or {}).get("rows") or [{}])[0].get("daily", {}).get("signals", {}).get("oversold", {})
    overall = next((t for t in mr.get("themes", []) if t.get("area") == "Overall"), {})
    fed_short = ((next((t for t in mr.get("themes", []) if t.get("area") == "Fed & rates"), {}).get("text") or "").split(" Curve")[0]).rstrip(". ")
    # the last 3 months of the macro moves the per-stock sensitivities are measured against
    mac = {"spx": change("_GSPC_ohlc", asof), "rates_bp": (lambda c: None if c is None else c * 100)(change("fred_DGS10", asof, log=False)),
           "dollar": change("fred_DTWEXBGS", asof), "oil": change("fred_DCOILWTICO", asof)}
    rows = {}
    for r in summ["rows"]:
        s = r["symbol"]
        A = []
        crypto = r.get("group") == "Crypto"
        # 1 trend
        tr = r.get("trend") or "—"
        lean = "good" if tr.startswith("Uptrend") else "bad" if tr.startswith("Downtrend") else "mixed"
        A.append(area("trend", "Trend", lean, "tested: no edge alone",
                      f"{tr}; {pct(r.get('vs_ma200_pct'), 1)} vs the 200-day average, {pct(r.get('dd_52w_pct'))} from its 1-year high. Page action: {r.get('action') or '—'}."))
        # 2 long-term rating
        lr = (rat.get(s) or {}).get("long")
        if lr:
            lean = "good" if lr["rating"] in ("Strong", "Good") else "bad" if lr["rating"] == "Weak" else "mixed"
            A.append(area("rating", "Business quality rating", lean, "tested: no edge",
                          f"{lr['rating']} ({lr['passed']} of {lr['of']} checks: growth, profits, margins, debt, value, estimates, analysts, quality)."))
        # 3 price and dip odds
        b = (bz.get("rows") or {}).get(s)
        if b and not b.get("pinned"):
            l10 = next((x for x in b["levels"] if x["pct"] == 10), None)
            o = b["odds_price"]
            A.append(area("price", "Buy price vs time", "none", "tested: calibrated odds",
                          f"Even odds it trades at or below ${o['21']['50']:,.2f} within 1 month and ${o['63']['50']:,.2f} within 3 months." +
                          (f" A buy order 10% lower (${l10['price']:,.2f}) fills within 1 month {round(l10['p']['21'] * 100)}% of the time ({round(l10['range']['21'][0] * 100)}–{round(l10['range']['21'][1] * 100)}% in most years)." if l10 else "")))
        elif b and b.get("pinned"):
            A.append(area("price", "Buy price vs time", "none", "not applicable", "Trades near a fixed takeover price; dip odds do not apply."))
        # 4 chart readings
        t = (tc.get("rows") or {}).get(s)
        if t:
            fired = [(tc["signals"][q["signal"]]["name"], q["date"]) for q in t.get("recent", [])]
            ov = t["rsi"] is not None and t["rsi"] < 30
            lean = "good" if ov and rsib.get("works") else "none"
            A.append(area("chart", "Chart readings", lean, "tested: RSI oversold small edge; other signals no edge",
                          f"RSI {t['rsi']}{' (oversold)' if ov else ''}; MACD {'above' if t['macd_above_signal'] else 'below'} signal; ADX {t['adx']} "
                          f"({'strong, ' + ('buyers' if t['buyers_in_control'] else 'sellers') if (t['adx'] or 0) > 25 else 'no strong trend'}). "
                          f"Support {', '.join(f'${x:,.2f}' for x in t['support']) or 'none below'}; resistance {', '.join(f'${x:,.2f}' for x in t['resistance']) or 'none above'}." +
                          (f" Last 2 weeks: {'; '.join(f'{lc1(n)} ({d[5:]})' for n, d in fired[-3:])}." if fired else "")))
        # 5 analysts and banks
        sv = st.get(s)
        c = (sv or {}).get("consensus")
        if c and c.get("analysts"):
            trd = (sv or {}).get("trend") or {}
            up, dn = sv.get("recent_up", 0), sv.get("recent_down", 0)
            rising = trd and trd.get("m3") is not None and trd["now"] - trd["m3"] >= 5
            falling = trd and trd.get("m3") is not None and trd["m3"] - trd["now"] >= 5
            lean = "none" if c["analysts"] < 3 else "good" if (rising or up > dn) and not falling else "bad" if falling or dn > up else "mixed"
            px = r.get("price")
            acts = sv.get("actions") or []
            A.append(area("street", "Analysts and banks", lean, "untested (history too short)",
                          f"{c['analysts']} analysts, {c.get('buy_pct')}% Buy, average target ${c['mean']:,.2f}" + (f" ({(c['mean'] / px - 1) * 100:+.0f}%)" if px else "") +
                          (f"; Buy share {trd.get('m3')}% three months ago, {trd['now']}% now" if trd.get("m3") is not None else "") +
                          (f". Recent calls: {up} positive, {dn} negative" + (f", latest {acts[0]['broker']} {acts[0]['action']} ({acts[0]['date'][5:]})" if acts else "") if up or dn else "") + "."))
        # 6 earnings
        f = fl.get(s) or {}
        eh = f.get("earnings_hist") or []
        e = (nw.get(s) or {}).get("earnings") or {}
        if eh or e.get("date"):
            beats = sum((x.get("surprise_pct") or 0) > 0 for x in eh[:4])
            lean = "good" if eh and beats >= 3 else "bad" if eh and beats <= 1 else "mixed" if eh else "none"
            A.append(area("earnings", "Earnings", lean, "context",
                          (f"Beat estimates in {beats} of the last {min(4, len(eh))} quarters" + (f" (latest {eh[0]['surprise_pct']:+.1f}%)" if eh and eh[0].get("surprise_pct") is not None else "") + ". " if eh else "") +
                          (f"Next report {'about ' if e.get('estimated') else ''}{e['date']}." if e.get("date") else "")))
        # 7 insiders and institutions
        ins, inst = (f.get("insiders") or {}).get("m3") or {}, f.get("institutions") or {}
        if ins or inst:
            buys, sells = ins.get("buy_usd") or 0, ins.get("sell_usd") or 0
            lean = "good" if buys > 0 and buys >= sells * 0.2 else "mixed" if inst.get("net_pct_of_inst", 0) < -2 else "none"
            A.append(area("owners", "Insiders and institutions", lean, "context",
                          f"Insiders last 3 months: ${buys / 1e6:,.1f}M bought on the open market, ${sells / 1e6:,.1f}M sold outside pre-set plans, ${(ins.get('planned_usd') or 0) / 1e6:,.1f}M under pre-set plans." +
                          (f" Institutions (13F, quarter to {inst.get('quarter')}): {inst.get('increased')} added, {inst.get('decreased')} cut, net {inst.get('net_pct_of_inst', 0):+.1f}% of their shares." if inst.get("quarter") else "")))
        # 8 SEC filing events
        ev = (se.get("rows") or {}).get(s)
        if ev is not None:
            red = [x for x in ev["events"] if x["level"] == "red"]
            watch = [x for x in ev["events"] if x["level"] == "watch"]
            lean = "bad" if red else "mixed" if watch else "good"
            items = (red + watch)[:3]
            A.append(area("filings", "SEC filings (last 120 days)", lean, "event flags, not a tested signal",
                          ("; ".join(f"{x['date'][5:]} {x['what']}" for x in items) + "." if items else "Nothing unusual: no late reports, restatements, auditor changes, offerings or leadership changes.")))
        # 9 macro: backdrop plus this stock's own measured link
        h = jl(DATA / "history" / f"{safe(s)}.json") or {}
        L = h.get("link")
        if L and not crypto:
            parts, total = [], 0.0
            if mac["spx"] is not None:
                v = L["market"]["beta"] * mac["spx"]
                total += v
                parts.append(f"S&P 500 {mac['spx']:+.1f}% × its {L['market']['beta']:.2f} market sensitivity ≈ {v:+.1f}%")
            for k, nm, unit in (("rates", "10-year yield", "rates_bp"), ("dollar", "dollar", "dollar"), ("oil", "oil", "oil")):
                lk, ch = L[k], mac[unit]
                if ch is None:
                    continue
                if abs(lk["t"]) >= 2:
                    v = (lk["per_10bp_pct"] * ch / 10) if k == "rates" else lk["beta"] * ch
                    total += v
                    parts.append(f"{nm} {ch:+.0f}{'bp' if k == 'rates' else '%'} (clear link) ≈ {v:+.1f}%")
            lean = "good" if total > 3 else "bad" if total < -3 else "mixed"
            actual = r.get("ret_3m")
            A.append(area("macro", "Macro", lean, "measured link (past 5 years), not a forecast",
                          f"Backdrop {overall.get('lean', 'mixed')} ({mr.get('regime_now', '').split(':')[0].lower() or 'n/a'}): {fed_short}. Last 3 months for this stock: " + "; ".join(parts) +
                          f". Macro alone points to about {total:+.1f}%" + (f"; it moved {actual:+.1f}%, so about {actual - total:+.1f}% came from the company itself." if actual is not None else ".") +
                          (" Links to rates, the dollar and oil are not clear for this stock beyond the market." if len(parts) == 1 else "")))
        # what would change the picture
        lv = []
        if r.get("promote_level"):
            lv.append(f"a close above ${r['promote_level']:,.2f} turns the trend rule on")
        if r.get("swing_low_3m"):
            lv.append(f"a close below ${r['swing_low_3m']:,.2f} (3-month low) means the fall is extending")
        if e.get("date"):
            lv.append(f"earnings {e['date']}")
        leans = [a_["lean"] for a_ in A]
        rows[s] = {"asof": r.get("asof"), "areas": A, "watch": lv,
                   "tally": {k: leans.count(k) for k in ("good", "bad", "mixed")}}
    out = {"generated": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
           "asof": asof, "macro_3m": mac, "has_sec": bool(se.get("rows")), "rows": rows}
    OUT.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    print(f"deepdive: {len(rows)} stocks; macro 3m {mac}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
