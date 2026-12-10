"""Core SupportChatbot combining guardrails, summarizing memory, and LLM chat."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, Sequence

from chatbot.client import ChatCompletionResult, LLMChatClient
from chatbot.config import ChatbotConfig
from chatbot.guardrails import check_user_input, redact_pii
from chatbot.memory import ConversationMemory
from chatbot.prompts import (
    SUMMARIZER_SYSTEM_PROMPT,
    SUPPORT_SYSTEM_PROMPT,
    build_summarizer_user_prompt,
)


class ChatProvider(Protocol):
    """Protocol implemented by LLMChatClient and deterministic test doubles."""

    def chat(
        self,
        system_prompt: str,
        messages: Sequence[dict[str, str]],
    ) -> ChatCompletionResult: ...


@dataclass(frozen=True)
class BotResponse:
    """Structured response returned by SupportChatbot.respond()."""

    reply_text: str
    blocked: bool
    guardrail_category: str
    detected_pii_types: tuple[str, ...]
    memory_summarized: bool
    latency_ms: float
    total_tokens: int


class SupportChatbot:
    """Customer-support chatbot with PII/safety/scope guardrails and summarizing memory."""

    def __init__(
        self,
        *,
        config: ChatbotConfig,
        memory: ConversationMemory | None = None,
        client: ChatProvider | None = None,
    ) -> None:
        self.config = config
        self.memory = memory or ConversationMemory(
            window_turns=config.memory_window_turns,
            summarize_threshold=config.memory_summarize_threshold,
        )
        self.client: ChatProvider = client or LLMChatClient(config)

    def _summarize_older_turns(self, existing_summary: str, older_turns_text: str) -> str:
        prompt = build_summarizer_user_prompt(existing_summary, older_turns_text)
        res = self.client.chat(
            SUMMARIZER_SYSTEM_PROMPT,
            [{"role": "user", "content": prompt}],
        )
        return res.text

    def respond(self, user_input: str) -> BotResponse:
        """Process one user message through guardrails, memory, and LLM generation."""
        decision = check_user_input(user_input)
        if not decision.allowed:
            return BotResponse(
                reply_text=decision.user_message,
                blocked=True,
                guardrail_category=decision.category,
                detected_pii_types=decision.detected_pii_types,
                memory_summarized=False,
                latency_ms=0.0,
                total_tokens=0,
            )

        clean_input = user_input.replace("\x00", "").strip()
        messages = self.memory.format_messages_for_llm(clean_input)
        completion = self.client.chat(SUPPORT_SYSTEM_PROMPT, messages)

        safe_reply = redact_pii(completion.text)
        summarized = self.memory.add_exchange(
            clean_input,
            safe_reply,
            summarizer=self._summarize_older_turns,
        )

        return BotResponse(
            reply_text=safe_reply,
            blocked=False,
            guardrail_category="ok",
            detected_pii_types=(),
            memory_summarized=summarized,
            latency_ms=completion.latency_ms,
            total_tokens=completion.total_tokens or 0,
        )

    def reset_memory(self) -> None:
        """Clear conversation history and running summary."""
        self.memory.reset()
