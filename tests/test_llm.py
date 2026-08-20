import unittest

from llm import LLMConfigError, _complete_openai_compatible, parse_json


class OpenRouterSafetyTests(unittest.IsolatedAsyncioTestCase):
    def test_json_parser_accepts_literal_newline_from_free_model(self):
        self.assertEqual({"body": "line one\nline two"}, parse_json('{"body":"line one\nline two"}'))

    async def test_paid_openrouter_model_is_rejected_before_request(self):
        with self.assertRaises(LLMConfigError):
            await _complete_openai_compatible(
                api_key="unused",
                base_url="https://openrouter.ai/api/v1",
                model="some-provider/paid-model",
                system="test",
                user="test",
                max_tokens=10,
                temperature=0,
            )

    def test_empty_json_content_has_clear_error(self):
        with self.assertRaisesRegex(ValueError, "empty JSON content"):
            parse_json(None)


if __name__ == "__main__":
    unittest.main()
