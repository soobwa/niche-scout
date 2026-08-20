import unittest
from unittest.mock import AsyncMock, patch

import analyzer
from niche_scout_cli import _scheduled_exit_code


class ClassificationResilienceTests(unittest.IsolatedAsyncioTestCase):
    async def test_failed_large_batch_is_recursively_retried(self):
        posts = [{"title": str(i), "body": ""} for i in range(20)]

        async def classify(part, topic):
            if len(part) > 5:
                raise ValueError("too large")
            return [("Need", 8)] * len(part)

        with patch.object(analyzer, "_classify_batch_llm", side_effect=classify), \
             patch.object(analyzer, "save_classification_retry", new=AsyncMock()):
            analyzer.reset_runtime_stats()
            result = await analyzer.classify_batch(posts, "topic")

        self.assertEqual(20, len(result))
        self.assertEqual(0, analyzer.get_runtime_stats()["heuristic_classifications"])


class ScheduledExitCodeTests(unittest.TestCase):
    def test_quiet_healthy_run_succeeds(self):
        self.assertEqual(0, _scheduled_exit_code(
            {"telegram": {"sent": False, "reason": "below_threshold"}},
            [{"model_quality": "ok"}],
        ))

    def test_degraded_classification_fails_unit(self):
        self.assertEqual(4, _scheduled_exit_code({}, [{"model_quality": "degraded"}]))

    def test_telegram_error_fails_unit(self):
        self.assertEqual(3, _scheduled_exit_code(
            {"telegram": {"sent": False, "error": "network"}}, []
        ))


if __name__ == "__main__":
    unittest.main()
