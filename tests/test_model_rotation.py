import unittest

import model_rotation


class ModelRotationTests(unittest.TestCase):
    def test_openrouter_requires_free_suffix_and_zero_price(self):
        base = {
            "architecture": {"output_modalities": ["text"]},
            "pricing": {"prompt": "0", "completion": "0", "request": "0"},
        }
        self.assertTrue(model_rotation.is_zero_cost_openrouter({**base, "id": "vendor/model:free"}))
        self.assertFalse(model_rotation.is_zero_cost_openrouter({**base, "id": "vendor/model"}))
        paid = {**base, "id": "vendor/model:free", "pricing": {"prompt": "0.1", "completion": "0"}}
        self.assertFalse(model_rotation.is_zero_cost_openrouter(paid))

    def test_quality_order_beats_latency(self):
        previous = {"route": {
            "primary": {"provider": "nvidia", "model": "nvidia/current"},
            "fallbacks": [{"provider": "openrouter", "model": "or/current:free"}],
        }}
        results = [
            {"provider": "nvidia", "model": "nvidia/current", "ok": True, "latency_ms": 80},
            {"provider": "nvidia", "model": "nvidia/fast", "ok": True, "latency_ms": 20},
            {"provider": "openrouter", "model": "or/current:free", "ok": True, "latency_ms": 100},
        ]
        route = model_rotation.choose_route(results, previous)
        self.assertEqual("nvidia/current", route["primary"]["model"])

    def test_openrouter_takes_over_when_nvidia_is_down(self):
        results = [
            {"provider": "nvidia", "model": "nvidia/model", "ok": False, "latency_ms": 20},
            {"provider": "openrouter", "model": "or/model:free", "ok": True, "latency_ms": 100},
        ]
        route = model_rotation.choose_route(results, {})
        self.assertEqual("openrouter", route["primary"]["provider"])

    def test_total_probe_failure_preserves_previous_route(self):
        previous = {"route": {"primary": {"provider": "nvidia", "model": "nvidia/current"}}}
        self.assertIsNone(model_rotation.choose_route([], previous))

    def test_transient_primary_failure_does_not_rotate(self):
        previous = {"route": {"primary": {"provider": "nvidia", "model": "large"}}}
        proposed = {"primary": {"provider": "nvidia", "model": "small"}, "fallbacks": []}
        results = [
            {"provider": "nvidia", "model": "large", "ok": False},
            {"provider": "nvidia", "model": "small", "ok": True},
        ]
        route, streak = model_rotation.apply_primary_hysteresis(proposed, results, previous)
        self.assertEqual("large", route["primary"]["model"])
        self.assertEqual(1, streak)

    def test_second_primary_failure_rotates(self):
        previous = {
            "route": {"primary": {"provider": "nvidia", "model": "large"}},
            "primary_failure_streak": 1,
        }
        proposed = {"primary": {"provider": "nvidia", "model": "small"}, "fallbacks": []}
        results = [
            {"provider": "nvidia", "model": "large", "ok": False},
            {"provider": "nvidia", "model": "small", "ok": True},
        ]
        route, streak = model_rotation.apply_primary_hysteresis(proposed, results, previous)
        self.assertEqual("small", route["primary"]["model"])
        self.assertEqual(2, streak)


if __name__ == "__main__":
    unittest.main()
