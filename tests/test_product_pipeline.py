import tempfile
import unittest
from pathlib import Path

import product_pipeline


class ProductPipelineTests(unittest.TestCase):
    def test_product_fingerprint_is_stable_across_topics(self):
        first = product_pipeline.fingerprint("near-miss", "browser automation", "acme/tool")
        second = product_pipeline.fingerprint("near-miss", "workflow automation", "acme/tool")
        self.assertEqual(first, second)

    def test_topic_rotation_wraps(self):
        topics, cursor = product_pipeline.rotate_topics(
            len(product_pipeline.DISCOVERY_TOPICS) - 1, 3
        )
        self.assertEqual(len(topics), 3)
        self.assertEqual(topics[0], product_pipeline.DISCOVERY_TOPICS[-1])
        self.assertEqual(cursor, 2)

    def test_stage_transitions_require_gates(self):
        self.assertTrue(product_pipeline.can_transition("discovered", "approved"))
        self.assertFalse(product_pipeline.can_transition("discovered", "published"))
        self.assertTrue(product_pipeline.can_transition("beta", "release_ready"))

    def test_same_opportunity_across_cluster_and_near_miss(self):
        canonical = {
            "topic": "teleprompter",
            "opportunity_title": "Remote control and production integrations",
            "reason": "Repeated demand for REST API remote control",
            "evidence": [{
                "url": "https://github.com/ImaginarySense/Imaginary-Teleprompter/issues/28",
            }],
        }
        near_miss = {
            "topic": "teleprompter",
            "opportunity_title": "Imaginary Teleprompter near-miss",
            "reason": "Missing API, import and remote control",
            "evidence": [{
                "url": "https://github.com/ImaginarySense/Imaginary-Teleprompter/issues/38",
            }],
        }
        self.assertTrue(product_pipeline.same_opportunity(canonical, near_miss))

    def test_different_opportunity_is_not_merged(self):
        remote = {
            "topic": "teleprompter",
            "reason": "Remote control API",
            "evidence": [{"url": "https://github.com/acme/prompter/issues/1"}],
        }
        pricing = {
            "topic": "teleprompter",
            "reason": "Subscription price and paywall",
            "evidence": [{"url": "https://apps.apple.com/app/id1"}],
        }
        self.assertFalse(product_pipeline.same_opportunity(remote, pricing))

    def test_release_package_contains_human_review_artifacts(self):
        candidate = {
            "id": 7,
            "topic": "teleprompter",
            "opportunity_title": "Remote teleprompter",
            "reason": "Repeated remote-control requests.",
            "evidence": [{"title": "API request", "url": "https://example.com/issue"}],
            "metrics": {"demand_score": 8},
            "claims": [{"claim": "Remote control is the primary workflow."}],
        }
        with tempfile.TemporaryDirectory() as project, tempfile.TemporaryDirectory() as output:
            package = product_pipeline.release_package(candidate, project, Path(output))
            names = set(package["files"])
            self.assertIn("README_DRAFT.md", names)
            self.assertIn("RELEASE_CHECKLIST.md", names)
            self.assertIn("COMMUNITY_OUTREACH_DRAFT.md", names)
