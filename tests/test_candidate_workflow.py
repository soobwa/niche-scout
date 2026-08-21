import unittest

from niche_scout_cli import candidate_context_to_markdown, _candidate_inline_keyboard, _discovery_telegram, _should_notify_daily, daily_to_telegram_html


class CandidateWorkflowReportTests(unittest.TestCase):
    def test_discovery_brief_links_to_separate_readable_context(self):
        evidence = [{
            "source": "github", "title": "Add REST API for remote control",
            "url": "https://github.com/qprompt/qprompt/issues/1",
            "category": "Need", "relevance": 9,
        }] * 3
        row = {
            "id": 42, "topic": "teleprompter", "opportunity_title": "Remote control",
            "score": 79, "reason": "Repeated production integration requests",
            "evidence": evidence,
            "metrics": {"pain_score": 6, "demand_score": 9, "switching_score": 5,
                        "payment_score": 3, "buildability_score": 9},
            "score_details": {"proposed_product": "Headless teleprompter API"},
        }
        report = _discovery_telegram([row])
        self.assertIn("Метрики", report)
        self.assertIn("Прямые подтверждения", report)
        self.assertIn("/context 42", report)
        self.assertNotIn("AI_CONTEXT", report)
        self.assertIn("/approve 42", report)
        context = candidate_context_to_markdown(row)
        self.assertIn("Что найдено", context)
        self.assertIn("Доказательства для ручной проверки", context)
        self.assertIn("Задание для внешней ИИ-модели", context)
        self.assertIn("/confirm_evidence 42", context)

    def test_candidate_keyboard_contains_decision_commands(self):
        keyboard = _candidate_inline_keyboard([{"id": 42}, {"id": 43}])
        self.assertEqual(2, len(keyboard["inline_keyboard"]))
        callbacks = [button["callback_data"] for button in keyboard["inline_keyboard"][0]]
        self.assertEqual(["ns:context:42", "ns:approve:42", "ns:reject:42"], callbacks)

    def test_candidate_has_one_explicit_decision_step(self):
        report = daily_to_telegram_html({
            "topics_count": 1,
            "results": [{
                "topic": "teleprompter",
                "candidate_id": 7,
                "candidate_is_new": True,
                "new_high_relevance": 3,
                "new_signal_origins": 2,
                "model_quality": "ok",
                "top_sources": [],
            }],
        })
        self.assertIn("Кандидат #7", report)
        self.assertIn("/approve 7", report)
        self.assertIn("/reject 7", report)
        self.assertNotIn("/integrate", report)
        self.assertNotIn("origins:", report)
        self.assertNotIn("эвристика:", report)

    def test_non_actionable_topic_is_compact_in_forced_digest(self):
        report = daily_to_telegram_html({
            "topics_count": 1,
            "results": [{
                "topic": "analytics",
                "new_high_relevance": 0,
                "model_quality": "ok",
            }],
        })
        self.assertIn("<b>analytics</b>", report)
        self.assertIn("сильных сигналов 0", report)
        self.assertNotIn("средняя релевантность", report)

    def test_weekly_style_digest_explains_silence(self):
        report = daily_to_telegram_html({
            "title": "Niche Scout: еженедельный обзор спроса",
            "topics_count": 1,
            "results": [{
                "topic": "analytics",
                "high_relevance": 4,
                "new_high_relevance": 0,
                "model_quality": "ok",
            }],
        })
        self.assertIn("Новых кандидатов, прошедших обязательные критерии, нет", report)
        self.assertIn("сильных сигналов 4", report)

    def test_routine_and_degraded_monitoring_do_not_notify(self):
        payload = {"results": [{
            "topic": "teleprompter",
            "new_posts": 20,
            "new_high_relevance": 8,
            "model_quality": "degraded",
            "candidate_id": None,
        }]}
        self.assertFalse(_should_notify_daily(payload))
        report = daily_to_telegram_html(
            payload,
            llm_status={
                "llm": {"primary_failed": 2, "fallback_failed": 2},
                "analyzer": {"heuristic_classifications": 20, "batch_failures": 1},
            },
        )
        self.assertNotIn("Техническое предупреждение", report)
        self.assertNotIn("primary_failed", report)

    def test_only_a_new_candidate_notifies(self):
        existing = {"results": [{"candidate_id": 7, "candidate_is_new": False}]}
        fresh = {"results": [{"candidate_id": 8, "candidate_is_new": True}]}
        self.assertFalse(_should_notify_daily(existing))
        self.assertTrue(_should_notify_daily(fresh))

    def test_substantial_reinforcement_notifies(self):
        payload = {"results": [{
            "candidate_id": 7,
            "candidate_is_new": False,
            "opportunity": {"new_signals": 3, "signal_velocity": 2},
        }]}
        self.assertTrue(_should_notify_daily(payload))


if __name__ == "__main__":
    unittest.main()
