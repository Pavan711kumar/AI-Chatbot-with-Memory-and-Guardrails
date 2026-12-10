"""CLI integration tests for Task 4."""

from __future__ import annotations

import io

from rich.console import Console

from main import main


def test_cli_config_check_masks_api_key(monkeypatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaSecretChatKey9999")
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, width=100)
    code = main(["config-check"], console=console)
    assert code == 0
    out = buf.getvalue()
    assert "****9999" in out
    assert "AIzaSecretChatKey9999" not in out
