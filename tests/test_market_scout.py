import market_scout
import unittest


def post(title, url, score=0, category="Need", source="github"):
    return {
        "title": title,
        "body": "Users need remote API support and complain about missing integration.",
        "url": url,
        "score": score,
        "category": category,
        "source": source,
        "relevance": 9,
    }


class MarketScoutTests(unittest.TestCase):
    def test_candidate_gate_requires_independent_origins(self):
        hit = {
            "score": 80,
            "feature_edge": "Reliable import API",
            "metrics": {
                "remaining_demand": 10,
                "fixable_gap": 10,
                "buildability": 8,
                "monetization_signal": 5,
            },
            "evidence": [
                {"source": "github", "url": "https://github.com/acme/tool/issues/1"},
                {"source": "github", "url": "https://github.com/acme/tool/issues/2"},
            ],
        }
        passed, blockers = market_scout.passes_candidate_gate(hit)
        self.assertFalse(passed)
        self.assertIn("fewer than two independent origins", blockers)

    def test_near_miss_finds_abandoned_product_with_fixable_gap(self):
        rows = market_scout.scout("near-miss", "teleprompter", [
            post(
                "[Abandoned OSS] acme/prompter ⭐500",
                "https://github.com/acme/prompter",
                500,
            ),
            post(
                "[Feature Gap] Add remote API",
                "https://github.com/acme/prompter/issues/12",
                20,
            ),
        ])
        self.assertTrue(rows)
        self.assertEqual(rows[0]["product"], "acme/prompter")
        self.assertTrue(rows[0]["feature_edge"])

    def test_winner_requires_gap_not_just_popularity(self):
        rows = market_scout.scout("winners", "analytics", [{
            "title": "[Product Hunt] Perfect: Popular product",
            "body": "Votes: 5000. Everything is excellent.",
            "url": "https://producthunt.com/posts/perfect",
            "score": 5000,
            "source": "producthunt",
            "category": "",
            "relevance": 5,
        }])
        self.assertEqual(rows, [])

    def test_winner_includes_anti_clone_fields(self):
        rows = market_scout.scout("winners", "analytics", [
            post(
                "[Product Hunt] Metricly: Analytics",
                "https://producthunt.com/posts/metricly",
                2000,
                source="producthunt",
            ),
            post(
                "[App Store 2★] Metricly: Missing export",
                "https://apps.apple.com/app/metricly/id1",
                45,
                source="appstore",
            ),
        ])
        self.assertTrue(rows[0]["segment_wedge"])
        self.assertTrue(rows[0]["do_not_copy"])
        self.assertTrue(rows[0]["product_description"])
        self.assertTrue(rows[0]["why_attention"])
        self.assertTrue(rows[0]["why_stalled"])
        self.assertTrue(rows[0]["proposed_product"])

    def test_single_popular_issue_is_not_a_market_candidate(self):
        rows = market_scout.scout("winners", "open source design tool", [
            post(
                "[Feature Gap] Add support for richer interface design",
                "https://github.com/alacritty/alacritty/issues/910",
                887,
            )
        ])
        self.assertEqual(rows, [])

    def test_generic_feature_words_do_not_define_the_gap(self):
        rows = market_scout.scout("near-miss", "social media scheduler", [
            post(
                "[App Store 1★] Later: social media scheduler mobile upload error",
                "https://apps.apple.com/app/later/id1",
                2500,
                category="Pain",
                source="appstore",
            ),
            post(
                "[App Store 1★] Later: social media scheduler cannot connect account",
                "https://apps.apple.com/app/later/id1",
                2400,
                category="Pain",
                source="appstore",
            ),
            post(
                "[App Store 2★] Later: social media scheduler slow mobile upload",
                "https://apps.apple.com/app/later/id1",
                2300,
                category="Pain",
                source="appstore",
            ),
        ])
        self.assertTrue(rows)
        self.assertNotIn("feature", rows[0]["feature_edge"].lower())

    def test_abandoned_product_is_not_a_winner(self):
        rows = market_scout.scout("winners", "teleprompter", [
            post(
                "[Abandoned OSS] acme/prompter ⭐5000",
                "https://github.com/acme/prompter",
                5000,
            )
        ])
        self.assertEqual(rows, [])

    def test_abandoned_repo_needs_a_confirming_issue(self):
        rows = market_scout.scout("near-miss", "browser automation", [
            post(
                "[Abandoned OSS] random/redesigned-pancake ⭐5000",
                "https://github.com/random/redesigned-pancake",
                5000,
            )
        ])
        self.assertEqual(rows, [])

    def test_successful_incumbent_explains_what_to_use_as_benchmark(self):
        rows = market_scout.scout("near-miss", "social media scheduler", [
            {
                **post(
                    "[App Store 1★] Later: social media scheduler mobile upload error",
                    "https://apps.apple.com/app/later/id1",
                    2500,
                    category="Pain",
                    source="appstore",
                ),
                "body": "Average rating: 4.5. Ratings count: 2506. Paid users report upload error.",
            },
            {
                **post(
                    "[App Store 2★] Later: social media scheduler cannot connect account",
                    "https://apps.apple.com/app/later/id1",
                    2400,
                    category="Pain",
                    source="appstore",
                ),
                "body": "Average rating: 4.5. Ratings count: 2506. Subscription account cannot connect.",
            },
        ])
        self.assertIn("Взять за ориентир", rows[0]["benchmark_takeaway"])

    def test_abandoned_product_explains_what_to_preserve(self):
        rows = market_scout.scout("near-miss", "teleprompter", [
            post("[Abandoned OSS] acme/prompter ⭐500", "https://github.com/acme/prompter", 500),
            post("[Feature Gap] Add remote API", "https://github.com/acme/prompter/issues/12", 20),
        ])
        self.assertIn("Сохранить", rows[0]["benchmark_takeaway"])
