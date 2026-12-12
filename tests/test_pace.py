import unittest
from fleetctl import accounts

WEEK = 7 * 86400


class PaceTest(unittest.TestCase):
    def acc(self, i, used, reset_in):
        return {"id": i, "provider": "x", "weekly_used": used, "weekly_reset": 1_000_000 + reset_in}

    def test_one_fresh_account(self):
        # 0% used, reset in 6.5 days: 100% must last 6.5 days and be used up by then.
        a = [self.acc("a", 0, 6.5 * 86400)]
        p = accounts.pace(a, {"a": 1.0}, {"a"}, 1_000_000, 1.0)
        self.assertAlmostEqual(p["max"], 100 / 6.5, delta=0.5)
        self.assertAlmostEqual(p["min"], 100 / 6.5, delta=0.5)

    def test_soon_reset_raises_both_rates(self):
        # 50% used, reset in 1 day: the 50% left must go within that day to not be lost.
        a = [self.acc("a", 50, 86400)]
        p = accounts.pace(a, {"a": 1.0}, {"a"}, 1_000_000, 1.0)
        # After the reset, the full 100% must last 6 more days, so no steady rate meets both: min > max.
        self.assertGreater(p["min"], 40)
        self.assertLess(p["max"], p["min"])

    def test_signed_out_account_is_not_counted(self):
        a = [self.acc("a", 0, 6 * 86400), self.acc("b", 0, 6 * 86400)]
        both = accounts.pace(a, {"a": 1.0, "b": 1.0}, {"a", "b"}, 1_000_000, 2.0)
        one = accounts.pace(a, {"a": 1.0, "b": 1.0}, {"a"}, 1_000_000, 2.0)
        self.assertAlmostEqual(one["max"], both["max"] / 2, delta=0.3)

    def test_recent_rate(self):
        now = 1_000_000
        # 1% per 10 minutes for the last 2 hours = 6%/hour of one account.
        hist = [[now - 7200 + 600 * k, "x", "a", float(k), now + WEEK] for k in range(13)]
        r = accounts.recent(hist, {"a"}, {"a": 1.0}, now)
        self.assertAlmostEqual(r * 100, 6.0, delta=0.6)


if __name__ == "__main__":
    unittest.main()
