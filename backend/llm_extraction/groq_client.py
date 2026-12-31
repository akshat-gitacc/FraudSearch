from __future__ import annotations

import json
import os
import re
import threading
import time
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv
from groq import Groq

load_dotenv()

DEFAULT_MODEL = "openai/gpt-oss-120b"
JSON_MODE_UNSUPPORTED_HINTS = (
    "response_format",
    "json_object",
    "json mode",
    "not supported",
    "failed to validate json",
    "json_validate_failed",
)


class GroqClientError(Exception):
    pass


class GroqTruncationError(GroqClientError):
    """Raised when the model response is truncated due to max_tokens."""


def _strip_code_fences(text: str) -> str:
    stripped = text.strip()
    match = re.match(r"^```(?:json)?\s*\r?\n(.*?)\r?\n```\s*$", stripped, re.DOTALL | re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return stripped


def extract_json_object(text: str) -> Dict[str, Any]:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Empty response text.")

    cleaned = _strip_code_fences(text)
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise
        parsed = json.loads(cleaned[start : end + 1])

    if not isinstance(parsed, dict):
        raise ValueError(f"Expected JSON object, got {type(parsed).__name__}.")
    return parsed


def _is_response_format_error(exc: Exception) -> bool:
    message = str(exc).lower()
    return any(hint in message for hint in JSON_MODE_UNSUPPORTED_HINTS)


def _is_retryable_api_error(exc: Exception) -> bool:
    status_code = getattr(exc, "status_code", None)
    if isinstance(status_code, int) and status_code in {408, 429, 500, 502, 503, 504}:
        return True
    name = type(exc).__name__.lower()
    return any(token in name for token in ("ratelimit", "timeout", "connection", "internalserver"))


def is_rate_limit_error_text(exc: Exception) -> bool:
    status_code = getattr(exc, "status_code", None)
    if isinstance(status_code, int) and status_code == 429:
        return True
    text = f"{type(exc).__name__} {exc}".lower()
    return any(
        token in text
        for token in ("rate limit", "ratelimit", "rate_limit", "too many requests", "error code: 429")
    )


def _extract_retry_after_seconds(exc: Exception) -> Optional[float]:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None) if response is not None else None
    if headers:
        raw = headers.get("retry-after") or headers.get("Retry-After")
        if raw is not None:
            try:
                value = float(raw)
                if value >= 0:
                    return min(value, 60.0)
            except (TypeError, ValueError):
                pass
    match = re.search(r"try again in\s+([0-9]+(?:\.[0-9]+)?)\s*(ms|s)?", str(exc), re.IGNORECASE)
    if match:
        amount = float(match.group(1))
        unit = (match.group(2) or "s").lower()
        seconds = amount / 1000.0 if unit == "ms" else amount
        return min(max(0.0, seconds), 60.0)
    return None


class GroqClient:
    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        temperature: float = 0.0,
        max_tokens: int = 4096,
        max_retries: int = 4,
        retry_backoff_seconds: float = 1.0,
        min_request_interval_seconds: float = 0.0,
        timeout: float = 120.0,
        use_json_mode: bool = True,
        client: Any = None,
    ):
        load_dotenv()
        resolved_key = api_key if api_key is not None else os.getenv("GROQ_API_KEY")
        if client is None and not resolved_key:
            raise GroqClientError(
                "GROQ_API_KEY is not set. Add it to your environment or .env file."
            )

        self.model = model or os.getenv("GROQ_MODEL") or DEFAULT_MODEL
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.max_retries = max(1, int(max_retries))
        self.retry_backoff_seconds = max(0.0, float(retry_backoff_seconds))
        self.min_request_interval_seconds = max(0.0, float(min_request_interval_seconds))
        self._last_request_ts = 0.0
        self._cooldown_until_ts = 0.0
        self._pace_lock = threading.Lock()
        self.timeout = timeout
        self.use_json_mode = use_json_mode
        self._client = client if client is not None else Groq(
            api_key=resolved_key,
            timeout=timeout,
        )

    def _create_completion(
        self,
        messages: List[Dict[str, str]],
        use_json_mode: bool,
    ) -> Any:
        kwargs: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }
        if use_json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        return self._client.chat.completions.create(**kwargs)

    def complete_json(
        self,
        messages: List[Dict[str, str]],
        json_mode: Optional[bool] = None,
    ) -> Dict[str, Any]:
        attempt_messages = [dict(msg) for msg in messages]
        active_json_mode = self.use_json_mode if json_mode is None else json_mode
        last_error: Optional[Exception] = None

        for attempt in range(1, self.max_retries + 1):
            with self._pace_lock:
                now = time.monotonic()
                wait_until = self._cooldown_until_ts
                if self.min_request_interval_seconds > 0 and self._last_request_ts > 0:
                    wait_until = max(wait_until, self._last_request_ts + self.min_request_interval_seconds)
                if wait_until > now:
                    time.sleep(wait_until - now)
                self._last_request_ts = time.monotonic()

            try:
                response = self._create_completion(
                    attempt_messages,
                    use_json_mode=active_json_mode,
                )
            except Exception as exc:
                if active_json_mode and _is_response_format_error(exc):
                    active_json_mode = False
                    last_error = exc
                    continue

                last_error = exc
                if attempt < self.max_retries and _is_retryable_api_error(exc):
                    retry_after = _extract_retry_after_seconds(exc)
                    if retry_after is not None:
                        # Add a small buffer so the tokens-per-minute window clears.
                        wait_seconds = min(60.0, retry_after + 5.0)
                    else:
                        wait_seconds = self.retry_backoff_seconds * (2 ** (attempt - 1))
                        if getattr(exc, "status_code", None) == 429 or is_rate_limit_error_text(exc):
                            wait_seconds = max(wait_seconds, min(60.0, 20.0 * attempt))
                    if wait_seconds > 0:
                        with self._pace_lock:
                            self._cooldown_until_ts = max(
                                self._cooldown_until_ts,
                                time.monotonic() + wait_seconds,
                            )
                        time.sleep(wait_seconds)
                    continue
                raise GroqClientError(
                    f"Groq API call failed for model '{self.model}' on attempt {attempt}: {exc}"
                ) from exc

            choices = getattr(response, "choices", None) or []
            if not choices:
                last_error = GroqClientError("Groq returned no completion choices.")
                if attempt < self.max_retries:
                    continue
                raise last_error

            choice = choices[0]
            finish_reason = getattr(choice, "finish_reason", None)
            message = getattr(choice, "message", None)
            content = getattr(message, "content", None) or ""

            if finish_reason == "length":
                raise GroqTruncationError(
                    "Groq response was truncated (finish_reason='length')."
                )

            try:
                return extract_json_object(content)
            except (json.JSONDecodeError, ValueError) as exc:
                last_error = exc
                if attempt < self.max_retries:
                    attempt_messages.append({
                        "role": "assistant",
                        "content": content[:1000],
                    })
                    attempt_messages.append({
                        "role": "user",
                        "content": (
                            f"Your previous output was not valid JSON ({exc}). "
                            "Return ONLY a single valid JSON object matching the requested schema, with no extra text."
                        ),
                    })
                    continue
                raise GroqClientError(
                    f"Malformed JSON from model '{self.model}' after {self.max_retries} attempts: {exc}"
                ) from exc

        raise GroqClientError(
            f"Groq completion failed after {self.max_retries} attempts: {last_error}"
        )
