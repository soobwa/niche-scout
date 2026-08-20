import unittest
from datetime import UTC, datetime, timedelta

from repository_momentum import evaluate


class RepositoryMomentumTests(unittest.TestCase):
    def test_detects_star_burst_from_snapshots(self):
        now = datetime(2026, 8, 20, tzinfo=UTC)
        repo = {
            "stars": 1400, "open_issues": 10,
            "created_at": (now - timedelta(days=300)).isoformat(),
            "pushed_at": now.isoformat(),
        }
        previous = {"stars": 1200, "captured_at": (now - timedelta(days=2)).isoformat()}
        result = evaluate(repo, previous, now)
        self.assertIn("star_burst", result["kinds"])
        self.assertEqual(200, result["star_delta"])

    def test_sqlite_naive_snapshot_time_is_treated_as_utc(self):
        now = datetime(2026, 8, 20, tzinfo=UTC)
        repo = {"stars": 120, "open_issues": 0, "created_at": None, "pushed_at": None}
        result = evaluate(repo, {"stars": 100, "captured_at": "2026-08-19 00:00:00"}, now)
        self.assertGreater(result["star_delta_per_day"], 0)

    def test_detects_popular_underbuilt_repository(self):
        now = datetime(2026, 8, 20, tzinfo=UTC)
        repo = {
            "stars": 5000, "open_issues": 200,
            "created_at": (now - timedelta(days=1000)).isoformat(),
            "pushed_at": (now - timedelta(days=250)).isoformat(),
        }
        result = evaluate(repo, None, now)
        self.assertIn("popular_underbuilt", result["kinds"])

    def test_plain_popular_active_repository_is_only_benchmark(self):
        now = datetime(2026, 8, 20, tzinfo=UTC)
        repo = {
            "stars": 20000, "open_issues": 2,
            "created_at": (now - timedelta(days=1000)).isoformat(),
            "pushed_at": now.isoformat(),
        }
        result = evaluate(repo, None, now)
        self.assertEqual(["benchmark"], result["kinds"])


if __name__ == "__main__":
    unittest.main()
