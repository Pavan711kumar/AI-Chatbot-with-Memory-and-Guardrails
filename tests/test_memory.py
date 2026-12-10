"""Unit tests for chatbot.memory (sliding window + automatic summarization)."""

from __future__ import annotations

import pytest

from chatbot.memory import ConversationMemory


def test_memory_summarizes_when_threshold_reached() -> None:
    mem = ConversationMemory(window_turns=2, summarize_threshold=3)
    calls: list[tuple[str, str]] = []

    def fake_summarizer(prev: str, older: str) -> str:
        calls.append((prev, older))
        return "- User uses Growth plan on ws-123."

    assert mem.add_exchange("Hi, workspace ws-123 on Growth.", "Welcome!", summarizer=fake_summarizer) is False
    assert mem.add_exchange("What is the rate limit?", "300 req/min.", summarizer=fake_summarizer) is False
    assert mem.active_turn_count == 2
    assert mem.summarized_turn_count == 0

    # Turn 3 triggers compaction keeping window_turns=2 and summarizing oldest 1 turn
    assert mem.add_exchange("What about uptime SLA?", "99.90% monthly.", summarizer=fake_summarizer) is True
    assert len(calls) == 1
    assert mem.active_turn_count == 2
    assert mem.summarized_turn_count == 1
    assert "ws-123" in mem.summary

    payload = mem.format_messages_for_llm("Any annual discount?")
    assert payload[0]["role"] == "system"
    assert "ws-123" in payload[0]["content"]
    assert payload[-1] == {"role": "user", "content": "Any annual discount?"}


def test_memory_refuses_to_store_raw_pii() -> None:
    mem = ConversationMemory(window_turns=2, summarize_threshold=3)
    with pytest.raises(ValueError, match="raw PII"):
        mem.add_exchange("My card is 4532-0151-1283-0366", "Blocked")
