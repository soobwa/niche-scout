import unittest

from radar import (
    _is_strong_signal,
    _model_quality_ok,
    _select_rolling_candidate,
    _should_synthesize,
)


def signal(repo, number):
    return {
        "source": "github",
        "external_id": f"issue-{number}",
        "url": f"https://github.com/{repo}/issues/{number}",
        "relevance": 9,
    }


class RadarTriggerTests(unittest.TestCase):
    def test_one_origin_does_not_trigger(self):
        posts = [signal("org/repo", number) for number in range(1, 7)]
        self.assertFalse(_should_synthesize(posts, 6))

    def test_three_strong_signals_from_two_origins_trigger(self):
        posts = [signal("org/repo-a", 1), signal("org/repo-a", 2), signal("org/repo-b", 3)]
        self.assertTrue(_should_synthesize(posts, 6))

    def test_two_signals_are_not_enough(self):
        posts = [signal("org/repo-a", 1), signal("org/repo-b", 2)]
        self.assertFalse(_should_synthesize(posts, 6))

    def test_model_quality_blocks_large_heuristic_fallback(self):
        self.assertFalse(_model_quality_ok(20, 31))
        self.assertTrue(_model_quality_ok(1, 31))

    def test_rolling_signals_can_trigger_across_multiple_days(self):
        selected = _select_rolling_candidate([{
            "key": "remote_control",
            "new_signals": 1,
            "rolling_new_30d": 4,
            "origins_count": 3,
            "score": 79,
            "metrics": {
                "demand_score": 8,
                "buildability_score": 8,
                "switching_score": 6,
                "payment_score": 1,
            },
        }])
        self.assertEqual("remote_control", selected["key"])

    def test_old_cluster_without_new_signal_does_not_trigger(self):
        self.assertIsNone(_select_rolling_candidate([{
            "key": "remote_control",
            "new_signals": 0,
            "rolling_new_30d": 12,
            "origins_count": 4,
            "score": 90,
            "metrics": {
                "demand_score": 9,
                "buildability_score": 8,
                "switching_score": 7,
                "payment_score": 4,
            },
        }]))

    def test_high_score_without_switching_or_payment_does_not_trigger(self):
        self.assertIsNone(_select_rolling_candidate([{
            "key": "remote_control",
            "new_signals": 2,
            "rolling_new_30d": 6,
            "origins_count": 3,
            "score": 85,
            "metrics": {
                "demand_score": 9,
                "buildability_score": 8,
                "switching_score": 1,
                "payment_score": 0,
            },
        }]))

    def test_high_score_without_specific_problem_is_not_strong(self):
        post = {
            "source": "hackernews",
            "external_id": "generic",
            "title": "Show HN: A survey tool",
            "body": "We launched a survey tool today.",
            "url": "https://news.ycombinator.com/item?id=1",
            "category": "Need",
            "relevance": 9,
        }
        self.assertFalse(_is_strong_signal("survey tool", post))

    def test_concrete_product_pain_is_strong(self):
        post = {
            "source": "reddit",
            "external_id": "pain",
            "title": "Survey export is broken",
            "body": "The CSV export crashes and I need an alternative.",
            "url": "https://reddit.com/r/surveys/comments/pain",
            "category": "Pain",
            "relevance": 8,
        }
        self.assertTrue(_is_strong_signal("survey tool", post))


if __name__ == "__main__":
    unittest.main()
