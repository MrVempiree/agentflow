"""Tests for LLM providers (offline where possible)."""

import os
import unittest
from unittest import mock

from agentflow.providers import (
    GeminiProvider,
    MockProvider,
    OpenAICompatibleProvider,
    ProviderError,
    get_provider,
)


class TestMockProvider(unittest.TestCase):
    def test_deterministic(self):
        provider = MockProvider()
        self.assertEqual(provider.complete("hello"), provider.complete("hello"))

    def test_includes_prompt_excerpt(self):
        provider = MockProvider()
        out = provider.complete("Summarise the quarterly security report now")
        self.assertIn("Summarise the quarterly security report", out)
        self.assertIn("mock", out.lower())

    def test_different_prompts_differ(self):
        provider = MockProvider()
        self.assertNotEqual(provider.complete("aaa"), provider.complete("bbb"))


class TestGetProvider(unittest.TestCase):
    def test_default_is_mock(self):
        self.assertIsInstance(get_provider(None), MockProvider)
        self.assertIsInstance(get_provider({}), MockProvider)
        self.assertIsInstance(get_provider({"name": "mock"}), MockProvider)

    def test_unknown_provider(self):
        with self.assertRaises(ProviderError):
            get_provider({"name": "nope"})

    def test_openai_requires_env_key(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ProviderError):
                get_provider({"name": "openai"})

    def test_gemini_requires_env_key(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ProviderError):
                get_provider({"name": "gemini"})

    def test_openai_builds_with_key(self):
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test"}):
            provider = get_provider({"name": "openai"})
            self.assertIsInstance(provider, OpenAICompatibleProvider)
            self.assertEqual(provider.base_url, "https://api.openai.com/v1")

    def test_gemini_builds_with_key_and_custom_model(self):
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}):
            provider = get_provider({"name": "gemini", "model": "gemini-2.0-flash"})
            self.assertIsInstance(provider, GeminiProvider)
            self.assertEqual(provider.model, "gemini-2.0-flash")


class TestOpenAIHttp(unittest.TestCase):
    def test_complete_parses_chat_response(self):
        fake_body = (
            b'{"choices": [{"message": {"content": "hello back"}}]}'
        )

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return fake_body

        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test"}):
            provider = OpenAICompatibleProvider()
        with mock.patch("agentflow.providers.urllib.request.urlopen",
                        return_value=FakeResponse()) as urlopen:
            # json.load needs a file-like object; patch json.load instead.
            with mock.patch("agentflow.providers.json.load",
                            return_value={"choices": [{"message": {"content": "hello back"}}]}):
                self.assertEqual(provider.complete("hi"), "hello back")
            self.assertTrue(urlopen.called)


class TestGeminiHttp(unittest.TestCase):
    def test_api_key_is_a_header_not_a_url_query(self):
        """The key must never appear in the request URL (URLs land in
        server logs and proxies); it goes in the x-goog-api-key header."""
        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        captured = {}

        def fake_urlopen(request, timeout=None):
            captured["url"] = request.full_url
            captured["headers"] = dict(request.header_items())
            return FakeResponse()

        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "secret-key"}):
            provider = GeminiProvider()
        with mock.patch("agentflow.providers.urllib.request.urlopen",
                        side_effect=fake_urlopen):
            with mock.patch(
                    "agentflow.providers.json.load",
                    return_value={"candidates": [{"content": {"parts": [
                        {"text": "hello back"}]}}]}):
                self.assertEqual(provider.complete("hi"), "hello back")
        self.assertNotIn("secret-key", captured["url"])
        self.assertNotIn("key=", captured["url"])
        lowered = {k.lower(): v for k, v in captured["headers"].items()}
        self.assertEqual(lowered.get("x-goog-api-key"), "secret-key")


if __name__ == "__main__":
    unittest.main()
