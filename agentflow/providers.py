"""Pluggable LLM providers (stdlib only -- ``urllib`` for HTTP).

Providers are selected in the workflow file under ``provider:``:

* ``mock`` -- deterministic, offline, no key. Used by tests, examples and
  ``--dry-run``. Returns a predictable summary derived from the prompt.
* ``openai`` -- any OpenAI-compatible ``/chat/completions`` endpoint.
  Key comes from the environment variable named in ``api_key_env``.
* ``gemini`` -- Google Gemini ``generateContent`` REST API, key from env.

Keys are NEVER read from the workflow file itself -- only the *name* of the
environment variable is. A workflow committed to git therefore never leaks
a credential.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

PROVIDERS = ("mock", "openai", "gemini")


class ProviderError(RuntimeError):
    """Raised when an LLM provider call fails."""


class BaseProvider:
    name = "base"

    def complete(self, prompt: str, model: str | None = None) -> str:
        raise NotImplementedError


class MockProvider(BaseProvider):
    """Deterministic offline provider.

    No network, no key, same output for the same prompt -- so example
    workflows and tests run anywhere, including CI with no secrets.
    """

    name = "mock"

    def complete(self, prompt: str, model: str | None = None) -> str:
        text = " ".join(prompt.split())
        head = text[:120]
        if len(text) > 120:
            head += "..."
        return (
            "[mock provider — offline, no API key used]\n"
            f"Summary: {head}"
        )


class OpenAICompatibleProvider(BaseProvider):
    """OpenAI-compatible chat completions API (OpenAI, Ollama, etc.)."""

    name = "openai"

    def __init__(
        self,
        api_key_env: str = "OPENAI_API_KEY",
        base_url: str = "https://api.openai.com/v1",
        model: str = "gpt-4o-mini",
        timeout: int = 60,
    ) -> None:
        self.api_key = os.environ.get(api_key_env)
        if not self.api_key:
            raise ProviderError(
                f"environment variable {api_key_env} is not set; "
                "set it before running a workflow with the openai provider"
            )
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    def complete(self, prompt: str, model: str | None = None) -> str:
        payload = json.dumps(
            {
                "model": model or self.model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0,
            }
        ).encode()
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=payload,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as resp:
                data = json.load(resp)
        except urllib.error.HTTPError as exc:
            raise ProviderError(
                f"openai-compatible provider returned HTTP {exc.code}"
            ) from exc
        except urllib.error.URLError as exc:
            raise ProviderError(f"openai-compatible provider unreachable: {exc}") from exc
        try:
            return data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError("unexpected response shape from openai-compatible provider") from exc


class GeminiProvider(BaseProvider):
    """Google Gemini REST API (``generateContent``)."""

    name = "gemini"

    def __init__(
        self,
        api_key_env: str = "GEMINI_API_KEY",
        model: str = "gemini-2.5-flash",
        timeout: int = 60,
    ) -> None:
        self.api_key = os.environ.get(api_key_env)
        if not self.api_key:
            raise ProviderError(
                f"environment variable {api_key_env} is not set; "
                "set it before running a workflow with the gemini provider"
            )
        self.model = model
        self.timeout = timeout

    def complete(self, prompt: str, model: str | None = None) -> str:
        model_name = model or self.model
        # The API key is sent as a header, never in the URL query string:
        # URLs land in server access logs, proxies and error reports, and
        # a key in ?key= leaks there.
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model_name}:generateContent"
        )
        payload = json.dumps(
            {"contents": [{"parts": [{"text": prompt}]}]}
        ).encode()
        request = urllib.request.Request(
            url,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": self.api_key,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as resp:
                data = json.load(resp)
        except urllib.error.HTTPError as exc:
            raise ProviderError(f"gemini provider returned HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            raise ProviderError(f"gemini provider unreachable: {exc}") from exc
        try:
            return data["candidates"][0]["content"]["parts"][0]["text"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError("unexpected response shape from gemini provider") from exc


def get_provider(config: dict | None) -> BaseProvider:
    """Build the provider described by the workflow's ``provider:`` block."""
    config = config or {}
    name = str(config.get("name", "mock")).lower()
    if name == "mock":
        return MockProvider()
    if name == "openai":
        return OpenAICompatibleProvider(
            api_key_env=str(config.get("api_key_env", "OPENAI_API_KEY")),
            base_url=str(config.get("base_url", "https://api.openai.com/v1")),
            model=str(config.get("model", "gpt-4o-mini")),
            timeout=int(config.get("timeout", 60)),
        )
    if name == "gemini":
        return GeminiProvider(
            api_key_env=str(config.get("api_key_env", "GEMINI_API_KEY")),
            model=str(config.get("model", "gemini-2.5-flash")),
            timeout=int(config.get("timeout", 60)),
        )
    raise ProviderError(
        f"unknown provider {name!r}; available providers: {', '.join(PROVIDERS)}"
    )
