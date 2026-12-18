from unittest.mock import patch

import requests
from django.test import SimpleTestCase, override_settings

from tracker.cashly.openrouter_service import OpenRouterError, generate_chat


class OpenRouterServiceTests(SimpleTestCase):
    @override_settings(
        OPENROUTER_API_KEY="test-key",
        OPENROUTER_MODEL="test/model",
        OPENROUTER_API_URL="https://openrouter.example/api/v1/chat/completions",
        OPENROUTER_TIMEOUT=5,
        OPENROUTER_APP_URL="",
        OPENROUTER_APP_NAME="BudgetBee Test",
    )
    @patch("tracker.cashly.openrouter_service.requests.post")
    def test_generate_chat_success(self, post):
        post.return_value.ok = True
        post.return_value.status_code = 200
        post.return_value.json.return_value = {
            "choices": [{"message": {"content": "  Verified answer  "}}]
        }

        answer = generate_chat([{"role": "user", "content": "Hello"}])

        self.assertEqual(answer, "Verified answer")
        post.assert_called_once()

    @override_settings(OPENROUTER_API_KEY="")
    def test_missing_key_is_explicit(self):
        with self.assertRaisesRegex(OpenRouterError, "not configured"):
            generate_chat([{"role": "user", "content": "Hello"}])

    @override_settings(
        OPENROUTER_API_KEY="test-key",
        OPENROUTER_MODEL="test/model",
        OPENROUTER_API_URL="https://openrouter.example/api/v1/chat/completions",
        OPENROUTER_TIMEOUT=5,
    )
    @patch("tracker.cashly.openrouter_service.requests.post")
    def test_invalid_key_error(self, post):
        post.return_value.ok = False
        post.return_value.status_code = 401
        post.return_value.json.return_value = {"error": {"message": "invalid"}}

        with self.assertRaisesRegex(OpenRouterError, "rejected the API key"):
            generate_chat([{"role": "user", "content": "Hello"}])

    @override_settings(
        OPENROUTER_API_KEY="test-key",
        OPENROUTER_MODEL="test/model",
        OPENROUTER_API_URL="https://openrouter.example/api/v1/chat/completions",
        OPENROUTER_TIMEOUT=5,
    )
    @patch("tracker.cashly.openrouter_service.requests.post")
    def test_malformed_response_error(self, post):
        post.return_value.ok = True
        post.return_value.status_code = 200
        post.return_value.json.return_value = {"choices": []}

        with self.assertRaisesRegex(OpenRouterError, "malformed"):
            generate_chat([{"role": "user", "content": "Hello"}])

    @override_settings(
        OPENROUTER_API_KEY="test-key",
        OPENROUTER_MODEL="test/model",
        OPENROUTER_API_URL="https://openrouter.example/api/v1/chat/completions",
        OPENROUTER_TIMEOUT=5,
    )
    @patch("tracker.cashly.openrouter_service.requests.post")
    def test_provider_error_messages(self, post):
        for status, expected in (
            (402, "insufficient credits"),
            (429, "rate-limited"),
            (404, "model is unavailable"),
        ):
            post.return_value.ok = False
            post.return_value.status_code = status
            post.return_value.json.return_value = {"error": {"message": "provider error"}}
            with self.subTest(status=status):
                with self.assertRaisesRegex(OpenRouterError, expected):
                    generate_chat([{"role": "user", "content": "Hello"}])

    @override_settings(
        OPENROUTER_API_KEY="test-key",
        OPENROUTER_MODEL="test/model",
        OPENROUTER_API_URL="https://openrouter.example/api/v1/chat/completions",
        OPENROUTER_TIMEOUT=5,
    )
    @patch(
        "tracker.cashly.openrouter_service.requests.post",
        side_effect=requests.Timeout("timed out"),
    )
    def test_timeout_error(self, post):
        with self.assertRaisesRegex(OpenRouterError, "timed out"):
            generate_chat([{"role": "user", "content": "Hello"}])
