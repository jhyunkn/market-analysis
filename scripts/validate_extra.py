#!/usr/bin/env python3
"""Checks for the optional datasets (macro regime, market history, insider/fund flows, cross-asset).

A dataset that fails is restored to its last committed version, so a bad build is never published,
and the failure is reported as a GitHub Actions warning. Exit code 1 if anything failed.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from clock import now_utc  # noqa: E402

NOW = now_utc()  # --as-of / AS_OF fixes it for reproducible runs


def age_days(iso: str) -> float:
    return (NOW - dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))).total_seconds() / 86400


def check_macro(d: dict) -> None:
    assert len(d["rows"]) >= 20, "fewer than 20 macro indicators"
    assert all(r["signal"] in ("tailwind", "headwind", "neutral") and 0 <= r["percentile"] <= 100 for r in d["rows"]), "bad signal or percentile"
    assert any(r["condition"].startswith("All") for r in d["regimes"]), "missing baseline regime"
    assert d.get("regime_now"), "missing current regime"
    assert age_days(d["meta"]["generated_at"]) < 3, "macro regime older than 3 days"


def check_history(d: dict) -> None:
    h = d["rows"][0]
    assert len(h["gauges"]) >= 8 and len(h["setups"]) >= 5, "too few gauges or setups"
    assert all(g["recent"] and 0 <= g["stress_pct"] <= 100 for g in h["gauges"]), "bad gauge series"
    assert all(s.get("path", {}).get("median") for s in h["setups"]), "missing setup paths"
    assert age_days(d["meta"]["generated_at"]) < 3, "market history older than 3 days"


def check_flows(d: dict) -> None:
    rows = d["rows"]
    assert len(rows) >= 100, "fewer than 100 stocks"
    assert d["meta"]["with_data"] >= 0.8 * len(rows), "under 80% of stocks have data"
    assert sum(1 for r in rows if r.get("short")) >= 0.8 * len(rows), "short interest missing for over 20% of stocks"
    assert sum(1 for r in rows if r.get("institutions")) >= 0.8 * len(rows), "13F data missing for over 20% of stocks"
    assert age_days(d["meta"]["generated_at"]) < 3, "flows older than 3 days"


def check_cross(d: dict) -> None:
    r = d["rows"][0]
    yc = r.get("yield_curve") or {}
    assert len(yc.get("points", [])) >= 8, "yield curve has fewer than 8 maturities"
    assert len(r.get("fear") or []) >= 3, "fewer than 3 fear gauges"
    assert age_days(d["meta"]["generated_at"]) < 3, "cross-asset data older than 3 days"


def check_breadth(d: dict) -> None:
    r = d["rows"][0]
    assert r["now"]["n"] >= 450, "fewer than 450 S&P 500 stocks with prices"
    assert 0 <= r["now"]["above200_pct"] <= 100 and len(r["sectors"]) >= 10, "bad breadth or sector rows"
    assert len((r.get("factor_monitor") or {}).get("factors", [])) >= 4, "factor test missing"
    assert age_days(d["meta"]["generated_at"]) < 3, "breadth older than 3 days"


def check_live(d: dict) -> None:
    r = d["rows"][0]
    assert len(r.get("futures") or []) >= 2 or len(r.get("stocks") or []) >= 90, "too few futures and quotes"
    assert all(-30 < f["chg_pct"] < 30 for f in r.get("futures") or []), "implausible futures move"
    assert age_days(d["meta"]["generated_at"]) < 2, "live prices older than 2 days"


def check_forward(d: dict) -> None:
    r = d["rows"][0]
    opts = r.get("options") or []
    assert len(opts) >= 80, "option ranges for fewer than 80 symbols"
    for o in opts:
        m1 = o.get("m1")
        if m1:
            assert 0 < m1["move_pct"] < 150 and m1["lo"] < m1["spot"] < m1["hi"], f"implausible option range for {o['symbol']}"
    assert len(r.get("trend") or {}) >= 100, "trend states for fewer than 100 symbols"
    assert all(t["state"] in ("in", "out") and t["switch_line"] > 0 for t in r["trend"].values()), "bad trend state"
    rec = r.get("recession")
    assert rec is None or 0 <= rec["prob_pct"] <= 100, "bad recession probability"
    assert "scorecard" in r, "missing scorecard"
    assert age_days(d["meta"]["generated_at"]) < 3, "forward data older than 3 days"


def check_strategies(d: dict) -> None:
    r = d["rows"][0]
    ss = r["strategies"]
    assert len(ss) >= 6 and any(x["key"] == "hold_spy" for x in ss), "missing strategies or benchmark"
    for x in ss:
        c = x["common"]
        assert -60 < c["cagr_pct"] < 60 and -100 < c["max_dd_pct"] <= 0 and c["years"] >= 10, f"implausible record for {x['key']}"
        assert x["holdings"] and abs(sum(x["holdings"].values()) - 1) < 0.01, f"holdings do not add to 100% for {x['key']}"
        if x.get("tax"):
            assert -60 < x["tax"]["after_tax_cagr_pct"] <= c["cagr_pct"] + 0.05, f"after-tax return above pre-tax for {x['key']}"
    nm = r.get("new_money")
    if nm:
        assert nm["starts"] > 100 and {a["key"] for a in nm["approaches"]} >= {"lump", "dca6", "dca12", "trend", "dip"}, "new-money test incomplete"
    for k, v in (r.get("new_money_by_rule") or {}).items():
        assert v["starts"] > 100 and "lump" in v["approaches"], f"new-money test for {k} incomplete"
    assert r.get("checks") is None or "trend_spy" in r["checks"], "plan checks missing the trend rule"
    ics = ROOT / "data" / "decisions.ics"
    assert ics.exists() and ics.read_text().count("BEGIN:VEVENT") >= 12, "decision calendar missing"
    assert age_days(d["meta"]["generated_at"]) < 3, "strategies older than 3 days"


def check_ratings(d: dict) -> None:
    rows = d["rows"]
    assert len(rows) >= 100, "too few rated stocks"
    with_data = sum(1 for r in rows if r["long"]["rating"] != "Not enough data")
    assert with_data >= 0.6 * len(rows), f"fundamentals missing for too many stocks ({with_data} of {len(rows)})"
    for r in rows:
        assert r["long"]["rating"] in {"Strong", "Good", "Mixed", "Weak", "Not enough data"} and 0 <= r["long"]["passed"] <= r["long"].get("of", 7) <= 8, f"bad long rating {r['symbol']}"
        assert r["short"]["rating"] in {"Strong", "Good", "Mixed", "Weak", "Not enough data"} and 0 <= r["short"]["passed"] <= 6, f"bad short rating {r['symbol']}"
    assert age_days(d["meta"]["generated_at"]) < 3, "ratings older than 3 days"
    # the page rebuilds daily from cached fundamentals; this catches Nasdaq silently refusing every refetch
    assert d["meta"]["fundamentals"].get("median_age_days", 0) <= 8, "fundamentals have not refreshed in over a week (Nasdaq fetch failing?)"


def check_backtest(d: dict) -> None:
    if not d["rows"]:
        assert d["meta"].get("status") == "pending", "empty backtest without pending status"
        return
    sm = d["rows"][0]["summary"]
    assert sm["all"]["months"] >= 24 and d["meta"]["stocks"] >= 60, "backtest too short or too few stocks"
    for k in ("strong", "good", "rest", "all", "spy"):
        assert -60 < sm[k]["ann_pct"] < 100, f"implausible backtest return for {k}"


def check_valuation(d: dict) -> None:
    r = d["rows"][0]
    assert 5 < r["cape"] < 60, "implausible CAPE"
    assert -10 < r["forecast_real_pct"] < 20 and r["band_real_pct"][0] < r["forecast_real_pct"] < r["band_real_pct"][1], "implausible forecast or band"
    assert r["test"]["months"] >= 600 and len(r["series"]) >= 300, "walk-forward test too short"
    assert age_days(d["meta"]["generated_at"]) < 8, "valuation older than 8 days"


def check_cycles(d: dict) -> None:
    r = d["rows"][0]
    assert len(r["series"]) >= 500 and r["series"][0]["m"] < "1880", "century series too short"
    assert len(r["bears"]) >= 18 and all(-95 < b["depth_pct"] <= -20 for b in r["bears"]), "bear market list implausible"
    assert len(r["near"]) == 7 and len(r["today"]) == 7, "analogs or today's readings missing"
    assert all(k in r["test"] for k in ("1y", "3y", "5y")), "walk-forward grades missing"
    assert age_days(d["meta"]["generated_at"]) < 8, "cycles older than 8 days"


def check_shortterm(d: dict) -> None:
    c = d["rows"][0]["checks"]
    assert set(c) >= {"trend", "momentum", "strength", "all_three"}, "short-term checks missing"
    assert all(v["months"] >= 60 and v["gap_pct"] is not None and -40 < v["gap_pct"] < 40 for v in c.values()), "short-term test implausible"


def check_candidates(d: dict) -> None:
    r = d["rows"][0]["rules"]
    assert {"momentum", "low_vol", "near_high"} <= set(r), "price-based rules missing"
    assert all(v["months"] >= 60 and v["gap_pct"] is not None and -40 < v["gap_pct"] < 40 for v in r.values()), "candidate test implausible"


def check_tqqq(d: dict) -> None:
    r = d["rows"][0]["rules"]
    assert {"hold", "d200", "ninesig", "qqq", "spy"} <= set(r), "TQQQ lab rules missing"
    h = r["hold"]
    assert h["real"]["years"] >= 15 and 10 < h["real"]["cagr_pct"] < 80, "hold-TQQQ record implausible"
    mc = d["rows"][0]["model_check"]
    assert abs(mc["real_cagr_pct"] - mc["model_cagr_pct"]) < 3, "rebuilt TQQQ no longer matches the real fund"


def check_entry(d: dict) -> None:
    r = d["rows"][0]
    n = r["now"]
    assert n["tqqq_price"] > 0 and n["tqqq_high_price"] >= n["tqqq_price"], "TQQQ price check: price above its own high"
    z = [x["below"] for x in n["zones"]]
    assert z == sorted(z) and z[-1] == n["tqqq_high_price"], "TQQQ price zones out of order"
    assert n["zone"] == next((x["name"] for x in n["zones"] if n["tqqq_price"] <= x["below"]), "New high"), "TQQQ zone does not match its price"
    assert abs(n["tqqq_high_price"] * (1 + n["tqqq_off_high_pct"] / 100) - n["tqqq_price"]) < 0.02 * n["tqqq_price"], "TQQQ fall from high inconsistent"
    assert len(r["buckets"]["real"]) == 5 and sum(b["is_now"] for b in r["buckets"]["real"]) == 1, "TQQQ buckets malformed"
    assert r["rules"]["hindsight"]["rolling5"]["median_vs_monthly_pct"] >= 0, "perfect hindsight trailed monthly buying: simulation broken"
    # The extra-buy card says yes only on beats_monthly, so that flag must never be set without winning both halves.
    for k, v in r["rules"].items():
        if v.get("beats_monthly"):
            assert v["half1"]["vs_monthly_pct"] > 0 and v["half2"]["vs_monthly_pct"] > 0, f"dip rule {k} marked as beating monthly buying without winning both halves"
    assert r.get("live_since", "2026-11-29") <= r["now"]["asof"], "dip rules' live date is after the data date"


def check_fund(d: dict) -> None:
    r = d["rows"][0]
    st = r["stocks"]
    assert len(st) >= 140, "business figures built for too few stocks"
    for s, lo, hi in (("AAPL", 500, 20000), ("MSFT", 500, 20000), ("JPM", 100, 5000)):
        if s in st:
            assert lo < st[s]["mcap_b"] < hi, f"{s} market value implausible ({st[s]['mcap_b']}B): share count or split error"
    # Small companies are real since the Dec 2026 expansion (ALLR is worth a few million), so a count of small values no
    # longer proves anything. A broken share count shows instead as an impossible share total, or as a market value
    # that moved several times more than the price did since the last published version.
    for s_, v in st.items():
        if v.get("price"):
            shares = v["mcap_b"] * 1e9 / v["price"]
            assert 2e5 < shares < 3e10, f"{s_} implies {shares:,.0f} shares: share count broken"
    try:
        old = json.loads(subprocess.run(["git", "show", "HEAD:data/fund/index.json"], cwd=ROOT, capture_output=True, text=True, check=True).stdout)["rows"][0]["stocks"]
    except Exception:  # noqa: BLE001  (first build, or not in git)
        old = {}
    jumps = []
    for s_, v in st.items():
        o = old.get(s_)
        if o and o.get("price") and v.get("price") and o["mcap_b"] > 0 and v["mcap_b"] > 0:
            shares_ratio = (v["mcap_b"] / v["price"]) / (o["mcap_b"] / o["price"])
            if not 1 / 3 < shares_ratio < 3:
                jumps.append(f"{s_} x{shares_ratio:.2f}")
    assert len(jumps) <= 2, "share counts changed 3x or more since the last version: " + ", ".join(jumps[:6])
    assert "passed" in r["test"] and r["test"]["months"] >= 100, "cheap-vs-own-history test missing"


def check_rsi(d: dict) -> None:
    r = d["rows"][0]
    for sc in ("daily", "weekly"):
        sg = r[sc]["signals"]
        assert set(sg) == {"oversold", "overbought", "bull_div", "bear_div"}, "RSI signals missing"
        assert all(v["signals"] >= 100 and abs(v["excess_pct"]) < 10 for v in sg.values()), "RSI test implausible"


def check_buyzone(d: dict) -> None:
    """Buy price vs time: odds must be probabilities, rise with time, fall with depth, and the model must stay calibrated."""
    rows = d["rows"]
    assert len(rows) >= 200, f"only {len(rows)} stocks"
    for s, r in rows.items():
        assert r["close"] > 0 and 0 < r["vol_daily_pct"] < 40, f"{s}: implausible price or volatility"
        prev = None
        for lv in r["levels"]:
            p = [lv["p"][h] for h in ("5", "10", "21", "42", "63", "126")]
            assert all(0 <= x <= 1 for x in p) and p == sorted(p), f"{s} -{lv['pct']}%: odds not rising with time"
            assert abs(sum(lv["windows"].values()) - 1) < 0.01, f"{s} -{lv['pct']}%: timing windows do not add to 100%"
            if prev:
                assert all(a <= b + 1e-9 for a, b in zip(p, prev)), f"{s}: a deeper order has better odds than a shallower one"
            prev = p
        for lv in r["levels"]:
            for h, (lo, hi) in lv["range"].items():
                assert 0 <= lo <= hi <= 1, f"{s} -{lv['pct']}%: confidence range broken ({h} days)"
        for h, q in r["odds_price"].items():
            assert q["25"] <= q["50"] <= q["75"] <= r["close"] * 1.0001, f"{s}: even-odds prices out of order ({h} days)"
    for h, t in d["track_record"].items():
        c = t["calibration"]
        n = sum(x["n"] for x in c)
        gap = sum(abs(x["predicted"] - x["actual"]) * x["n"] for x in c) / n
        assert gap < 6, f"{h}-day odds miss by {gap:.1f} points on unseen years"
        assert t["brier_model"] <= t["brier_own_history"] * 1.02, f"{h}-day model no better than each stock's own history"
        assert t["by_band"] and all(b["typical"] < 15 for b in t["by_band"]), f"{h}-day odds miss by 15+ points in a typical year"


def check_technicals(d: dict) -> None:
    sig = d["signals"]
    assert len(sig) == 14 and all(v["signals"] >= 100 for v in sig.values()), "technical signals missing or too few"
    for k, v in sig.items():
        x = v.get("21") or {}
        assert abs(x.get("excess_pct", 0)) < 10, f"{k}: implausible average"
        assert not (v["works"] and v["reversed"]), f"{k}: both works and reversed"
        if v["works"]:  # the verdict must match the numbers shown next to it
            e = 1 if v["expect"] == "up" else -1
            assert e * x["first_half_pct"] > 0 and e * x["second_half_pct"] > 0 and e * x["t_stat"] >= 2, f"{k}: 'works' without the numbers"
    rows = d["rows"]
    assert len(rows) >= 200, "too few stocks with readings"
    for s, r in rows.items():
        assert r["rsi"] is None or 0 <= r["rsi"] <= 100, f"{s}: RSI out of range"
        assert all(x < r["close"] for x in r["support"]) and all(x > r["close"] for x in r["resistance"]), f"{s}: support/resistance on the wrong side"


def check_street(d: dict) -> None:
    rows = d["rows"]
    assert len(rows) >= 150, "too few stocks"
    kinds = {"upgrade", "downgrade", "initiate", "target up", "target down", "target change", "reiterate"}
    for s, r in rows.items():
        c = r.get("consensus")
        if c and c.get("analysts"):
            assert c["low"] <= c["mean"] <= c["high"], f"{s}: target range out of order"
            if r.get("trend"):
                assert r["trend"]["now"] == c["buy_pct"], f"{s}: card shows two different Buy shares for today"
        for a in r["actions"]:
            assert a["action"] in kinds and a["broker"] and a["date"], f"{s}: malformed rating action"
            if a["action"] == "target up" and a.get("target_from") is not None:
                assert a["target"] > a["target_from"], f"{s}: 'raised' target that went down"
            if a["action"] == "target down" and a.get("target_from") is not None:
                assert a["target"] < a["target_from"], f"{s}: 'cut' target that went up"
    t = d["consensus_test"]
    assert t.get("enough") is False or t["months"] >= 36, "consensus test marked enough on a short history"


def check_deepdive(d: dict) -> None:
    rows = d["rows"]
    assert len(rows) >= 250, "too few stocks in the full check"
    leans = {"good", "bad", "mixed", "none"}
    for s, r in rows.items():
        assert r["areas"], f"{s}: empty full check"
        for a in r["areas"]:
            assert a["lean"] in leans and a["text"] and "nan" not in a["text"].lower().split() and "None" not in a["text"], f"{s} {a['key']}: bad row"
            # an area must never be labelled a tested edge unless it is one of the two that passed
            if a["counts"].startswith("tested") and "edge" in a["counts"] and "no edge" not in a["counts"]:
                assert a["key"] == "chart", f"{s} {a['key']}: labelled a tested edge"
        t = [a for a in r["areas"] if a["key"] == "trend"]
        if t:  # wording must agree with the numbers (Dec 13 rule)
            assert not ("Uptrend" in t[0]["text"] and t[0]["lean"] == "bad"), f"{s}: uptrend marked as hurting"


def check_sec_events(d: dict) -> None:
    for s, r in d["rows"].items():
        for e in r["events"]:
            assert e["level"] in ("red", "watch", "info") and e["date"] and e["what"], f"{s}: malformed filing event"
            assert e["link"] is None or e["link"].startswith("https://www.sec.gov/"), f"{s}: filing link off SEC"


def check_states(d: dict) -> None:
    rows = d["rows"]
    assert rows and all(r.get("date") and r.get("market") for r in rows), "state log rows malformed"
    assert [r["date"] for r in rows] == sorted({r["date"] for r in rows}), "state log dates out of order or repeated"


def check_page() -> list[str]:
    """Catch stylesheet mistakes that silently disable later rules (an unclosed brace), and data files the page cannot find."""
    import re
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    problems = []
    for i, block in enumerate(re.findall(r"<style[^>]*>(.*?)</style>", html, re.S)):
        css = re.sub(r"/\*.*?\*/", "", block, flags=re.S)
        css = re.sub(r'"[^"]*"' + "|'[^']*'", '""', css)
        depth = 0
        for ch in css:
            depth += ch == "{"
            depth -= ch == "}"
            if depth < 0:
                break
        if depth != 0:
            problems.append(f"style block {i + 1} has unbalanced braces")
    for path in re.findall(r"'\./(data/[a-z_]+\.json)'", html):
        if not (ROOT / path).exists():
            problems.append(f"page loads {path}, which does not exist")
    return problems


def check_consistency(data_dir: Path | None = None) -> list[str]:
    """Numbers the page shows in more than one place must agree, and every dataset must describe the same day.

    Each check here was added after a reader caught the page contradicting itself; a failure blocks the refresh
    (exit 1) so the contradiction is fixed instead of published.
    """
    def load(name):
        p = (data_dir or ROOT / "data") / f"{name}.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None

    def day(s):
        return dt.date.fromisoformat(s[:10])

    out = []
    mk, lab, st, en, dr, cx = (load(n) for n in ("market", "tqqq_lab", "strategies", "tqqq_entry", "drivers", "cross_asset"))
    mrow = (mk["rows"][0] if "rows" in mk else mk) if mk else None
    ref = day(mrow["asof"]) if mrow and mrow.get("asof") else None

    # 1. stale pieces: a dataset that ends well before the market data shows an old price next to a new one
    if ref:
        for label, d in (("TQQQ price check", en and en["rows"][0]["now"].get("asof")), ("TQQQ lab", lab and lab["rows"][0]["now"].get("asof")),
                         ("drivers", dr and (dr["rows"][0] if "rows" in dr else dr).get("asof"))):
            if d and (ref - day(d)).days > 4:
                out.append(f"{label} ends {d[:10]} but the market data is from {ref}: an old price would sit next to new ones")

    # Dec 21 2026: the Outlook said "option prices as of" the build time while every chain was four days old
    fw = load("forward")
    if fw:
        r0 = fw["rows"][0]; ats = sorted(o["at"] for o in r0.get("options") or [] if o.get("at"))
        if ats and r0.get("options_at") and day(r0["options_at"]) > day(ats[len(ats) // 2]):
            out.append(f"forward: options_at {r0['options_at'][:10]} is newer than when most chains were read ({ats[len(ats) // 2][:10]})")

    # 2. the same figure from two builders
    if lab and st:
        h, s0 = lab["rows"][0]["rules"]["hold"], st["rows"][0]
        lc = next((c for c in s0.get("leverage_check", []) if c["fund"] == "TQQQ"), None)
        if lc and abs(lc["real_cagr_pct"] - h["real"]["cagr_pct"]) > 1.5:
            out.append(f"Hold TQQQ since launch: TQQQ lab {h['real']['cagr_pct']}%/yr vs Strategy lab {lc['real_cagr_pct']}%/yr")
        hs = next((x for x in s0["strategies"] if x["key"] == "hold_tqqq"), None)
        if hs and abs(hs["full"]["cagr_pct"] - h["rebuilt"]["cagr_pct"]) > 1.0:
            out.append(f"Hold TQQQ since 1999: TQQQ lab {h['rebuilt']['cagr_pct']}%/yr vs Strategy lab {hs['full']['cagr_pct']}%/yr (beyond the month-end vs daily difference)")
    if dr and mrow and mrow.get("spx"):
        by = {x["id"]: x for x in (dr["rows"][0] if "rows" in dr else dr)["drivers"]}
        if "spx" in by and abs(by["spx"]["last"] / mrow["spx"] - 1) > 0.03:
            out.append(f"S&P 500 level: drivers {by['spx']['last']} vs market {mrow['spx']}")
        y = next((p["now"] for p in ((cx or {}).get("rows", [{}])[0].get("yield_curve") or {}).get("points", []) if p["maturity"] == "10Y"), None)
        if y is not None and "y10" in by and abs(by["y10"]["last"] - y) > 0.25:
            out.append(f"10-year yield: drivers {by['y10']['last']}% vs yield curve {y}%")

    # 3. claims the page makes about its own results
    if en:
        r = en["rows"][0]["rules"]
        for w in ("real", "rebuilt", "half1", "half2"):
            top = max(r, key=lambda k: r[k][w]["per_dollar"])
            if top != "hindsight" and r[top][w]["per_dollar"] > r["hindsight"][w]["per_dollar"] + 1e-9:
                out.append(f"'Perfect hindsight' is beaten by {top} ({w}): it is labelled as the ceiling")
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    if lab and "since 1999" in lab["meta"].get("pick_rule", "") and "let tqWin = 'rebuilt'" not in html:
        out.append("TQQQ lab opens on a different period from the one its best rule is judged on")

    # 4. readings that contradict known facts (added Dec 13 2026 after a review found each one live on the page)
    mr = load("macro_regime")
    ff = next((x for x in (mr or {}).get("rows", []) if x["id"] == "fedfunds"), None)
    if ff and ref:
        if (ref - day(ff["asof"])).days > 5:  # a daily series; FRED runs 1-2 days behind
            out.append(f"Fed funds is dated {ff['asof']}, {(ref - day(ff['asof'])).days} days before the market data: a recent move could be missed")
        mv = re.search(r"last move ([+-]?[\d.]+) on (\w+ \d+, \d{4})", ff["why"])
        if mv and ff["signal"] == "neutral" and abs(float(mv.group(1))) >= 0.2 and (ref - dt.datetime.strptime(mv.group(2), "%b %d, %Y").date()).days <= 90:
            out.append(f"Fed funds reads 'on hold' but the Fed moved {mv.group(1)} on {mv.group(2)}")
    rt, osum = load("ratings"), load("outlook_summary")
    if rt and osum:
        na = {r["symbol"]: r.get("analysts") for r in osum["rows"]}
        thin = [r["symbol"] for r in rt["rows"] if r["long"]["checks"].get("analysts") and (na.get(r["symbol"]) or 0) < 3]
        if thin:
            out.append(f"'60%+ analysts Buy' passed with fewer than 3 analysts: {', '.join(thin[:8])}")
    if osum:
        bad = [r["symbol"] for r in osum["rows"] if r.get("pinned") and r.get("action") == "Probe"]
        if bad:
            out.append(f"possible takeover stocks rated Probe on trend signals: {', '.join(bad)}")
    return out


def main() -> int:
    failed = 0
    for problem in check_page():
        failed += 1
        print(f"::warning::page check: {problem}")
    for problem in check_consistency():
        failed += 1
        print(f"::error::consistency: {problem}")
    for name, fn in (("macro_regime", check_macro), ("market_history", check_history), ("flows", check_flows), ("cross_asset", check_cross), ("live", check_live), ("breadth", check_breadth), ("forward", check_forward), ("strategies", check_strategies), ("ratings", check_ratings), ("ratings_backtest", check_backtest), ("valuation", check_valuation), ("cycles", check_cycles), ("shortterm_backtest", check_shortterm), ("states_log", check_states), ("candidates_backtest", check_candidates), ("tqqq_lab", check_tqqq), ("tqqq_entry", check_entry), ("fund/index", check_fund), ("rsi_backtest", check_rsi), ("buyzone", check_buyzone), ("technicals", check_technicals), ("street", check_street), ("deepdive", check_deepdive), ("sec_events", check_sec_events)):
        path = ROOT / "data" / f"{name}.json"
        if name in ("candidates_backtest", "tqqq_lab", "tqqq_entry", "fund/index", "rsi_backtest", "buyzone", "technicals", "street", "deepdive", "sec_events") and not path.exists():
            continue
        try:
            fn(json.loads(path.read_text(encoding="utf-8")))
            print(f"{name}: ok")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"::warning::{name} failed validation ({exc}); keeping the last published version")
            subprocess.run(["git", "checkout", "--", str(path)], cwd=ROOT, check=False)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
