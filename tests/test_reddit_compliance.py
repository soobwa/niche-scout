import unittest
from unittest.mock import AsyncMock, patch

import analyzer
from collectors import reddit


class RedditComplianceTests(unittest.IsolatedAsyncioTestCase):
    async def test_denied_or_unapproved_access_never_calls_praw(self):
        with patch.object(reddit, "REDDIT_ACCESS_APPROVED", False), patch.object(
            reddit, "_fetch_praw_sync"
        ) as fetch:
            self.assertEqual([], await reddit.collect("analytics"))
            fetch.assert_not_called()

    async def test_approval_without_credentials_stays_disabled(self):
        with patch.object(reddit, "REDDIT_ACCESS_APPROVED", True), patch.object(
            reddit, "REDDIT_CLIENT_ID", ""
        ), patch.object(reddit, "REDDIT_CLIENT_SECRET", ""):
            self.assertEqual([], await reddit.collect("analytics"))

    async def test_reddit_content_is_classified_locally(self):
        posts = [
            {"source": "reddit", "title": "Too expensive", "body": "Need an alternative"},
            {"source": "github", "title": "Feature", "body": "Need API"},
        ]
        with patch.object(analyzer, "_classify_batch_llm", AsyncMock(return_value=[("Need", 8)])) as remote:
            labels = await analyzer.classify_batch(posts, "analytics")
        self.assertLessEqual(labels[0][1], 5)
        self.assertEqual(("Need", 8), labels[1])
        sent_posts = remote.await_args.args[0]
        self.assertEqual(["github"], [post["source"] for post in sent_posts])

    async def test_synthesis_ignores_reddit_only_input(self):
        with patch.object(analyzer, "complete_json", AsyncMock()) as complete:
            ideas = await analyzer.synthesize_ideas("analytics", [{"source": "reddit"}])
        self.assertEqual([], ideas)
        complete.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
