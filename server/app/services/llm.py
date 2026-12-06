"""The only module that talks to a language model.

Everything else depends on the small ``LLM`` protocol, so the backend can be swapped (another
local runtime, a hosted API) by adding one class here, and tests pass a fake. The default is
Ollama with a small local model, so no ticket text leaves the machine.

Callers are expected to have redacted and delimited the prompt already
(services/prompting.py). This module only moves text.
"""

import logging
from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated, Protocol

import httpx
from fastapi import Depends

from app.core.config import get_settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Prompt:
    system: str
    user: str


class LLMError(RuntimeError):
    """The model could not be reached or returned something unusable."""


class LLM(Protocol):
    name: str

    def complete(self, prompt: Prompt) -> str:
        """Return the model's answer text. Raises LLMError on any failure."""
        ...


class OllamaLLM:
    """Ollama's /api/chat endpoint, non-streaming, at a low temperature."""

    def __init__(
        self,
        base_url: str,
        model: str,
        timeout: float,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.name = f"ollama:{model}"
        self.model = model
        self._client = httpx.Client(base_url=base_url, timeout=timeout, transport=transport)

    def complete(self, prompt: Prompt) -> str:
        payload = {
            "model": self.model,
            "stream": False,
            "options": {"temperature": 0.2},
            "messages": [
                {"role": "system", "content": prompt.system},
                {"role": "user", "content": prompt.user},
            ],
        }
        try:
            response = self._client.post("/api/chat", json=payload)
            response.raise_for_status()
            content = response.json()["message"]["content"]
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            logger.warning("LLM call failed: %s", exc.__class__.__name__)
            raise LLMError(f"Ollama request failed: {exc.__class__.__name__}") from exc
        if not isinstance(content, str) or not content.strip():
            raise LLMError("Ollama returned an empty answer")
        return content.strip()


class DisabledLLM:
    """For deployments without a model: every call fails, so chat uses its fallback answer."""

    name = "disabled"

    def complete(self, prompt: Prompt) -> str:
        raise LLMError("No LLM is configured (LLM_BACKEND=disabled)")


@lru_cache
def get_llm() -> LLM:
    """The process-wide LLM client (also a FastAPI dependency, overridden in tests)."""
    settings = get_settings()
    if settings.llm_backend == "disabled":
        return DisabledLLM()
    return OllamaLLM(settings.ollama_url, settings.ollama_model, settings.llm_timeout_seconds)


LLMDep = Annotated[LLM, Depends(get_llm)]
