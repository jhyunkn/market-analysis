"""Regression tests for the Dec 13 2026 fixes. Each test reproduces the case that went wrong, so it fails if the bug
comes back. Run: python3 -m unittest discover -s tests -v (no network needed).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_buyzone as BZ  # noqa: E402
import build_fundamentals as BF  # noqa: E402
import build_data as B  # noqa: E402
import build_street as SB  # noqa: E402
import build_sec_events as SE  # noqa: E402
import build_ratings as BR  # noqa: E402
import macro_regime as MR  # noqa: E402
import validate_extra as V  # noqa: E402
import fred_store as FS  # noqa: E402
import sec_form4 as F4  # noqa: E402
import build_flows as BFL  # noqa: E402


class FedFunds(unittest.TestCase):
    """Dec 2026: a hike on Dec 10 was hidden by averaging the month (3.915 average vs 4.14 after the hike)."""

    def daily(self):
        d, out, day = dt.date(2026, 6, 1), {}, dt.timedelta(days=1)
        while d <= dt.date(2026, 12, 11):
            out[d] = 3.63 if d < dt.date(2026, 9, 17) else 3.88 if d < dt.date(2026, 12, 10) else 4.14
            d += day
        return out

    def test_month_end_value_sees_a_mid_month_hike(self):
        m = MR.monthly(self.daily(), "last")
        k = max(m)
        self.assertAlmostEqual(m[k], 4.14)
        self.assertGreaterEqual(m[k] - m[k - 3], 0.2)  # the rule's 3-month trigger fires
        avg = MR.monthly(self.daily(), "mean")
        self.assertLess(avg[k] - avg[k - 3], 0.2)  # the old averaged value would have missed it

    def test_last_move_date(self):
        d, size = MR.last_fed_move(self.daily())
        self.assertEqual(d, dt.date(2026, 12, 10))
        self.assertAlmostEqual(size, 0.26)


class Takeover(unittest.TestCase):
    """Dec 2026: MOD traded pinned at about $253 on a buyout while the page analysed its trend."""

    def noisy(self, n=200, seed=1, vol=0.03):
        r, p, out = random.Random(seed), 100.0, []
        for _ in range(n):
            p *= 1 + r.gauss(0, vol)
            out.append(p)
        return out

    def test_pinned_after_a_jump_is_flagged(self):
        c = self.noisy() + [0]
        c[-1] = c[-2]
        c = c[:-1] + [c[-1] * 1.33, c[-1] * 1.75, c[-1] * 1.758, c[-1] * 1.758]
        pin = B.pinned_after_jump(c)
        self.assertIsNotNone(pin)
        self.assertGreaterEqual(pin["days"], 3)

    def test_a_jump_that_keeps_moving_is_not_flagged(self):
        c = self.noisy(seed=2)
        c += [c[-1] * 1.4, c[-1] * 1.4 * 1.05, c[-1] * 1.4 * 0.97, c[-1] * 1.4 * 1.04]
        self.assertIsNone(B.pinned_after_jump(c))

    def test_ordinary_volatile_stock_is_not_flagged(self):
        for seed in range(30):
            c = self.noisy(n=400, seed=seed, vol=0.05)
            self.assertIsNone(B.pinned_after_jump(c), seed)


class Ratings(unittest.TestCase):
    """Dec 2026: one analyst passed the '60%+ analysts Buy' check, and unknown checks hid a clearly Weak rating."""

    def test_rating_stays_weak_when_unknowns_cannot_change_it(self):
        self.assertEqual(BR.rate(0, 8, 5), "Weak")  # even if all 3 unknowns passed: 3 of 8, still Weak

    def test_not_enough_data_when_unknowns_could_change_it(self):
        self.assertEqual(BR.rate(3, 8, 5), "Not enough data")  # 3 known passes + 3 unknown could reach Good

    def test_known_checks_grade_normally(self):
        self.assertEqual(BR.rate(8, 8, 8), "Strong")
        self.assertEqual(BR.rate(7, 8, 8), "Good")


class FundIndex(unittest.TestCase):
    """Dec 2026: real small companies were rejected as 'broken share counts', freezing valuations at Dec 5."""

    def index(self, extra=None):
        st = {f"S{i}": {"mcap_b": 50.0 + i, "price": 100.0} for i in range(150)}
        st["AAPL"] = {"mcap_b": 4000.0, "price": 300.0}
        st.update({f"TINY{i}": {"mcap_b": 0.005 * (i + 1), "price": 0.35} for i in range(10)})  # real micro caps
        st.update(extra or {})
        return {"rows": [{"stocks": st, "test": {"passed": False, "months": 143}}]}

    def test_real_small_companies_pass(self):
        V.check_fund(self.index())

    def test_impossible_share_count_fails(self):
        with self.assertRaises(AssertionError):
            V.check_fund(self.index({"BROKEN": {"mcap_b": 0.00001, "price": 500.0}}))  # 20 shares


class BuyZone(unittest.TestCase):
    """Dec 2026: buy price vs time odds. The window minimum must be exact, and broken odds must be caught."""

    def test_future_min_matches_brute_force(self):
        r = random.Random(7)
        lo = [r.uniform(50, 150) for _ in range(300)]
        for H in (1, 5, 21):
            got = BZ.future_min(lo, H)
            for i in range(len(lo)):
                want = min(lo[i + 1:i + H + 1]) if i + H < len(lo) else None
                self.assertEqual(got[i], want, (H, i))

    def sample(self):
        lv = lambda pct, p: {"pct": pct, "price": 100 * (1 - pct / 100), "p": dict(zip(("5", "10", "21", "42", "63", "126"), p)),
                             "windows": {"a": p[1], "b": p[2] - p[1], "c": p[4] - p[2], "d": p[5] - p[4], "e": 1 - p[5]},
                             "range": {"21": [max(p[2] - .05, 0), min(p[2] + .05, 1)]}}
        row = {"close": 100.0, "vol_daily_pct": 2.0, "levels": [lv(3, [.4, .5, .6, .7, .75, .8]), lv(5, [.2, .3, .4, .5, .6, .7])],
               "odds_price": {"21": {"25": 90.0, "50": 95.0, "75": 98.0}}}
        cal = [{"predicted": 50.0, "actual": 49.0, "n": 100}]
        return {"rows": {f"S{i}": json.loads(json.dumps(row)) for i in range(200)},
                "track_record": {"21": {"calibration": cal, "brier_model": 0.15, "brier_own_history": 0.16,
                                        "by_band": [{"from": 40, "to": 60, "low": -5.0, "high": 5.0, "typical": 4.0}]}}}

    def test_good_file_passes(self):
        V.check_buyzone(self.sample())

    def test_odds_falling_with_time_fail(self):
        d = self.sample()
        d["rows"]["S0"]["levels"][0]["p"]["126"] = 0.1
        with self.assertRaises(AssertionError):
            V.check_buyzone(d)

    def test_deeper_order_with_better_odds_fails(self):
        d = self.sample()
        d["rows"]["S0"]["levels"][1]["p"] = d["rows"]["S0"]["levels"][0]["p"] | {"126": 0.9}
        with self.assertRaises(AssertionError):
            V.check_buyzone(d)

    def test_broken_confidence_range_fails(self):
        d = self.sample()
        d["rows"]["S0"]["levels"][0]["range"]["21"] = [0.7, 0.5]
        with self.assertRaises(AssertionError):
            V.check_buyzone(d)

    def test_band_lookup_keeps_odds_inside_0_1(self):
        track = {"21": {"by_band": [{"from": 80, "to": 100, "low": -3.0, "high": 6.0}]}}
        self.assertEqual(BZ.band_range(track, 21, 0.97), [0.94, 1.0])

    def test_miscalibrated_model_fails(self):
        d = self.sample()
        d["track_record"]["21"]["calibration"] = [{"predicted": 50.0, "actual": 35.0, "n": 100}]
        with self.assertRaises(AssertionError):
            V.check_buyzone(d)


class Street(unittest.TestCase):
    """Dec 2026: bank rating changes parsed from headlines. Each case is a real headline that was misread at first."""

    def p(self, title, sym, name):
        return SB.parse(title, sym, name)

    def test_bank_stock_not_credited_with_its_own_calls(self):
        self.assertIsNone(self.p("JPMorgan Just Cut Its Hims & Hers Target From $24 to $16", "JPM", "JPMorgan Chase & Co."))
        self.assertIsNone(self.p("Bank of America Raises Its Visa Target to $500", "BAC", "Bank of America Corp"))

    def test_multi_company_headline_uses_this_companys_clause(self):
        self.assertEqual(self.p("Jefferies cuts CSX, Canadian Pacific Kansas City to Hold, upgrades Landstar", "CSX", "CSX Corp")["action"], "downgrade")
        a = self.p("JPMorgan cuts FIS to Underweight, upgrades ADP to Neutral", "ADP", "Automatic Data Processing")
        self.assertEqual((a["action"], a["rating"]), ("upgrade", "Neutral"))

    def test_initiatives_is_not_initiating_coverage(self):
        self.assertIsNone(self.p("Chipotle Mexican Grill Sales Initiatives Could Lift Growth Next Year, UBS Says", "CMG", "Chipotle Mexican Grill"))

    def test_target_direction_both_word_orders(self):
        a = self.p("UBS Just Cut Its NuScale Target From $6 to $2.80", "SMR", "NuScale Power")
        self.assertEqual((a["action"], a["target_from"], a["target"]), ("target down", 6.0, 2.8))
        a = self.p("Barclays Adjusts Adobe Price Target to $215 From $255", "ADBE", "Adobe Inc")
        self.assertEqual((a["action"], a["target_from"], a["target"]), ("target down", 255.0, 215.0))

    def test_upgrade_with_ratings(self):
        a = self.p("Morgan Stanley Upgrades Freeport-McMoRan to Overweight From Equalweight, Price Target is $70", "FCX", "Freeport-McMoRan")
        self.assertEqual((a["broker"], a["action"], a["rating"], a["from"], a["target"]), ("Morgan Stanley", "upgrade", "Overweight", "Equalweight", 70.0))


class SecEvents(unittest.TestCase):
    """Dec 2026: Nvidia's CEO left and returned, and its October-quarter 10-Q was not on file by mid-December."""

    def sub(self, forms, dates, items, periods, fye="0125"):
        return {"fiscalYearEnd": fye, "filings": {"recent": {"form": forms, "filingDate": dates, "items": items, "reportDate": periods,
                                                             "accessionNumber": [f"0000000000-26-{i:06d}" for i in range(len(forms))]}}}

    def test_late_quarterly_report_and_officer_change_flagged(self):
        r = SE.events(self.sub(["8-K", "10-Q"], ["2026-11-23", "2026-08-26"], ["5.02,9.01", ""], ["", "2026-07-26"]), 1, dt.date(2026, 12, 13))
        self.assertIsNotNone(r["late"])
        self.assertEqual([e["level"] for e in r["events"]], ["red", "watch"])

    def test_on_time_report_not_flagged(self):
        r = SE.events(self.sub(["10-Q"], ["2026-11-20"], [""], ["2026-10-25"]), 1, dt.date(2026, 12, 13))
        self.assertIsNone(r["late"])

    def test_annual_report_gets_its_longer_deadline(self):
        # quarter ended Oct 25 was filed; the next period (Jan 25) is the fiscal year end: 10-K not late on Mar 20
        r = SE.events(self.sub(["10-Q"], ["2026-11-20"], [""], ["2026-10-25"]), 1, dt.date(2027, 3, 20))
        self.assertIsNone(r["late"])

    def test_late_notice_then_report_is_not_an_open_red_flag(self):
        # Nvidia: NT 10-Q on Dec 4, the 10-Q itself on Dec 9
        r = SE.events(self.sub(["10-Q", "NT 10-Q"], ["2026-12-09", "2026-12-04"], ["", ""], ["2026-10-25", ""]), 1, dt.date(2026, 12, 14))
        self.assertEqual((r["red"], r["events"][0]["level"]), (0, "watch"))
        self.assertIn("late", r["events"][0]["what"])

    def test_listing_notice_is_watch_not_red(self):
        r = SE.events(self.sub(["8-K"], ["2026-12-01"], ["3.01"], [""]), 1, dt.date(2026, 12, 13))
        self.assertEqual((r["red"], r["watch"]), (0, 1))

    def test_restatement_is_red(self):
        r = SE.events(self.sub(["8-K"], ["2026-12-01"], ["4.02"], [""]), 1, dt.date(2026, 12, 13))
        self.assertEqual(r["red"], 1)


class TinyCompanyValue(unittest.TestCase):
    """Dec 11-17 2026: AIFC (about $20M) saved as mcap_b 0.0, implied 0 shares and froze the business-figures file."""

    def test_small_company_keeps_a_market_value(self):
        mc = BF.billions(2.04e7)
        self.assertGreater(mc, 0)
        shares = mc * 1e9 / 1.75
        self.assertTrue(2e5 < shares < 3e10)

    def test_validator_accepts_it(self):
        st = {s: {"mcap_b": 3000.0, "price": 200.0} for s in ("AAPL", "MSFT")}
        st.update({f"X{i}": {"mcap_b": 50.0, "price": 50.0} for i in range(150)})
        st["AIFC"] = {"mcap_b": BF.billions(2.04e7), "price": 1.75}
        V.check_fund({"rows": [{"stocks": st, "test": {"passed": False, "months": 120}}]})
        st["AIFC"]["mcap_b"] = round(2.04e7 / 1e9, 1)  # the old rounding must still be caught
        with self.assertRaises(AssertionError):
            V.check_fund({"rows": [{"stocks": st, "test": {"passed": False, "months": 120}}]})


class OneBadShareCount(unittest.TestCase):
    """Dec 18 2026: LOAR's SEC share count was ~1000x too big; the builder must drop that stock, not ship it."""

    def test_flags_loar_like_count(self):
        self.assertIsNotNone(BF.implausible_shares({"mcap_b": 7_700_000.0, "price": 80.4}))
        self.assertIsNone(BF.implausible_shares({"mcap_b": 7.7, "price": 80.4}))
        self.assertIsNone(BF.implausible_shares({"mcap_b": BF.billions(2.04e7), "price": 1.75}))


class ExtraBuyNeedsBothHalves(unittest.TestCase):
    """The extra-buy card says yes only on beats_monthly; a rule that lost one half (dip10: -25.7% in 2013-26) must not get it."""

    def test_flag_without_both_halves_fails(self):
        d = json.loads((ROOT / "data" / "tqqq_entry.json").read_text())
        V.check_entry(d)
        d["rows"][0]["rules"]["dip10"]["beats_monthly"] = True
        d["rows"][0]["rules"]["dip10"]["half2"]["vs_monthly_pct"] = -25.7
        with self.assertRaises(AssertionError):
            V.check_entry(d)


class FredOutage(unittest.TestCase):
    """Dec 18 2026: FRED refused GitHub's runners (403), every T-bill and rate series came back empty, and the TQQQ lab,
    the dip-rule check and the strategy lab all stopped rebuilding. FRED being down must fall back, never empty."""

    def setUp(self):
        import tempfile
        self.tmp = Path(tempfile.mkdtemp())
        self.saved = (FS.STORE, FS.SEED, FS.STATUS, FS.DOWN, FS._fred, FS._treasury, FS._nyfed, FS._yahoo_adj)
        FS._yahoo_adj = lambda symbol, since: {}  # no fund prices unless a test supplies them
        FS.STORE, FS.SEED, FS.STATUS = self.tmp / "store", self.tmp / "seed", self.tmp / "rates_status.json"
        FS.DOWN = FS.STORE / "_fred_down"
        FS.SEED.mkdir(parents=True)
        import gzip
        (FS.SEED / "TB3MS.json.gz").write_bytes(gzip.compress(json.dumps({"2026-10-01": 4.0, "2026-11-01": 4.1}).encode()))
        (FS.SEED / "BAMLH0A0HYM2.json.gz").write_bytes(gzip.compress(json.dumps({"2026-12-10": 3.76}).encode()))
        FS._fred = lambda series: None  # FRED down
        FS._nyfed = lambda series, since: {"2026-12-17": 4.14}
        (FS.SEED / "DFF.json.gz").write_bytes(gzip.compress(json.dumps({"2026-12-10": 4.12}).encode()))
        bills = [{"Date": "12/17/2026", "13 WEEKS BANK DISCOUNT": "4.29"}, {"Date": "12/18/2026", "13 WEEKS BANK DISCOUNT": "4.31"}]
        par = [{"Date": "12/18/2026", "10 Yr": "4.98", "3 Mo": "4.42"}]
        FS._treasury = lambda kind, year: bills if kind == "daily_treasury_bill_rates" else par if kind == "daily_treasury_yield_curve" else []

    def tearDown(self):
        FS.STORE, FS.SEED, FS.STATUS, FS.DOWN, FS._fred, FS._treasury, FS._nyfed, FS._yahoo_adj = self.saved

    def test_tbills_come_from_treasury(self):
        tb = FS.get("TB3MS")
        self.assertEqual(tb["2026-10-01"], 4.0)          # history kept from the last good copy
        self.assertEqual(tb["2026-12-01"], 4.3)          # this month from Treasury's 13-week rate
        self.assertEqual(json.loads(FS.STATUS.read_text())["series"]["TB3MS"]["source"], "Treasury")

    def test_fed_funds_from_new_york_fed(self):
        # Dec 19: Fed funds stuck at Dec 10 failed the consistency check and froze the business figures
        self.assertEqual(max(FS.get("DFF")), "2026-12-17")

    def test_spread_is_computed(self):
        self.assertAlmostEqual(FS.get("T10Y3M")["2026-12-18"], 0.56)

    def test_series_without_backup_keeps_last_copy(self):
        self.assertEqual(FS.get("BAMLH0A0HYM2"), {"2026-12-10": 3.76})
        self.assertEqual(json.loads(FS.STATUS.read_text())["series"]["BAMLH0A0HYM2"]["source"], "last good copy")

    def test_credit_spread_carried_forward_as_labelled_estimate(self):
        # Dec 19: the high-yield spread sat at Dec 10 for days; it is carried forward from HYG vs IEF, labelled, never saved
        px = {"HYG": {"2026-12-10": 100.0, "2026-12-18": 100.5}, "IEF": {"2026-12-10": 100.0, "2026-12-18": 100.0}}
        FS._yahoo_adj = lambda symbol, since: px[symbol]
        v = FS.get("BAMLH0A0HYM2")
        self.assertLess(v["2026-12-18"], 3.76)  # high-yield beat Treasuries: the spread narrowed
        self.assertAlmostEqual(v["2026-12-18"], round(3.76 - (0.005 - 0.0376 * 8 / 365) / 3.2 * 100, 2))
        st = json.loads(FS.STATUS.read_text())["series"]["BAMLH0A0HYM2"]
        self.assertEqual((st["official_last"], st["last"]), ("2026-12-10", "2026-12-18"))
        self.assertIn("estimate", st["source"])
        self.assertFalse((FS.STORE / "BAMLH0A0HYM2.json").exists())  # the estimate never replaces the official copy


class SourcesThatAnswerGitHub(unittest.TestCase):
    """Dec 21 2026: FRED's CSV and Nasdaq's API both stopped answering GitHub's servers; claims, sentiment, CPI and jobs
    froze for weeks while the page still looked current, and analyst targets and option ranges stopped at Dec 17."""

    def setUp(self):
        import tempfile
        self.tmp = Path(tempfile.mkdtemp())
        self.saved = (FS.STORE, FS.SEED, FS.STATUS, FS.DOWN, FS._fred, FS._bls, FS._umich, FS._get, dict(os.environ))
        FS.STORE, FS.SEED, FS.STATUS = self.tmp / "store", self.tmp / "seed", self.tmp / "rates_status.json"
        FS.DOWN = FS.STORE / "_fred_down"
        FS.SEED.mkdir(parents=True)
        import gzip
        (FS.SEED / "UNRATE.json.gz").write_bytes(gzip.compress(json.dumps({"2026-09-01": 4.2, "2026-10-01": 4.1}).encode()))

    def tearDown(self):
        FS.STORE, FS.SEED, FS.STATUS, FS.DOWN, FS._fred, FS._bls, FS._umich, FS._get, env = self.saved
        os.environ.clear(); os.environ.update(env)

    def test_bls_fills_jobs_when_fred_is_down(self):
        FS._fred = lambda series: None
        FS._bls = lambda series, since: {"2026-10-01": 4.1, "2026-11-01": 4.0}
        v = FS.get("UNRATE")
        self.assertEqual((v["2026-09-01"], v["2026-11-01"]), (4.2, 4.0))  # history kept, new month added
        self.assertEqual(json.loads(FS.STATUS.read_text())["series"]["UNRATE"]["source"], "BLS")

    def test_an_older_backup_never_replaces_newer_data(self):
        FS._fred = lambda series: None
        FS._bls = lambda series, since: {"2026-08-01": 4.3}
        self.assertEqual(max(FS.get("UNRATE")), "2026-10-01")

    def test_fred_api_used_when_key_is_set(self):
        os.environ["FRED_API_KEY"] = "k"
        seen = []
        FS._get = lambda url, timeout=20, tries=2: seen.append(url) or json.dumps({"observations": [{"date": "2026-12-12", "value": "181000"}, {"date": "2026-12-05", "value": "."}]})
        self.assertEqual(FS._fred_api("ICSA"), {"2026-12-12": 181000.0})
        self.assertIn("api.stlouisfed.org", seen[0])
        del os.environ["FRED_API_KEY"]
        self.assertIsNone(FS._fred_api("ICSA"))

    def test_yahoo_estimates_match_the_nasdaq_shape(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        import yahoo
        s = {"earnings": {"earningsChart": {"quarterly": [
                {"reportedDate": {"raw": 1793664000}, "periodEndDate": {"raw": 1790726400}, "actual": {"raw": 2.1}, "estimate": {"raw": 2.0}, "surprisePct": "5.0"},
                {"reportedDate": {"raw": 1785369600}, "periodEndDate": {"raw": 1782777600}, "actual": {"raw": 2.0}, "estimate": {"raw": 1.9}, "surprisePct": "5.3"}]}},
             "earningsTrend": {"trend": [{"period": "0y", "earningsEstimate": {"avg": {"raw": 9.4}}, "epsTrend": {"current": {"raw": 9.4}, "30daysAgo": {"raw": 9.3}}, "epsRevisions": {"upLast30days": {"raw": 8}, "downLast30days": {"raw": 3}}},
                                         {"period": "+1y", "earningsEstimate": {"avg": {"raw": 10.6}}, "epsRevisions": {"upLast30days": {"raw": 5}, "downLast30days": {"raw": 1}}}]},
             "defaultKeyStatistics": {"pegRatio": {"raw": 1.8}}}
        f = yahoo.estimates(s)
        self.assertEqual(f["surprises"][0], {"date": "11/03/2026", "pct": 5.0})  # newest first, Nasdaq's MM/DD/YYYY
        self.assertEqual((f["eps_fy"], f["fy_up"], f["fy_down"], f["peg"]), ([9.4, 10.6], [8, 5], [3, 1], 1.8))
        self.assertAlmostEqual(f["est_1m_pct"], 1.08)
        self.assertEqual(yahoo.earnings_rows(s)[0]["quarter"], "Sep 2026")

    def test_options_timestamp_is_when_chains_were_read(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        import tempfile, validate_extra
        d = Path(tempfile.mkdtemp())
        (d / "forward.json").write_text(json.dumps({"rows": [{"options_at": "2026-12-21T23:10:00Z", "options": [{"at": "2026-12-17T13:18:18Z"}] * 3}]}))
        self.assertTrue(any("options_at" in p for p in validate_extra.check_consistency(d)))


class InsiderTradesFromSec(unittest.TestCase):
    """Dec 2026: Nasdaq's insider pages stopped answering scripts; insider trades now come from SEC Form 4 filings."""
    XML = b"""<?xml version="1.0"?><ownershipDocument><aff10b5One>0</aff10b5One>
<reportingOwner><reportingOwnerId><rptOwnerName>DOE JANE</rptOwnerName></reportingOwnerId>
<reportingOwnerRelationship><isDirector>0</isDirector><isOfficer>1</isOfficer><officerTitle>Chief Executive Officer</officerTitle></reportingOwnerRelationship></reportingOwner>
<nonDerivativeTable>
<nonDerivativeTransaction><transactionDate><value>2026-12-01</value></transactionDate><transactionCoding><transactionCode>P</transactionCode></transactionCoding>
<transactionAmounts><transactionShares><value>1000</value></transactionShares><transactionPricePerShare><value>50.5</value></transactionPricePerShare></transactionAmounts></nonDerivativeTransaction>
<nonDerivativeTransaction><transactionDate><value>2026-12-02</value></transactionDate><transactionCoding><transactionCode>S</transactionCode><footnoteId id="F1"/></transactionCoding>
<transactionAmounts><transactionShares><value>200</value></transactionShares><transactionPricePerShare><value>52</value></transactionPricePerShare></transactionAmounts></nonDerivativeTransaction>
<nonDerivativeTransaction><transactionDate><value>2026-12-03</value></transactionDate><transactionCoding><transactionCode>M</transactionCode></transactionCoding>
<transactionAmounts><transactionShares><value>5000</value></transactionShares><transactionPricePerShare><value>10</value></transactionPricePerShare></transactionAmounts></nonDerivativeTransaction>
</nonDerivativeTable><footnotes><footnote id="F1">Sold under a Rule 10b5-1 trading plan adopted May 1, 2026.</footnote></footnotes></ownershipDocument>"""

    def test_parse_and_count(self):
        rows = F4.parse(self.XML)
        self.assertEqual([(r["kind"], r["shares"]) for r in rows], [("buy", 1000.0), ("planned", 200.0)])  # option exercise (M) left out
        self.assertEqual(rows[0]["role"], "Chief Executive Officer")
        out = BFL.insiders(sorted(rows, key=lambda r: r["date"], reverse=True), 50.0, dt.date(2026, 12, 19))
        self.assertEqual((out["m3"]["buys"], out["m3"]["buyers"], out["m3"]["planned"], out["m3"]["sells"]), (1, 1, 1, 0))
        self.assertEqual(out["recent"][0]["type"], "Pre-planned sale")


if __name__ == "__main__":
    unittest.main()


class InputAges(unittest.TestCase):
    """Dec 19 2026: the Macro panel said Current while its credit spread and several economic series had stopped at FRED.
    The health check now dates each input against its own limit, so a panel rebuilt today from a frozen input says so."""

    def test_frozen_and_estimated_inputs_are_flagged(self):
        import tempfile, importlib
        sys.argv = [sys.argv[0]]
        HC = importlib.import_module("health_check")
        tmp = Path(tempfile.mkdtemp())
        (tmp / "rates_status.json").write_text(json.dumps({"series": {
            "DGS10": {"last": "2026-12-18", "source": "Treasury"},
            "BAMLH0A0HYM2": {"last": "2026-12-18", "official_last": "2026-12-10", "source": "estimate from HYG vs IEF prices after 2026-12-10"},
            "UMCSENT": {"last": "2026-10-01", "source": "last good copy"}}}))
        (tmp / "flows.json").write_text(json.dumps({"meta": {"oldest_read": "2026-12-18T10:00:00Z", "latest_13f_quarter": "2026-09-30"}}))
        (tmp / "forward.json").write_text(json.dumps({"rows": [{"options": [{"at": "2026-12-17T13:00:00Z"}]}]}))
        saved, HC.DATA = HC.DATA, tmp
        try:
            ins = {i["key"]: i for i in HC.input_ages(dt.date(2026, 12, 19), {"rows": [{"component": "refresh_analysts", "last_success": "2026-12-17T13:10:48Z"}]})}
        finally:
            HC.DATA = saved
        self.assertTrue(ins["treasury"]["ok"])
        self.assertFalse(ins["credit"]["ok"])
        self.assertTrue(ins["credit"]["estimated"])
        self.assertEqual(ins["credit"]["last"], "2026-12-10")  # judged on the official date, not the estimate
        self.assertFalse(ins["sentiment"]["ok"])                # an October reading is past its 60 days in December
        self.assertFalse(ins["gdpnow"]["ok"])                   # missing counts as behind, never silently dropped
        self.assertTrue(ins["analysts"]["ok"] and ins["options"]["ok"] and ins["insiders"]["ok"] and ins["13f"]["ok"])
        self.assertIn("regime", ins["credit"]["panels"])


class EveningCloseFromHeader(unittest.TestCase):
    """Dec 22 2026: in the evening Yahoo's long S&P series lacked the day's close and its header already listed the
    next session as current, so the header close was not added; two panels fell a session behind."""

    def test_close_added_when_header_points_at_next_session(self):
        import io, tempfile
        from unittest import mock
        from zoneinfo import ZoneInfo
        et = ZoneInfo("America/New_York")
        day = dt.date(2026, 12, 22)
        days = [day - dt.timedelta(days=i) for i in range(1, 400) if (day - dt.timedelta(days=i)).weekday() < 5]
        ts = [int(dt.datetime.combine(d, dt.time(9, 30), et).timestamp()) for d in sorted(days)]
        close_t = int(dt.datetime.combine(day, dt.time(16, 0), et).timestamp())
        nxt = dt.date(2026, 12, 23)
        body = {"chart": {"result": [{"timestamp": ts, "indicators": {"quote": [{"close": [100.0] * len(ts)}], "adjclose": [{"adjclose": [100.0] * len(ts)}]},
                "meta": {"regularMarketTime": close_t, "regularMarketPrice": 101.0,
                         "currentTradingPeriod": {"regular": {"start": int(dt.datetime.combine(nxt, dt.time(9, 30), et).timestamp()), "end": int(dt.datetime.combine(nxt, dt.time(16, 0), et).timestamp())}}}}]}}
        evening = dt.datetime.combine(day, dt.time(19, 34), et)

        class FakeDT(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return evening.astimezone(tz) if tz else evening.replace(tzinfo=None)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(B, "CACHE", Path(tmp)), \
                mock.patch.object(B.dt, "datetime", FakeDT), \
                mock.patch.object(B.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(json.dumps(body).encode())):
            prices = B.fetch_symbol("^TEST", dt.date(2025, 1, 1), "_long")
        self.assertEqual(max(prices), day)
        self.assertEqual(prices[day], 101.0)
