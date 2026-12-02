from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Protocol

import httpx
from dotenv import load_dotenv

from adapters.http_client import ScrapeError


class LLMConfigurationError(ValueError):
    pass


class LLMProvider(Protocol):
    def complete(self, prompt: str) -> str: ...


class _HttpProvider:
    endpoint = ""

    def __init__(
        self, api_key: str, model: str, transport: httpx.BaseTransport | None = None
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.transport = transport

    def _headers(self) -> dict[str, str]:
        raise NotImplementedError

    def _payload(self, prompt: str) -> dict[str, object]:
        raise NotImplementedError

    def _text(self, payload: object) -> str:
        raise NotImplementedError

    def complete(self, prompt: str) -> str:
        try:
            with httpx.Client(
                timeout=30.0, follow_redirects=False, transport=self.transport
            ) as client:
                response = client.post(
                    self.endpoint, headers=self._headers(), json=self._payload(prompt)
                )
        except httpx.RequestError as exc:
            raise ScrapeError(f"LLM network request failed: {exc}") from exc
        if response.is_error:
            raise ScrapeError(f"LLM provider returned HTTP {response.status_code}")
        try:
            return self._text(response.json())
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise ScrapeError(
                "LLM provider returned an invalid response shape"
            ) from exc


class OpenAIProvider(_HttpProvider):
    endpoint = "https://api.openai.com/v1/chat/completions"

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}"}

    def _payload(self, prompt: str) -> dict[str, object]:
        return {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "response_format": {"type": "json_object"},
        }

    def _text(self, payload: object) -> str:
        if not isinstance(payload, dict):
            raise TypeError("Expected object")
        text = payload["choices"][0]["message"]["content"]
        if not isinstance(text, str):
            raise TypeError("Expected text content")
        return text


class ClaudeProvider(_HttpProvider):
    endpoint = "https://api.anthropic.com/v1/messages"

    def _headers(self) -> dict[str, str]:
        return {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
        }

    def _payload(self, prompt: str) -> dict[str, object]:
        return {
            "model": self.model,
            "max_tokens": 1500,
            "messages": [{"role": "user", "content": prompt}],
        }

    def _text(self, payload: object) -> str:
        if not isinstance(payload, dict):
            raise TypeError("Expected object")
        text = payload["content"][0]["text"]
        if not isinstance(text, str):
            raise TypeError("Expected text content")
        return text


def load_llm_environment() -> None:
    load_dotenv()


def create_llm_provider(
    environ: Mapping[str, str] | None = None,
    transport: httpx.BaseTransport | None = None,
) -> LLMProvider:
    values = os.environ if environ is None else environ
    provider = values.get("LLM_PROVIDER", "").strip().lower()
    model = values.get("LLM_MODEL", "").strip()
    key_name = {"openai": "OPENAI_API_KEY", "claude": "ANTHROPIC_API_KEY"}.get(provider)
    if key_name is None:
        raise LLMConfigurationError("LLM_PROVIDER must be openai or claude")
    api_key = values.get(key_name, "").strip()
    if not model or not api_key:
        raise LLMConfigurationError(f"LLM_MODEL and {key_name} are required")
    provider_type = OpenAIProvider if provider == "openai" else ClaudeProvider
    return provider_type(api_key, model, transport)
