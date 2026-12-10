"""Unified multi-turn LLM chat client for Gemini, OpenAI-compatible APIs, and Ollama."""

from __future__ import annotations

import logging
import random
import re
import time
from dataclasses import dataclass
from typing import Any, Sequence

from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types
import openai

from chatbot.config import ChatbotConfig

logger = logging.getLogger(__name__)

_RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({408, 429, 500, 502, 503, 504})
_AUTH_STATUS_CODES: frozenset[int] = frozenset({401, 403})


class ChatClientError(RuntimeError):
    """Raised when chat generation fails unrecoverably."""


@dataclass(frozen=True)
class ChatCompletionResult:
    """Response text and token/latency telemetry from one LLM call."""

    text: str
    latency_ms: float
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None


def _extract_retry_delay_seconds(exc: Exception) -> float | None:
    """Parse server-suggested retry delay from 429/rate-limit error strings."""
    text = str(exc)
    match = re.search(r"retry\s+in\s+(\d+(?:\.\d+)?)s", text, re.IGNORECASE)
    if match:
        return min(65.0, max(1.0, float(match.group(1)) + 1.0))
    return None


def _is_rate_limit_error(exc: Exception) -> bool:
    if isinstance(exc, openai.RateLimitError):
        return True
    if isinstance(exc, genai_errors.APIError) and getattr(exc, "code", None) == 429:
        return True
    if isinstance(exc, openai.APIStatusError) and getattr(exc, "status_code", None) == 429:
        return True
    return False


def _sanitize_error(exc: Exception, api_key: str | None) -> str:
    msg = str(exc) or exc.__class__.__name__
    if api_key and api_key in msg:
        msg = msg.replace(api_key, "[REDACTED]")
    return f"{exc.__class__.__name__}: {msg}"


def _is_retryable_genai(exc: Exception) -> bool:
    if isinstance(exc, genai_errors.ServerError):
        return True
    if isinstance(exc, genai_errors.APIError):
        return getattr(exc, "code", None) in _RETRYABLE_STATUS_CODES
    return isinstance(exc, (TimeoutError, ConnectionError, OSError))


def _is_retryable_openai(exc: Exception) -> bool:
    if isinstance(
        exc,
        (
            openai.APITimeoutError,
            openai.APIConnectionError,
            openai.RateLimitError,
            openai.InternalServerError,
        ),
    ):
        return True
    if isinstance(exc, openai.APIStatusError):
        return getattr(exc, "status_code", None) in _RETRYABLE_STATUS_CODES
    return False


class LLMChatClient:
    """Multi-turn chat client supporting Gemini, OpenAI, and Ollama."""

    def __init__(
        self,
        config: ChatbotConfig,
        *,
        gemini_client: Any | None = None,
        openai_client: Any | None = None,
    ) -> None:
        self._config = config
        self._gemini_client = gemini_client
        self._openai_client = openai_client

    def _get_gemini(self, api_key: str) -> Any:
        if self._gemini_client is None:
            timeout_ms = int(self._config.timeout_seconds * 1000)
            self._gemini_client = genai.Client(
                api_key=api_key,
                http_options=genai_types.HttpOptions(timeout=timeout_ms),
            )
        return self._gemini_client

    def _get_openai(self, api_key: str) -> Any:
        if self._openai_client is None:
            kwargs: dict[str, Any] = {
                "api_key": api_key,
                "timeout": self._config.timeout_seconds,
                "max_retries": 0,
            }
            if self._config.base_url:
                kwargs["base_url"] = self._config.base_url
            self._openai_client = openai.OpenAI(**kwargs)
        return self._openai_client

    def _call_gemini(
        self,
        system_prompt: str,
        messages: Sequence[dict[str, str]],
        api_key: str,
    ) -> tuple[str, int | None, int | None, int | None]:
        extra_sys: list[str] = [system_prompt]
        contents: list[genai_types.Content] = []
        for msg in messages:
            role = msg["role"]
            content = msg["content"]
            if role == "system":
                extra_sys.append(content)
            else:
                g_role = "model" if role == "assistant" else "user"
                contents.append(
                    genai_types.Content(
                        role=g_role,
                        parts=[genai_types.Part.from_text(text=content)],
                    )
                )

        combined_system = "\n\n".join(extra_sys)
        resp = self._get_gemini(api_key).models.generate_content(
            model=self._config.model,
            contents=contents,
            config=genai_types.GenerateContentConfig(
                system_instruction=combined_system,
                temperature=self._config.temperature,
                max_output_tokens=self._config.max_tokens,
            ),
        )
        text = (getattr(resp, "text", None) or "").strip()
        usage = getattr(resp, "usage_metadata", None)
        in_tok = getattr(usage, "prompt_token_count", None) if usage else None
        out_tok = getattr(usage, "candidates_token_count", None) if usage else None
        tot_tok = getattr(usage, "total_token_count", None) if usage else None
        return text, in_tok, out_tok, tot_tok

    def _call_openai(
        self,
        system_prompt: str,
        messages: Sequence[dict[str, str]],
        api_key: str,
    ) -> tuple[str, int | None, int | None, int | None]:
        full_messages = [{"role": "system", "content": system_prompt}] + list(messages)
        comp = self._get_openai(api_key).chat.completions.create(
            model=self._config.model,
            messages=full_messages,
            temperature=self._config.temperature,
            max_tokens=self._config.max_tokens,
        )
        text = ""
        if getattr(comp, "choices", None):
            text = (getattr(comp.choices[0].message, "content", None) or "").strip()
        usage = getattr(comp, "usage", None)
        in_tok = getattr(usage, "prompt_tokens", None) if usage else None
        out_tok = getattr(usage, "completion_tokens", None) if usage else None
        tot_tok = getattr(usage, "total_tokens", None) if usage else None
        return text, in_tok, out_tok, tot_tok

    def chat(
        self,
        system_prompt: str,
        messages: Sequence[dict[str, str]],
    ) -> ChatCompletionResult:
        """Send multi-turn messages to the configured LLM with transient retries."""
        api_key = self._config.require_api_key()
        max_attempts = self._config.max_retries + 1
        start = time.perf_counter()

        for attempt in range(1, max_attempts + 1):
            try:
                if self._config.provider == "gemini":
                    text, in_tok, out_tok, tot_tok = self._call_gemini(
                        system_prompt, messages, api_key
                    )
                else:
                    text, in_tok, out_tok, tot_tok = self._call_openai(
                        system_prompt, messages, api_key
                    )
                elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)
                return ChatCompletionResult(
                    text=text,
                    latency_ms=elapsed_ms,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    total_tokens=tot_tok,
                )
            except (openai.AuthenticationError, openai.PermissionDeniedError) as exc:
                raise ChatClientError(
                    f"Authentication failed: {_sanitize_error(exc, api_key)}"
                ) from exc
            except Exception as exc:  # noqa: BLE001
                if self._config.provider == "gemini" and isinstance(exc, genai_errors.APIError):
                    if getattr(exc, "code", None) in _AUTH_STATUS_CODES:
                        raise ChatClientError(
                            f"Authentication failed: {_sanitize_error(exc, api_key)}"
                        ) from exc
                retryable = (
                    _is_retryable_genai(exc)
                    if self._config.provider == "gemini"
                    else _is_retryable_openai(exc)
                )
                if retryable and attempt < max_attempts:
                    if _is_rate_limit_error(exc):
                        delay = _extract_retry_delay_seconds(exc) or min(60.0, 20.0 * attempt)
                    else:
                        delay = min(8.0, (2 ** (attempt - 1)) * 0.5) + random.uniform(0.0, 0.25)
                    logger.warning(
                        "Transient chat error (attempt %d/%d); retrying in %.2fs: %s",
                        attempt,
                        max_attempts,
                        delay,
                        _sanitize_error(exc, api_key),
                    )
                    time.sleep(delay)
                    continue
                raise ChatClientError(
                    f"Chat completion failed: {_sanitize_error(exc, api_key)}"
                ) from exc

        raise ChatClientError("Unexpected chat retry loop termination.")
