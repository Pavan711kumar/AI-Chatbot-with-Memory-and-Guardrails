"""Unit tests for chatbot.evaluation and 20-conversation test dataset."""

from __future__ import annotations

from pathlib import Path

from chatbot.client import ChatCompletionResult
from chatbot.config import ChatbotConfig
from chatbot.evaluation import load_test_conversations, run_conversation_suite, save_eval_reports


def test_test_conversations_json_has_20_cases() -> None:
    cases_path = Path(__file__).resolve().parent.parent / "data" / "test_conversations.json"
    cases = load_test_conversations(cases_path)
    assert len(cases) == 20


def test_evaluation_suite_and_csv_export(tmp_path: Path) -> None:
    cases = load_test_conversations(Path(__file__).resolve().parent.parent / "data" / "test_conversations.json")[:2]

    class _StubClient:
        def chat(self, system_prompt, messages):
            return ChatCompletionResult(
                text="Starter is $49/mo (100,000 queries) and Growth is $249/mo. Use Bearer auth; query keys return 401.",
                latency_ms=12.0,
                total_tokens=40,
            )

    cfg = ChatbotConfig(provider="gemini", model="gemini-3.5-flash-lite", api_key="k", base_url=None)
    summary = run_conversation_suite(cases=cases, config=cfg, client=_StubClient())
    assert summary.total == 2
    assert summary.passed == 2

    csv_p, md_p = save_eval_reports(summary, results_dir=tmp_path)
    assert csv_p.is_file()
    assert md_p.is_file()
