import unittest

import analyzer
from opportunities import candidate_approval_gate, classify_cluster, cluster_posts, evaluate_candidate, score_dimensions, select_actionable_opportunity, semantic_dedupe


def post(title, repo, category="Need"):
    return {
        "source": "github",
        "external_id": title,
        "title": title,
        "body": "",
        "url": f"https://github.com/{repo}/issues/1",
        "category": category,
        "relevance": 9,
        "score": 5,
    }


class OpportunityClusteringTests(unittest.TestCase):
    def test_offline_spec_contains_development_handoff_sections(self):
        plan = analyzer.heuristic_project_plan({
            "title": "Focused product",
            "summary": "Solve one repeated workflow.",
            "pain_points": ["Users lose work on failed operations"],
        })
        self.assertTrue(plan["functional_requirements"])
        self.assertTrue(plan["architecture"])
        self.assertTrue(plan["data_model"])
        self.assertTrue(plan["acceptance_criteria"])
        self.assertTrue(plan["out_of_scope"])

    def test_incidental_body_word_does_not_define_cluster(self):
        key, strength = classify_cluster({
            "title": "Poor customer support",
            "body": "The app is frustrating and support told me to export logs.",
        })
        self.assertNotEqual(key, "data_portability")

    def test_export_is_not_grouped_as_api_integration(self):
        key, _ = classify_cluster({
            "title": "No export available",
            "body": "I need to export my finished audio.",
        })
        self.assertEqual(key, "data_portability")

    def test_separates_remote_control_from_pricing(self):
        clusters = cluster_posts("teleprompter", [
            post("Add REST API for remote control", "org/a"),
            post("Bitfocus Companion remote control", "org/b"),
            post("Subscription is too expensive", "org/c", "Objection"),
        ])
        by_key = {item["key"]: item for item in clusters}
        self.assertEqual(2, by_key["remote_control"]["signals_count"])
        self.assertEqual(1, by_key["pricing_paywall"]["signals_count"])

    def test_actionable_cluster_requires_three_signals_and_two_origins(self):
        opportunity = select_actionable_opportunity("teleprompter", [
            post("Add REST API for remote control", "org/a"),
            post("Bitfocus Companion remote control", "org/a"),
            post("Multi-instance remote control", "org/b"),
        ])
        self.assertIsNotNone(opportunity)
        self.assertEqual("remote_control", opportunity["key"])
        self.assertEqual("supported", opportunity["claims"][0]["status"])
        self.assertIsInstance(opportunity["score"], int)
        self.assertIn("demand", opportunity["score_components"])

    def test_dimension_scores_are_separate(self):
        metrics = score_dimensions([
            post("Need REST API remote control", "org/a"),
            post("Please add remote control", "org/b"),
            post("Remote control subscription is too expensive", "org/c", "Objection"),
        ])
        self.assertGreater(metrics["demand_score"], 0)
        self.assertGreater(metrics["payment_score"], 0)
        self.assertIn("buildability_score", metrics)

    def test_semantic_dedupe_keeps_stronger_copy(self):
        first = post("REST API remote control for teleprompter", "org/a")
        first["body"] = "Please add a documented REST API for remote control"
        first["score"] = 2
        second = dict(first)
        second["external_id"] = "copy"
        second["score"] = 20
        deduped = semantic_dedupe([first, second])
        self.assertEqual(1, len(deduped))
        self.assertEqual(20, deduped[0]["score"])

    def test_low_payment_evidence_allows_alpha_but_not_commercial_go(self):
        evaluation = evaluate_candidate({
            "score": 79,
            "metrics": {
                "demand_score": 10,
                "payment_score": 2,
                "buildability_score": 10,
            },
            "claims": [{"status": "supported", "support_count": 8, "origin_count": 4}],
        })
        self.assertEqual("ALPHA_GO", evaluation["verdict"])
        self.assertIn("готовности платить", " ".join(evaluation["blockers"]))

    def test_approval_gate_rejects_launch_and_competitor_catalogue(self):
        evidence = [
            {**post("Show HN: Baserow released - Airtable alternative", "org/a"), "source": "hackernews"},
            {**post("[App Store competitor] MobiDB Database", "org/b"), "source": "appstore", "external_id": "appstore_app_1"},
            {**post("[App Store competitor] Zoho Creator", "org/c"), "source": "appstore", "external_id": "appstore_app_2"},
        ]
        gate = candidate_approval_gate({
            "topic": "no-code database", "evidence": evidence,
            "metrics": {"demand_score": 10, "buildability_score": 10},
        })
        self.assertFalse(gate["passed"])
        self.assertEqual(0, gate["direct_count"])

    def test_approval_gate_accepts_supported_gap_from_two_repositories(self):
        evidence = [
            post("Add REST API for remote control", "qprompt/qprompt"),
            post("Bitfocus Companion remote control", "qprompt/qprompt"),
            post("Multi-instance remote control", "imaginary/teleprompter"),
        ]
        gate = candidate_approval_gate({
            "topic": "teleprompter", "evidence": evidence,
            "metrics": {"demand_score": 9, "buildability_score": 8},
        })
        self.assertTrue(gate["passed"])

    def test_momentum_gate_accepts_three_supported_issues_from_one_repository(self):
        evidence = [
            {**post(f"Requested workflow {index} remote control", "org/fast"), "score": 3}
            for index in range(3)
        ]
        gate = candidate_approval_gate({
            "topic": "repository momentum: org/fast", "evidence": evidence,
            "metrics": {"demand_score": 9, "buildability_score": 7},
            "score_details": {"market_mode": "repository_momentum"},
        })
        self.assertTrue(gate["passed"])


if __name__ == "__main__":
    unittest.main()
