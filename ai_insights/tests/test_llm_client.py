from unittest import mock

import pytest
import requests

from ai_insights.llm_client import LLMError, ask_llm_json, parse_json_text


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
