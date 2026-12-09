"""Tests for every statistic corrected in the Dec 3 2026 review (blind spots and accuracy fixes, Python side).

Run: python3 -m unittest discover -s tests -v
They use frozen fixtures (tests/fixtures/prices, prices and FRED series as of the 2026-12-03 close), so they give the
same answer on any day and need no network. The page-side checks (k, m, o, p display) are in scripts/page_test.mjs.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "tests" / "fixtures" / "prices"
sys.path.insert(0, str(ROOT / "scripts"))

import build_strategies as bs  # noqa: E402

bs.CACHE = FIX  # every daily() read comes from the frozen fixtures
_TB = {k: v for k, v in json.loads((FIX / "TB3MS.json").read_text()).items()}
bs.fred = lambda series: dict(_TB) if series == "TB3MS" else {}  # noqa: E731


def load(name: str) -> dict[dt.date, float]:
    return {dt.date.fromisoformat(k): v for k, v in json.loads((FIX / f"{name}.json").read_text()).items()}


def month_end_cagr(eq: dict, start_ym: str, end_ym: str) -> float:
    """CAGR from the close before start_ym to the last close of end_ym, as the strategy lab's monthly series does."""
    ds = sorted(eq)
    a = max(d for d in ds if bs._ym(d) < start_ym)
    b = max(d for d in ds if bs._ym(d) <= end_ym)
    months = (int(end_ym[:4]) - int(start_ym[:4])) * 12 + int(end_ym[5:]) - int(start_ym[5:]) + 1
    return ((eq[b] / eq[a]) ** (12 / months) - 1) * 100


def max_dd(eq: dict, start: dt.date, end: dt.date) -> float:
    pk, dd = None, 0.0
    for d in sorted(eq):
        if d < start or d > end:
            continue
        pk = eq[d] if pk is None else max(pk, eq[d])
        dd = min(dd, eq[d] / pk - 1)
    return dd * 100


class History(unittest.TestCase):
    def test_a_cluster_weighted_history(self):
        """(a) VIX 30+ and S&P 8-20% off its high: each independent 12-month cluster once.
        Reproduces the review's 7 of 10 clusters. The review's median of +17.4% is not reproduced: counting each cluster
        from its first day gives +14.2% (the median within each cluster gives +20.5%); the page uses the first day."""
        import market_history as M
        spx = load("_GSPC_long1950")
        cal = [d for d in sorted(spx) if d <= dt.date(2026, 12, 3)]
        px = [spx[d] for d in cal]
        vix = M.on_cal(load("_VIX_hist"), cal)
        dd = M.drawdown(px)
        idx = [i for i, (v, d) in enumerate(zip(vix, dd)) if M.isnum(v) and v >= 30 and M.isnum(d) and -20 <= d <= -8]
        firsts = M.cluster_firsts(idx, 252)
        f12 = [px[i + 252] / px[i] - 1 for i in firsts if i + 252 < len(px)]
        self.assertEqual(len(firsts), 10)
        self.assertEqual(sum(x > 0 for x in f12), 7)
        self.assertEqual(len(f12), 10)
        self.assertAlmostEqual(statistics.median(f12) * 100, 14.2, delta=0.1)
        # the day-weighted figure the page used to lead with
        allf = [px[i + 252] / px[i] - 1 for i in idx if i + 252 < len(px)]
        self.assertAlmostEqual(statistics.median(allf) * 100, 27.6, delta=0.2)

    def test_b_per_episode_further_fall(self):
        """(b) S&P sell-offs since 1990: each episode once gives a median further fall of -2.8%, low within 5 days in 12 of 23."""
        import build_data as B
        spx = {d: v for d, v in load("_GSPC_long1950").items() if dt.date(1990, 1, 1) <= d <= dt.date(2026, 12, 3)}
        m = B.macro_bottom_stats(spx, load("_VIX_hist"), load("FRED_BAA10Y"), load("FRED_BAMLH0A0HYM2"))
        e = m["all_episodes"]
        self.assertEqual(e["extra_median_pct"], -2.8)
        self.assertEqual((e["low_within_5d"], e["episodes"]), (12, 23))
        self.assertEqual((m["ep_extra_median_pct"], m["ep_low_within_5d"], m["ep_count"]), (-2.8, 12, 23))  # shown beside the headline
        self.assertEqual(m["base_extra_pct"], -4.1)  # the day-weighted headline is unchanged


class Strategies(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spy, cls.gspc = bs.daily("SPY"), load("_GSPC_long1950")
        cls.fund3 = bs.leveraged(cls.spy, 3, 0.0091, _TB)
        cls.px_eq, cls.px_info = bs.trend_daily(cls.gspc, cls.fund3, _TB)
        cls.tr_eq, cls.tr_info = bs.trend_daily(cls.spy, cls.fund3, _TB)

    def test_c_daily_drawdowns(self):
        """(c) Worst drops from daily closes: the 3x daily 200-day rule (the price-index line this lab uses) about -64% over
        1993-2026 (review: -63.9%; the month-end figure was -60%), the total-return line about -59%, SPY about -55%."""
        a, b = dt.date(1993, 1, 29), dt.date(2026, 11, 30)
        self.assertAlmostEqual(max_dd(self.px_eq, a, b), -63.9, delta=1.0)
        self.assertAlmostEqual(max_dd(self.tr_eq, a, b), -59.0, delta=1.5)
        self.assertAlmostEqual(max_dd(self.spy, a, b), -55.2, delta=0.5)
        # stats() reports the daily figure when given the daily path, and keeps the month-end one beside it
        sim = {"rets": [], "dates": [], "turnover": [], "in_mkt": [], "weights": [], "bases": []}
        mo = bs.monthly("", self.spy)[0]
        ms = [m for m in sorted(mo) if "1993-01" <= m <= "2026-11"]
        for m0, m1 in zip(ms, ms[1:]):
            sim["rets"].append(mo[m1] / mo[m0] - 1); sim["dates"].append(m1); sim["turnover"].append(0.0)
            sim["in_mkt"].append(1.0); sim["weights"].append({"SPY": 1.0}); sim["bases"].append(m0)
        marks = bs.daily_marks(sim, bs.by_month({"SPY": self.spy}), _TB)
        st, _ = bs.stats(sim["rets"], sim["dates"], _TB, None, marks)
        self.assertEqual(st["dd_basis"], "daily")
        self.assertLess(st["max_dd_pct"], st["max_dd_month_end_pct"])
        self.assertAlmostEqual(st["max_dd_pct"], -55, delta=1)

    def test_d_signal_source_label(self):
        """(d) The signal series is an explicit setting, and the label shown matches it."""
        self.assertEqual(bs.SIGNAL_SOURCE, "price")  # a close variant of Gayed and Bilello, who used total return
        self.assertEqual(bs.signal_series("SPY")[1], bs.SIGNAL_LABEL["price"])
        self.assertEqual(bs.signal_series("SPY", "total_return")[1], bs.SIGNAL_LABEL["total_return"])
        s = json.loads((ROOT / "data" / "strategies.json").read_text())["rows"][0]
        if "signal_source" in s:
            self.assertEqual(s["signal_label"], bs.SIGNAL_LABEL[s["signal_source"]])
            self.assertEqual(s["checks"]["lev3_200d"][0]["symbol"], bs.SIGNAL_LABEL[s["signal_source"]])
            how = next(r["how"] for r in s["strategies"] if r["key"] == "lev3_200d")
            self.assertNotIn("as published", how)  # it is not the paper's exact series

    def test_e_out_of_sample_dates(self):
        """(e) No rule's out-of-sample start is earlier than the publication of the exact version being run."""
        for k, (start, _) in bs.PUBLISHED.items():
            self.assertIn(k, bs.VERSION_DATE, k)
            self.assertGreaterEqual(start, bs.VERSION_DATE[k], f"{k}: out of sample from {start}, version published {bs.VERSION_DATE[k]}")
        self.assertGreaterEqual(bs.PUBLISHED["laoer_tqqq"][0], "2026-03")

    def test_f_tracking_error(self):
        """(f) The rebuilt leveraged funds stay within the stated tolerance of real UPRO and TQQQ."""
        rows = bs.leverage_check(_TB)
        self.assertEqual({r["fund"] for r in rows}, {"UPRO", "TQQQ"})
        for r in rows:
            self.assertLess(r["tracking_error_pct"], bs.TRACKING_TOLERANCE["tracking_error_pct"], r)
            self.assertLessEqual(abs(r["real_cagr_pct"] - r["model_cagr_pct"]), bs.TRACKING_TOLERANCE["cagr_gap_pct"], r)
            self.assertGreater(r["daily_corr"], 0.99)

    def test_g_execution_sensitivities(self):
        """(g) The 3x daily rule (price-index line, the version the review replicated): acting one day later and paying
        0.30% a switch. This model gives 15.5% -> 13.3% and 13.9% a year (1993-02 to 2026-11); the review's own model gave
        15.9% -> 13.7% and 14.4%. The level differs by about 0.4 points between models; the cost of each change agrees."""
        base = month_end_cagr(self.px_eq, "1993-02", "2026-11")
        late = month_end_cagr(bs.trend_daily(self.gspc, self.fund3, _TB, delay=2)[0], "1993-02", "2026-11")
        dear = month_end_cagr(bs.trend_daily(self.gspc, self.fund3, _TB, cost=0.003)[0], "1993-02", "2026-11")
        self.assertAlmostEqual(base, 15.5, delta=0.2)
        self.assertAlmostEqual(late, 13.3, delta=0.2)
        self.assertAlmostEqual(dear, 13.9, delta=0.2)
        self.assertAlmostEqual(base - late, 15.9 - 13.7, delta=0.3)
        self.assertAlmostEqual(base - dear, 15.9 - 14.4, delta=0.3)

    def test_h_signal_variants_1951_1992(self):
        """(h) 1951-1992: the price-index line (used here) and the total-return line (the paper's) each reproduce their
        result. They exit on different days around October 19, 1987: worst drop about -47% vs -80% at 3x."""
        pre = bs.before_etfs(_TB)
        self.assertAlmostEqual(pre["lev3_200d"]["max_dd_pct"], -47, delta=1.5)
        self.assertAlmostEqual(pre["lev3_200d"]["late_exit"]["max_dd_pct"], -80, delta=1.5)
        self.assertAlmostEqual(pre["lev3_200d"]["late_exit"]["worst_month_pct"], -74.4, delta=0.5)
        self.assertGreater(pre["lev3_200d"]["cagr_pct"], pre["lev3_200d"]["index_cagr_pct"])
        self.assertGreater(pre["lev3_200d"]["late_exit"]["cagr_pct"], pre["lev3_200d"]["index_cagr_pct"])

    def test_i_ledger_reconciles(self):
        """(i) A daily rule's ledger reconciles with its equity curve; exposure is below 100% for the 200-day rules."""
        gross, _ = bs.trend_daily(self.spy, self.fund3, _TB, cost=0.0)
        led = self.tr_info["ledger"]
        last = max(gross)
        self.assertAlmostEqual(self.tr_eq[last] / gross[last], (1 - bs.COST) ** led["switches"], places=9)
        st = bs.ledger_stats(led, "1993-02", "2026-11")
        self.assertLess(st["in_market_pct"], 100)
        self.assertEqual(st["in_market_pct"] + st["tbills_pct"], 100)
        days = [d for d in led["pos"] if "1993-02" <= bs._ym(d) <= "2026-11"]
        self.assertEqual(st["in_market_pct"], round(sum(led["pos"][d] for d in days) / len(days) * 100))
        self.assertGreater(st["avg_turnover_pct"], 0)
        # switches seen in the curve: each one is a day the rule moved between the fund and T-bills
        self.assertEqual(st["switches"], sum(1 for d, _ in led["trades"] if "1993-02" <= bs._ym(d) <= "2026-11"))
        s = json.loads((ROOT / "data" / "strategies.json").read_text())["rows"][0]
        for r in s["strategies"]:
            if r["key"] in ("lev2_200d", "lev3_200d", "tqqq_200d", "laoer_tqqq"):
                self.assertLess(r["full"]["in_market_pct"], 100, r["key"])
                self.assertGreater(r["avg_turnover_pct"] or 0, 0, r["key"])


class Health(unittest.TestCase):
    def test_j_failed_build_is_degraded(self):
        """(j) A failed build that leaves a fresh prior file in place shows as degraded, not healthy."""
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            shutil.copytree(ROOT / "data", data, ignore=shutil.ignore_patterns("fund", "history", "build_status.json"))
            env = {**os.environ, "BUILD_STATUS_FILE": str(data / "build_status.json")}
            out = data / "strategies.json"  # a fresh prior artifact
            os.utime(out)
            args = [sys.executable, str(ROOT / "scripts" / "health_check.py"), "--data", str(data), "--as-of", "2026-12-04T01:00Z"]
            subprocess.run(args, env=env, capture_output=True)
            before = json.loads((data / "health.json").read_text())["rows"][0]
            self.assertEqual(before["degraded"], [])
            code = subprocess.run([sys.executable, str(ROOT / "scripts" / "run_step.py"), "strategies", "--out", str(out), "--",
                                   sys.executable, "-c", "raise SystemExit(3)"], env=env, capture_output=True).returncode
            self.assertEqual(code, 3)
            st = json.loads((data / "build_status.json").read_text())["rows"][0]
            self.assertEqual((st["component"], st["ok"], st["using_previous_artifact"]), ("strategies", False, True))
            r = subprocess.run(args, env=env, capture_output=True, text=True)
            after = json.loads((data / "health.json").read_text())["rows"][0]
            self.assertEqual(after["degraded"], ["strategies"])
            self.assertFalse(after["ok"])
            self.assertEqual(r.returncode, 1)
            # a successful rerun clears it
            subprocess.run([sys.executable, str(ROOT / "scripts" / "run_step.py"), "strategies", "--out", str(out), "--",
                            sys.executable, "-c", f"import os; os.utime({str(out)!r})"], env=env, capture_output=True)
            subprocess.run(args, env=env, capture_output=True)
            self.assertEqual(json.loads((data / "health.json").read_text())["rows"][0]["degraded"], [])

    def test_j2_exit_zero_without_rewrite_is_degraded(self):
        """A builder that exits 0 but skips writing its declared output (e.g. 'price history missing; skipping') counts as failed."""
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "x.json"; out.write_text("{}")
            os.utime(out, (0, 0))
            env = {**os.environ, "BUILD_STATUS_FILE": str(Path(tmp) / "status.json")}
            subprocess.run([sys.executable, str(ROOT / "scripts" / "run_step.py"), "x", "--out", str(out), "--", sys.executable, "-c", "pass"], env=env)
            row = json.loads((Path(tmp) / "status.json").read_text())["rows"][0]
            self.assertFalse(row["ok"])
            self.assertTrue(row["using_previous_artifact"])


class Tqqq(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import build_tqqq_entry as E
        cls.E = E
        cls.tmp = tempfile.TemporaryDirectory()
        E.OUT = Path(cls.tmp.name) / "tqqq_entry.json"
        E.main()
        cls.row = json.loads(E.OUT.read_text())["rows"][0]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_l_per_episode_buckets(self):
        """(l) Both windows are built; per-fall medians reproduce (QQQ 10-20% off its 1-year high, as on Dec 3)."""
        reb = next(b for b in self.row["buckets"]["rebuilt"] if b["name"] == "10–20% off")
        real = next(b for b in self.row["buckets"]["real"] if b["name"] == "10–20% off")
        self.assertTrue(reb["is_now"])
        self.assertEqual(reb["episodes"]["falls"], 31)
        self.assertEqual((reb["episodes"]["y1"]["median_pct"], reb["episodes"]["y1"]["gained"], reb["episodes"]["y1"]["of"]), (47.9, 22, 28))
        self.assertEqual((real["episodes"]["y1"]["median_pct"], real["episodes"]["y1"]["gained"], real["episodes"]["y1"]["of"]), (66.4, 16, 17))
        self.assertEqual(reb["y1"]["worst_pct"], -99.2)  # worst from any day, shown in the same sentence as the median
        # the day-weighted figures the review flagged, kept only as a secondary view
        self.assertEqual((real["y1"]["median_pct"], real["y1"]["gained_pct"], real["y1"]["n"]), (89.7, 82, 352))

    def test_p_entry_rule_halves(self):
        """(p) Entry rules: both halves stored with their split; none described as beating monthly when it does not."""
        R = self.row["rules"]
        d = R["dip10"]
        self.assertEqual((d["real"]["vs_monthly_pct"], d["rebuilt"]["vs_monthly_pct"]), (1.6, 1.9))
        self.assertEqual((d["half1"]["vs_monthly_pct"], d["half2"]["vs_monthly_pct"]), (5.1, -25.7))
        self.assertEqual((d["half1"]["from"], d["half1"]["to"], d["half2"]["from"]), ("1999-03-10", "2013-01-18", "2013-01-22"))
        self.assertFalse(d["beats_monthly"])
        self.assertEqual((d["rolling5"]["ahead_pct"], d["rolling5"]["windows"]), (68, 91))
        for k, v in R.items():
            if k not in ("monthly", "hindsight"):
                self.assertEqual(v["beats_monthly"], all(v[w]["vs_monthly_pct"] > 0 for w in ("real", "half1", "half2")) and v["rolling5"]["ahead_pct"] >= 60, k)
        # hindsight is a true ceiling in every window
        for w in ("real", "rebuilt", "half1", "half2"):
            self.assertEqual(max(R, key=lambda k: R[k][w]["per_dollar"]), "hindsight", w)

    def test_p_whipsaws(self):
        """(p) The TQQQ exit rule's whipsaw count reproduces (exit, then re-entry within 63 trading days at a higher QQQ close)."""
        qqq, real = bs.daily("QQQ"), bs.daily("TQQQ")
        syn = bs.leveraged(qqq, 3, 0.0084, _TB)
        first = min(d for d in real if d in syn); k = syn[first] / real[first]
        tq = {d: (v if d < first else real[d] * k) for d, v in syn.items() if d < first or d in real}
        ds = sorted(d for d in tq if d in qqq and d <= dt.date(2026, 12, 3))
        _, info = bs.trend_daily({d: qqq[d] for d in ds}, {d: tq[d] for d in ds}, _TB)
        st = bs.ledger_stats(info["ledger"], bs._ym(ds[0]), bs._ym(ds[-1]))
        self.assertEqual(st["whipsaws"]["count"], 64)
        self.assertEqual(st["switches"], 190)
        for w in info["ledger"]["whipsaws"]:  # each one meets the definition
            self.assertGreater(w["index_pct"], 0)


class Ratings(unittest.TestCase):
    def test_o_within_sector_t_stored(self):
        """(o) The within-sector t-statistic is stored next to the headline t for the passing rule."""
        d = json.loads((ROOT / "data" / "candidates_backtest.json").read_text())["rows"][0]["rules"]
        for r in d.values():
            if r.get("works"):
                self.assertIsNotNone(r["robust"]["within_sector_t"])


class CryptoCycle(unittest.TestCase):
    # (q) two synthetic cycles: 100 -> 20 (-80%) after 300 days, 200 -> 50 (-75%) after 360 days, now 400 and falling
    def test_cycles_zone_window(self):
        import datetime as dt
        import build_data as B
        d0, path = dt.date(2015, 1, 1), []
        def leg(a, b, n): path.extend(a + (b - a) * i / n for i in range(n))
        leg(50, 100, 60); leg(100, 20, 300); leg(20, 200, 500); leg(200, 50, 360); leg(50, 400, 600); leg(400, 300, 100)
        closes = {d0 + dt.timedelta(days=i): v for i, v in enumerate(path)}
        y = B.crypto_cycle("TEST-USD", closes)
        self.assertEqual([c["fall_pct"] for c in y["cycles"]], [-80.0, -75.0])
        self.assertEqual([c["days_to_low"] for c in y["cycles"]], [300, 360])
        self.assertAlmostEqual(y["zone"]["low_price"], 80.0, places=1)
        self.assertAlmostEqual(y["zone"]["high_price"], 100.0, places=1)
        self.assertNotIn("trend_price", y["zone"])  # two cycles: no trend line
        self.assertEqual(y["current"]["peak"], 400.0)
        self.assertIsNone(B.crypto_cycle("TEST-USD", {d: v for d, v in closes.items() if d < d0 + dt.timedelta(days=700)}))


class FomcStatement(unittest.TestCase):
    """(r) the FOMC statement parser reads the decision, the size, the range, the vote and the dissents."""

    def test_parse(self):
        import build_cross_asset as C
        held = C.parse_statement("approved the following statement for release by a 10 – 2 vote: The Committee decided to maintain the target range for the "
                                 "federal funds rate at 3-3/4 to 4 percent, in support of ... Voting against the monetary policy action were Lisa D. Cook and "
                                 "Beth M. Hammack, who preferred to raise the target range for the federal funds rate by 1/4 percentage point at this meeting.")
        self.assertEqual((held["action"], held["change_pts"], held["low"], held["high"], held["votes_for"], held["votes_against"]), ("held", 0.0, 3.75, 4.0, 10, 2))
        self.assertEqual(held["dissent"]["who"], "Lisa D. Cook and Beth M. Hammack")
        cut = C.parse_statement("by a 12 – 0 vote: The Committee decided to lower the target range for the federal funds rate by 1/2 percentage point to 4-3/4 to 5 percent.")
        self.assertEqual((cut["action"], cut["change_pts"], cut["low"], cut["high"], cut["dissent"]), ("lowered", -0.5, 4.75, 5.0, None))
        self.assertIsNone(C.parse_statement("Minutes of the Federal Open Market Committee"))


if __name__ == "__main__":
    unittest.main()
