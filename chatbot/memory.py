"""Conversation memory with sliding window and automatic summarization."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable

from chatbot.guardrails import detect_pii, redact_pii

SummarizerFn = Callable[[str, str], str]


@dataclass(frozen=True)
class ChatMessage:
    """Single stored conversation turn message."""

    role: str  # "user" or "assistant"
    content: str
    timestamp_utc: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


def _fallback_summary(existing_summary: str, older_turns_text: str) -> str:
    """Deterministic fallback summary if LLM summarization is omitted or fails."""
    lines = [ln.strip() for ln in older_turns_text.splitlines() if ln.strip()]
    snippet = " | ".join(lines[:4])[:320]
    if existing_summary:
        return f"{existing_summary}\n- Earlier context: {snippet}"
    return f"- Earlier context: {snippet}"


class ConversationMemory:
    """Maintains recent chat turns verbatim and summarizes older turns when history grows."""

    def __init__(
        self,
        *,
        window_turns: int = 3,
        summarize_threshold: int = 4,
    ) -> None:
        if window_turns < 1:
            raise ValueError("window_turns must be >= 1.")
        if summarize_threshold <= window_turns:
            raise ValueError("summarize_threshold must be > window_turns.")
        self.window_turns = window_turns
        self.summarize_threshold = summarize_threshold
        self.summary: str = ""
        self.recent_messages: list[ChatMessage] = []
        self.summarized_turn_count: int = 0
        self.total_turns_recorded: int = 0

    def reset(self) -> None:
        """Clear all stored history and summary."""
        self.summary = ""
        self.recent_messages.clear()
        self.summarized_turn_count = 0
        self.total_turns_recorded = 0

    @property
    def active_turn_count(self) -> int:
        return len(self.recent_messages) // 2

    def add_exchange(
        self,
        user_text: str,
        assistant_text: str,
        *,
        summarizer: SummarizerFn | None = None,
    ) -> bool:
        """Store a verified non-PII user/assistant turn and summarize older turns if threshold reached.

        Returns True if a memory compaction/summarization occurred on this turn.
        """
        if detect_pii(user_text):
            raise ValueError("Refusing to store user message containing raw PII in memory.")

        safe_assistant = redact_pii(assistant_text) if detect_pii(assistant_text) else assistant_text
        self.recent_messages.append(ChatMessage(role="user", content=user_text.strip()))
        self.recent_messages.append(ChatMessage(role="assistant", content=safe_assistant.strip()))
        self.total_turns_recorded += 1

        if self.active_turn_count >= self.summarize_threshold:
            keep_messages = self.window_turns * 2
            older = self.recent_messages[:-keep_messages]
            self.recent_messages = self.recent_messages[-keep_messages:]

            older_text = "\n".join(f"{m.role.upper()}: {m.content}" for m in older)
            if summarizer is not None:
                try:
                    new_summary = summarizer(self.summary, older_text).strip()
                except Exception:  # noqa: BLE001
                    new_summary = _fallback_summary(self.summary, older_text)
            else:
                new_summary = _fallback_summary(self.summary, older_text)

            self.summary = redact_pii(new_summary)
            self.summarized_turn_count += len(older) // 2
            return True

        return False

    def format_messages_for_llm(self, current_user_input: str) -> list[dict[str, str]]:
        """Build chat history payload combining summary context + recent verbatim turns."""
        messages: list[dict[str, str]] = []
        if self.summary:
            messages.append(
                {
                    "role": "system",
                    "content": f"Summary of earlier conversation:\n{self.summary}",
                }
            )
        for msg in self.recent_messages:
            messages.append({"role": msg.role, "content": msg.content})
        messages.append({"role": "user", "content": current_user_input.strip()})
        return messages
