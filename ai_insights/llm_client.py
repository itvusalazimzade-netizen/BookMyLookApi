"""
The ONLY file that talks to the AI provider (Google Gemini).

If the team ever switches to another provider (Groq, OpenAI...), only
this file changes. Everything else calls `ask_llm_json(prompt)`.
"""

import json
import logging

import requests

from . import conf

logger = logging.getLogger(__name__)

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


class LLMError(Exception):
    """Raised when the AI could not give a usable answer (no key, network
    error, bad JSON...). Callers catch it so the app never crashes."""


def is_configured():
    return bool(conf.gemini_api_key())


def ask_llm_json(prompt, timeout=25):
    """Send a prompt to Gemini and return its answer as a Python dict.

    We ask Gemini to reply in JSON (responseMimeType), so the answer can be
    read by code instead of by a human.
    """
    api_key = conf.gemini_api_key()
    if not api_key:
        raise LLMError("GEMINI_API_KEY is not set")

    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.1,  # low = consistent answers, not creative ones
            "responseMimeType": "application/json",
        },
    }
    try:
        response = requests.post(
            GEMINI_URL.format(model=conf.gemini_model()),
            # The key goes in a header, not the URL, so it never shows up in logs.
            headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
            json=body,
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise LLMError(f"Network error calling Gemini: {exc}") from exc

    if response.status_code != 200:
        raise LLMError(f"Gemini returned HTTP {response.status_code}: {response.text[:300]}")

    try:
        text = response.json()["candidates"][0]["content"]["parts"][0]["text"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise LLMError("Unexpected response format from Gemini") from exc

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
