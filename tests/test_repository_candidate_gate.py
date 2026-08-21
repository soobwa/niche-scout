import unittest

from niche_scout_cli import _momentum_actionable


class RepositoryCandidateGateTests(unittest.TestCase):
    def test_star_burst_without_supported_issue_is_only_a_benchmark(self):
        self.assertFalse(_momentum_actionable({
            "kinds": ["star_burst", "fast_riser"], "open_issues": 100,
            "stale_days": 0, "top_issues": [],
        }))

    def test_fast_riser_with_supported_issue_can_be_candidate(self):
        self.assertTrue(_momentum_actionable({
            "kinds": ["star_burst", "fast_riser"], "open_issues": 100,
            "stale_days": 0, "top_issues": [
                {"comments": 5}, {"comments": 4}, {"comments": 3},
            ],
        }))


if __name__ == "__main__":
    unittest.main()
