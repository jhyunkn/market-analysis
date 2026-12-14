"""Regression tests for the Dec 13 2026 fixes. Each test reproduces the case that went wrong, so it fails if the bug
comes back. Run: python3 -m unittest discover -s tests -v (no network needed).
"""
from __future__ import annotations

import datetime as dt
import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_data as B  # noqa: E402
import build_ratings as BR  # noqa: E402
import macro_regime as MR  # noqa: E402
import validate_extra as V  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
