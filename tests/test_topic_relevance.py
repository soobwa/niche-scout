import unittest

from topic_relevance import adjust_relevance, is_topic_relevant, signal_origin


def post(title, body="", url="", source="github", external_id="x"):
    return {
        "title": title,
        "body": body,
        "url": url,
        "source": source,
        "external_id": external_id,
    }


class TopicRelevanceTests(unittest.TestCase):
    def test_rejects_generated_low_engagement_github_backlog(self):
        post = {
            "source": "github", "score": 1,
            "title": "[Feature Gap] Add Content Writer agent",
            "body": "Filed from the feature-request backlog. Judge criteria and Objective 2.",
            "url": "https://github.com/example/unrelated/issues/1",
        }
        self.assertFalse(is_topic_relevant("newsletter platform", post))
    def test_rejects_adjacent_analytics_domains(self):
        rejected = [
            "[RFC] Reader and Writer Separation in OpenSearch",
            "[FEATURE] Skill invocation tracking and usage analytics",
            "How to get data over self-hosted integration runtime on Synapse Analytics?",
            "Revenue Analytics integration",
            "LLM analytics: support custom base URLs",
            "[DWH] Polar integration for Rev Analytics",
        ]
        for title in rejected:
            with self.subTest(title=title):
                self.assertFalse(is_topic_relevant("self-hosted analytics", post(title)))

    def test_accepts_self_hosted_web_analytics(self):
        accepted = [
            "Self-hosted, OSS logfile analytics for website traffic?",
            "Show HN: Self Hosted Google Analytics Alternative - Litlyx",
            "Matomo: Support ClickHouse as a storage backend",
            "Umami external auth for a self-hosted web analytics dashboard",
            "Looking for privacy-friendly website analytics without cookies",
        ]
        for title in accepted:
            with self.subTest(title=title):
                self.assertTrue(is_topic_relevant("self-hosted analytics", post(title)))

    def test_rejects_unrelated_issues_inside_broad_analytics_products(self):
        ai_api = post(
            "[Feature Gap] New product - AI API",
            body="API access for our AI product with built-in analytics.",
            url="https://github.com/PostHog/posthog/issues/24929",
        )
        post_metrics = post(
            "Ability to measure post results",
            body="Maybe Google Analytics integration?",
            url="https://github.com/standardnotes/listed/issues/70",
        )
        self.assertFalse(is_topic_relevant("self-hosted analytics", ai_api))
        self.assertFalse(is_topic_relevant("self-hosted analytics", post_metrics))

    def test_rejects_generic_scrolling_and_mirroring(self):
        rejected = [
            "PPT/PDF: how to display a mirrored version of my slides?",
            "How do I keep meteor clients in sync?",
            "Android ScrollView auto scroll at a definable rate",
        ]
        for title in rejected:
            with self.subTest(title=title):
                self.assertFalse(is_topic_relevant("teleprompter", post(title)))

    def test_accepts_explicit_teleprompter_signals(self):
        accepted = [
            "Add REST API for remote controlling QPrompt",
            "Teleprompter speed is not remembered",
            "Imaginary-Teleprompter master-slave synchronization",
        ]
        for title in accepted:
            with self.subTest(title=title):
                self.assertTrue(is_topic_relevant("teleprompter", post(title)))

    def test_rejects_teleprompter_feature_inside_unrelated_github_product(self):
        unrelated = [
            "Feature: Teleprompter OCR view",
            "Challenge Feed: swipeable teleprompter challenges",
            "Notes as teleprompter",
        ]
        for title in unrelated:
            with self.subTest(title=title):
                self.assertFalse(is_topic_relevant("teleprompter", post(title)))

    def test_github_origins_are_repository_specific(self):
        a = post("a", url="https://github.com/matomo-org/matomo/issues/1")
        b = post("b", url="https://github.com/matomo-org/matomo/issues/2")
        c = post("c", url="https://github.com/umami-software/umami/issues/3")
        self.assertEqual(signal_origin(a), signal_origin(b))
        self.assertNotEqual(signal_origin(a), signal_origin(c))

    def test_implementation_questions_cannot_be_strong_signals(self):
        item = post(
            "Android ScrollView auto scrolling like a teleprompter",
            body="How can I implement a teleprompter ScrollView?",
            source="stackoverflow",
        )
        self.assertEqual(adjust_relevance("teleprompter", item, 9), 6)

    def test_explicit_tool_search_can_remain_strong(self):
        item = post(
            "Self hosted Analytics tool for AIR Applications?",
            body="I am looking for an open source analytics tool.",
            source="stackoverflow",
        )
        self.assertEqual(adjust_relevance("self-hosted analytics", item, 9), 9)

    def test_hn_topic_mention_without_demand_is_not_strong(self):
        item = post(
            "Ask HN: Apple filed to patent an app concept I released",
            body="The app was a teleprompter.",
            source="hackernews",
        )
        self.assertEqual(adjust_relevance("teleprompter", item, 9), 6)

    def test_hn_launch_is_a_benchmark_not_direct_demand(self):
        item = post(
            "Show HN: Baserow released - open source Airtable alternative",
            source="hackernews",
        )
        self.assertLessEqual(adjust_relevance("no-code database", item, 9), 5)

    def test_appstore_competitor_card_is_not_direct_demand(self):
        item = post(
            "[App Store competitor] MobiDB Database",
            source="appstore",
            external_id="appstore_app_123",
        )
        self.assertEqual(adjust_relevance("no-code database", item, 9), 4)


if __name__ == "__main__":
    unittest.main()
