from unittest import mock

import pytest
import requests

from ai_insights.llm_client import (
    LLMError,
    SafetyBlockedError,
    ask_llm_json,
    parse_json_text,
)


def _gemini_response(text, status=200):
    response = mock.Mock(status_code=status, text="error body")
    response.json.return_value = {"candidates": [{"content": {"parts": [{"text": text}]}}]}
    return response


def test_parse_json_text_plain_and_fenced():
    assert parse_json_text('{"a": 1}') == {"a": 1}
    assert parse_json_text('```json\n{"a": 1}\n```') == {"a": 1}


def test_parse_json_text_rejects_garbage():
    with pytest.raises(LLMError):
        parse_json_text("not json")
    with pytest.raises(LLMError):
        parse_json_text("[1, 2]")


def test_missing_api_key_raises(settings):
    settings.GEMINI_API_KEY = ""
    with pytest.raises(LLMError):
        ask_llm_json("hi")


@mock.patch("ai_insights.llm_client.requests.post")
def test_successful_call_sends_key_in_header(post, settings):
    settings.GEMINI_API_KEY = "secret"
    settings.GEMINI_MODEL = "gemini-test"
    post.return_value = _gemini_response('{"sentiment": "positive"}')

    assert ask_llm_json("prompt") == {"sentiment": "positive"}
    url = post.call_args.args[0]
    assert "gemini-test:generateContent" in url
    assert "secret" not in url
    assert post.call_args.kwargs["headers"]["x-goog-api-key"] == "secret"


@mock.patch("ai_insights.llm_client.requests.post")
def test_http_error_raises(post):
    post.return_value = _gemini_response("", status=429)
    with pytest.raises(LLMError):
        ask_llm_json("prompt")


@mock.patch("ai_insights.llm_client.requests.post", side_effect=requests.ConnectionError("down"))
def test_network_error_raises(post):
    with pytest.raises(LLMError):
        ask_llm_json("prompt")


@mock.patch("ai_insights.llm_client.requests.post")
def test_unexpected_format_raises(post):
    response = mock.Mock(status_code=200)
    response.json.return_value = {"candidates": []}
    post.return_value = response
    with pytest.raises(LLMError):
        ask_llm_json("prompt")


@mock.patch("ai_insights.llm_client.requests.post")
def test_prompt_feedback_safety_block_raises(post):
    response = mock.Mock(status_code=200)
    response.json.return_value = {"promptFeedback": {"blockReason": "SAFETY"}}
    post.return_value = response
    with pytest.raises(SafetyBlockedError):
        ask_llm_json("prompt")


@mock.patch("ai_insights.llm_client.requests.post")
def test_candidate_finish_reason_safety_raises(post):
    response = mock.Mock(status_code=200)
    response.json.return_value = {
        "candidates": [{"finishReason": "SAFETY", "content": {"parts": []}}]
    }
    post.return_value = response
    with pytest.raises(SafetyBlockedError):
        ask_llm_json("prompt")


@mock.patch("ai_insights.llm_client.requests.post")
def test_sends_response_schema_and_moderation_safety_settings(post, settings):
    settings.GEMINI_API_KEY = "secret"
    post.return_value = _gemini_response('{"sentiment": "positive"}')
    schema = {"type": "OBJECT", "properties": {"sentiment": {"type": "STRING"}}}

    ask_llm_json("prompt", response_schema=schema, allow_harmful_input=True)

    payload = post.call_args.kwargs["json"]
    assert payload["generationConfig"]["responseSchema"] == schema
    assert payload["generationConfig"]["thinkingConfig"] == {"thinkingBudget": 0}
    assert len(payload["safetySettings"]) == 4
    assert all(entry["threshold"] == "BLOCK_NONE" for entry in payload["safetySettings"])


@mock.patch("ai_insights.llm_client.time.sleep")
@mock.patch("ai_insights.llm_client.requests.post")
def test_retries_once_on_timeout_then_succeeds(post, sleep):
    post.side_effect = [
        requests.Timeout("read timed out"),
        _gemini_response('{"sentiment": "positive"}'),
    ]

    assert ask_llm_json("prompt") == {"sentiment": "positive"}
    assert post.call_count == 2
    sleep.assert_called_once()


@mock.patch("ai_insights.llm_client.requests.post")
def test_falls_back_when_thinking_config_rejected(post):
    rejected = mock.Mock(status_code=400, text="Unknown name thinkingConfig in generationConfig")
    post.side_effect = [rejected, _gemini_response('{"sentiment": "neutral"}')]

    assert ask_llm_json("prompt") == {"sentiment": "neutral"}
    assert post.call_count == 2
    second_payload = post.call_args.kwargs["json"]
    assert "thinkingConfig" not in second_payload["generationConfig"]
