"""
The ONLY file that talks to the AI provider (Google Gemini).

If the team ever switches to another provider (Groq, OpenAI...), only
this file changes. Everything else calls `ask_llm_json(prompt)`.
"""

import json
import logging
import time

import requests

from . import conf

logger = logging.getLogger(__name__)

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
RETRY_BACKOFF_SECONDS = 1.5


class LLMError(Exception):
    """Raised when the AI could not give a usable answer (no key, network
    error, bad JSON...). Callers catch it so the app never crashes."""


class SafetyBlockedError(LLMError):
    """Raised when Gemini safety filters block the prompt or response."""


MODERATION_SAFETY_SETTINGS = [
    {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
    {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"},
]

SAFETY_FINISH_REASONS = {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST"}


def is_configured():
    return bool(conf.gemini_api_key())


def _supports_zero_thinking(model_name):
    lowered = (model_name or "").strip().lower()
    return lowered == "gemini-flash-latest" or lowered.startswith("gemini-2.5-flash")


def _post_gemini(model, api_key, body, timeout):
    try:
        return requests.post(
            GEMINI_URL.format(model=model),
            # The key goes in a header, not the URL, so it never shows up in logs.
            headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
            json=body,
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise LLMError(f"Network error calling Gemini: {exc}") from exc


def ask_llm_json(
    prompt,
    timeout=60,
    response_schema=None,
    allow_harmful_input=False,
    max_retries=1,
):
    """Send a prompt to Gemini and return its answer as a Python dict.

    We ask Gemini to reply in JSON (responseMimeType), so the answer can be
    read by code instead of by a human.
    """
    api_key = conf.gemini_api_key()
    if not api_key:
        raise LLMError("GEMINI_API_KEY is not set")

    model = conf.gemini_model()
    generation_config = {
        "temperature": 0.1,  # low = consistent answers, not creative ones
        "responseMimeType": "application/json",
    }
    if response_schema is not None:
        generation_config["responseSchema"] = response_schema
    if _supports_zero_thinking(model):
        generation_config["thinkingConfig"] = {"thinkingBudget": 0}

    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": generation_config,
    }
    if allow_harmful_input:
        body["safetySettings"] = MODERATION_SAFETY_SETTINGS

    response = None
    for attempt in range(max_retries + 1):
        try:
            response = _post_gemini(model, api_key, body, timeout)
        except LLMError:
            if attempt < max_retries:
                time.sleep(RETRY_BACKOFF_SECONDS)
                continue
            raise

        if (
            response.status_code == 400
            and "thinkingConfig" in generation_config
            and "thinking" in (response.text or "").lower()
        ):
            generation_config.pop("thinkingConfig", None)
            response = _post_gemini(model, api_key, body, timeout)
            break

        if response.status_code == 429 or response.status_code >= 500:
            if attempt < max_retries:
                time.sleep(RETRY_BACKOFF_SECONDS)
                continue

        break

    if response.status_code != 200:
        raise LLMError(f"Gemini returned HTTP {response.status_code}: {response.text[:300]}")

    try:
        payload = response.json()
    except ValueError as exc:
        raise LLMError("Unexpected response format from Gemini") from exc

    if not isinstance(payload, dict):
        raise LLMError("Unexpected response format from Gemini")

    block_reason = (payload.get("promptFeedback") or {}).get("blockReason")
    if block_reason:
        raise SafetyBlockedError(f"Gemini blocked prompt: {block_reason}")

    candidates = payload.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise LLMError("Unexpected response format from Gemini")

    first = candidates[0] if isinstance(candidates[0], dict) else {}
    finish_reason = first.get("finishReason")
    parts = ((first.get("content") or {}).get("parts")) or []
    text = parts[0].get("text") if parts and isinstance(parts[0], dict) else None

    if finish_reason in SAFETY_FINISH_REASONS and not text:
        raise SafetyBlockedError(f"Gemini blocked response: {finish_reason}")

    if not isinstance(text, str):
        raise LLMError("Unexpected response format from Gemini")

    return parse_json_text(text)


def parse_json_text(text):
    """Turn the model's text into a dict, tolerating ```json fences."""
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:]
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise LLMError(f"Model did not return valid JSON: {text[:200]!r}") from exc
    if not isinstance(data, dict):
        raise LLMError("Model returned JSON, but not an object")
    return data
