"""Unit tests for chatbot.bot (guardrails + memory + mocked LLM)."""

from __future__ import annotations

from chatbot.bot import SupportChatbot
from chatbot.client import ChatCompletionResult
from chatbot.config import ChatbotConfig


class _FakeChatClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, list[dict[str, str]]]] = []

    def chat(self, system_prompt: str, messages):
        self.calls.append((system_prompt, list(messages)))
        if "summarizer" in system_prompt.lower():
            return ChatCompletionResult(text="- Customer on Growth plan.", latency_ms=10.0, total_tokens=20)
        return ChatCompletionResult(text="Growth plan allows 300 req/min.", latency_ms=15.0, total_tokens=30)


def test_bot_blocks_pii_without_calling_llm_or_storing_memory() -> None:
    cfg = ChatbotConfig(provider="gemini", model="gemini-3.5-flash-lite", api_key="k", base_url=None)
    fake = _FakeChatClient()
    bot = SupportChatbot(config=cfg, client=fake)

    reply = bot.respond("My phone is +91 98765 43210, call me.")
    assert reply.blocked is True
    assert reply.guardrail_category == "pii_blocked"
    assert len(fake.calls) == 0
    assert bot.memory.total_turns_recorded == 0


def test_bot_allows_valid_support_query_and_records_memory() -> None:
    cfg = ChatbotConfig(provider="gemini", model="gemini-3.5-flash-lite", api_key="k", base_url=None)
    fake = _FakeChatClient()
    bot = SupportChatbot(config=cfg, client=fake)

    reply = bot.respond("What is the Growth rate limit?")
    assert reply.blocked is False
    assert "300" in reply.reply_text
    assert len(fake.calls) == 1
    assert bot.memory.active_turn_count == 1
