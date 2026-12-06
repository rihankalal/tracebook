"""Test doubles for the LLM."""

from collections.abc import Callable

from app.services.llm import LLMError, Prompt


class FakeLLM:
    """Records every prompt and answers with ``reply`` (a string or a function of the prompt)."""

    name = "fake"

    def __init__(self, reply: str | Callable[[Prompt], str] = "Fake answer.") -> None:
        self.reply = reply
        self.prompts: list[Prompt] = []
        self.fail = False

    def complete(self, prompt: Prompt) -> str:
        self.prompts.append(prompt)
        if self.fail:
            raise LLMError("fake failure")
        return self.reply(prompt) if callable(self.reply) else self.reply
