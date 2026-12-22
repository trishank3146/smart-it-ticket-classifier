"""Checks that the real LLM clients send correctly formatted requests and parse replies,
using fake HTTP responses (no network or API key needed)."""

import json

import pytest
import requests

import llm
from llm import AnthropicClient, LLMError, OpenAICompatibleClient

TOOLS = [{"name": "search_knowledge_base", "description": "Search",
          "parameters": {"type": "object", "properties": {"query": {"type": "string"}}}}]
MESSAGES = [
    {"role": "user", "content": "Triage <ticket>VPN down</ticket>"},
    {"role": "assistant", "text": "", "tool_calls": [{"id": "t1", "name": "search_knowledge_base",
                                                       "input": {"query": "vpn"}}]},
    {"role": "tool_results", "results": [{"id": "t1", "name": "search_knowledge_base", "content": "[]"}]},
]


class FakeResponse:
    def __init__(self, status, data):
        self.status_code, self._data, self.text = status, data, json.dumps(data)

    def json(self):
        return self._data


def capture(monkeypatch, status, data):
    sent = {}

    def fake_post(url, headers, json, timeout):
        sent.update(url=url, headers=headers, body=json)
        return FakeResponse(status, data)
    monkeypatch.setattr(llm.requests, "post", fake_post)
    return sent


def test_anthropic_request_and_tool_call_parsing(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    sent = capture(monkeypatch, 200, {"content": [
        {"type": "text", "text": "Let me check."},
        {"type": "tool_use", "id": "toolu_1", "name": "search_knowledge_base", "input": {"query": "vpn"}}]})
    response = AnthropicClient().chat("system prompt", MESSAGES, TOOLS)

    assert sent["url"] == "https://api.anthropic.com/v1/messages"
    assert sent["headers"]["x-api-key"] == "sk-test"
    assert sent["body"]["system"] == "system prompt"
    assert sent["body"]["tools"][0]["input_schema"]["type"] == "object"
    assert sent["body"]["messages"][1]["content"][0]["type"] == "tool_use"
    assert sent["body"]["messages"][2]["content"][0] == {"type": "tool_result", "tool_use_id": "t1",
                                                          "content": "[]"}
    assert response.text == "Let me check."
    assert response.tool_calls == [{"id": "toolu_1", "name": "search_knowledge_base", "input": {"query": "vpn"}}]


def test_openai_compatible_request_and_tool_call_parsing(monkeypatch):
    monkeypatch.setenv("OPENAI_BASE_URL", "http://localhost:11434/v1")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    sent = capture(monkeypatch, 200, {"choices": [{"message": {"content": None, "tool_calls": [
        {"id": "call_1", "type": "function",
         "function": {"name": "search_knowledge_base", "arguments": "{\"query\": \"vpn\"}"}}]}}]})
    response = OpenAICompatibleClient().chat("system prompt", MESSAGES, TOOLS)

    assert sent["url"] == "http://localhost:11434/v1/chat/completions"     # e.g. local Ollama
    assert "authorization" not in sent["headers"]
    assert sent["body"]["messages"][0] == {"role": "system", "content": "system prompt"}
    assert sent["body"]["messages"][2]["tool_calls"][0]["function"]["arguments"] == "{\"query\": \"vpn\"}"
    assert sent["body"]["messages"][3] == {"role": "tool", "tool_call_id": "t1", "content": "[]"}
    assert sent["body"]["tools"][0]["type"] == "function"
    assert response.tool_calls == [{"id": "call_1", "name": "search_knowledge_base", "input": {"query": "vpn"}}]


def test_http_errors_become_llm_errors(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    capture(monkeypatch, 429, {"error": "rate limited"})
    with pytest.raises(LLMError, match="429"):
        AnthropicClient().chat("s", MESSAGES[:1], TOOLS)

    def unreachable(*args, **kwargs):
        raise requests.ConnectionError("no route")
    monkeypatch.setattr(llm.requests, "post", unreachable)
    with pytest.raises(LLMError, match="Could not reach"):
        AnthropicClient().chat("s", MESSAGES[:1], TOOLS)


def test_missing_api_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(LLMError, match="ANTHROPIC_API_KEY"):
        AnthropicClient().chat("s", MESSAGES[:1], TOOLS)


def test_provider_selection(monkeypatch):
    for var in ("LLM_PROVIDER", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "OPENAI_BASE_URL"):
        monkeypatch.delenv(var, raising=False)
    assert llm.get_client().name == "mock"
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    assert llm.get_client().name == "openai"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    assert llm.get_client().name == "anthropic"
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    assert llm.get_client().name == "mock"
