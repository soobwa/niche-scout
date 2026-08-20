import unittest
from datetime import UTC, datetime, timedelta

from collectors import cratesio, gitlab, npm


class PackageCollectorTests(unittest.TestCase):
    def test_recent_package_is_not_stale(self):
        recent = (datetime.now(UTC) - timedelta(days=2)).isoformat()
        self.assertLess(npm._stale_days(recent), 5)
        self.assertLess(cratesio._stale_days(recent), 5)

    def test_old_gitlab_activity_is_stale(self):
        old = (datetime.now(UTC) - timedelta(days=500)).isoformat()
        self.assertGreaterEqual(gitlab._days_since(old), 499)

    def test_bad_dates_fail_closed_as_stale(self):
        self.assertEqual(9999, npm._stale_days("invalid"))
        self.assertEqual(9999, cratesio._stale_days(None))
        self.assertEqual(9999, gitlab._days_since("invalid"))


if __name__ == "__main__":
    unittest.main()
