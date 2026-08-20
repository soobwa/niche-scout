import unittest
from unittest.mock import patch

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


if __name__ == "__main__":
    unittest.main()
