"""
LLM client with tool use (function calling).

One small interface, three providers:
- "anthropic": Anthropic Messages API (Claude models)
- "openai":    any OpenAI-compatible Chat Completions API, e.g. OpenAI, Groq,
               or a free local model with Ollama (OPENAI_BASE_URL=http://localhost:11434/v1)
- "mock":      a deterministic offline model used by the tests and when no API key
               is configured, so the app and test suite never need network access

The agent talks to every provider in the same internal format:
  messages: {"role": "user", "content": str}
            {"role": "assistant", "text": str, "tool_calls": [{"id", "name", "input"}]}
            {"role": "tool_results", "results": [{"id", "name", "content"}]}
  response: LLMResponse(text, tool_calls)
"""

import json
import os
import re
from dataclasses import dataclass, field

import requests


class LLMError(Exception):
    """Raised when the LLM provider can't be reached or returns an error."""


@dataclass
class LLMResponse:
    text: str = ""
    tool_calls: list = field(default_factory=list)   # [{"id", "name", "input"}]


def get_client():
    provider = os.getenv("LLM_PROVIDER", "").lower()
    if not provider:
        if os.getenv("ANTHROPIC_API_KEY"):
            provider = "anthropic"
        elif os.getenv("OPENAI_API_KEY") or os.getenv("OPENAI_BASE_URL"):
            provider = "openai"
        else:
            provider = "mock"
    if provider == "anthropic":
        return AnthropicClient()
    if provider == "openai":
        return OpenAICompatibleClient()
    return MockClient()


def _post(url, headers, body, timeout):
    try:
        response = requests.post(url, headers=headers, json=body, timeout=timeout)
    except requests.RequestException as exc:
        raise LLMError(f"Could not reach the LLM provider: {exc}") from exc
    if response.status_code != 200:
        raise LLMError(f"LLM provider returned HTTP {response.status_code}: {response.text[:300]}")
    return response.json()


class AnthropicClient:
    name = "anthropic"

    def __init__(self):
        self.api_key = os.getenv("ANTHROPIC_API_KEY", "")
        self.model = os.getenv("LLM_MODEL", "claude-haiku-5-5")
        self.timeout = float(os.getenv("LLM_TIMEOUT", "30"))

    def chat(self, system: str, messages: list, tools: list) -> LLMResponse:
        if not self.api_key:
            raise LLMError("ANTHROPIC_API_KEY is not set")
        body = {
            "model": self.model,
            "max_tokens": 1024,
            "temperature": 0,
            "system": system,
            "messages": [self._convert(m) for m in messages],
            "tools": [{"name": t["name"], "description": t["description"],
                       "input_schema": t["parameters"]} for t in tools],
        }
        data = _post("https://api.anthropic.com/v1/messages",
                     {"x-api-key": self.api_key, "anthropic-version": "2023-06-01",
                      "content-type": "application/json"}, body, self.timeout)
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        calls = [{"id": b["id"], "name": b["name"], "input": b.get("input", {})}
                 for b in data.get("content", []) if b.get("type") == "tool_use"]
        return LLMResponse(text=text, tool_calls=calls)

    @staticmethod
    def _convert(m):
        if m["role"] == "user":
            return {"role": "user", "content": m["content"]}
        if m["role"] == "assistant":
            blocks = [{"type": "text", "text": m["text"]}] if m.get("text") else []
            blocks += [{"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["input"]}
                       for c in m.get("tool_calls", [])]
            return {"role": "assistant", "content": blocks}
        return {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": r["id"], "content": r["content"]} for r in m["results"]]}


class OpenAICompatibleClient:
    name = "openai"

    def __init__(self):
        self.api_key = os.getenv("OPENAI_API_KEY", "")
        self.base_url = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        self.model = os.getenv("LLM_MODEL", "gpt-4o-mini")
        self.timeout = float(os.getenv("LLM_TIMEOUT", "30"))

    def chat(self, system: str, messages: list, tools: list) -> LLMResponse:
        converted = [{"role": "system", "content": system}]
        for m in messages:
            if m["role"] == "user":
                converted.append({"role": "user", "content": m["content"]})
            elif m["role"] == "assistant":
                msg = {"role": "assistant", "content": m.get("text") or None}
                if m.get("tool_calls"):
                    msg["tool_calls"] = [{"id": c["id"], "type": "function",
                                          "function": {"name": c["name"], "arguments": json.dumps(c["input"])}}
                                         for c in m["tool_calls"]]
                converted.append(msg)
            else:
                converted += [{"role": "tool", "tool_call_id": r["id"], "content": r["content"]}
                              for r in m["results"]]
        body = {
            "model": self.model,
            "temperature": 0,
            "messages": converted,
            "tools": [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                        "parameters": t["parameters"]}} for t in tools],
        }
        headers = {"content-type": "application/json"}
        if self.api_key:
            headers["authorization"] = f"Bearer {self.api_key}"
        data = _post(f"{self.base_url}/chat/completions", headers, body, self.timeout)
        try:
            message = data["choices"][0]["message"]
        except (KeyError, IndexError) as exc:
            raise LLMError("Unexpected response format from the LLM provider") from exc
        calls = []
        for c in message.get("tool_calls") or []:
            try:
                arguments = json.loads(c["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                arguments = {}
            calls.append({"id": c["id"], "name": c["function"]["name"], "input": arguments})
        return LLMResponse(text=message.get("content") or "", tool_calls=calls)


class MockClient:
    """A scripted stand-in for a real LLM. It follows the same protocol: first it asks
    for tools, then it writes the final JSON from the tool results. Deterministic,
    free and offline, which makes the agent loop testable."""

    name = "mock"
    model = "mock-llm"

    def chat(self, system: str, messages: list, tools: list) -> LLMResponse:
        ticket_text = re.search(r"<ticket>(.*?)</ticket>", messages[0]["content"], re.S).group(1).strip()
        results = {r["name"]: json.loads(r["content"])
                   for m in messages if m["role"] == "tool_results" for r in m["results"]}

        if not results:   # step 1: gather facts with tools
            return LLMResponse(tool_calls=[
                {"id": "call_1", "name": "classify_ticket", "input": {"text": ticket_text}},
                {"id": "call_2", "name": "search_knowledge_base", "input": {"query": ticket_text}},
                {"id": "call_3", "name": "find_similar_tickets", "input": {"query": ticket_text}},
            ])

        # step 2: answer from the tool results
        prediction = results.get("classify_ticket", {})
        articles = results.get("search_knowledge_base", [])
        steps = articles[0]["resolution_steps"][:3] if articles else []
        first_line = ticket_text.splitlines()[0]
        category = prediction.get("category", "support")
        article = "an" if category[0].lower() in "aeiou" else "a"
        answer = {
            "summary": f"User reports: {first_line[:140]}",
            "category": prediction.get("category", "Software"),
            "priority": prediction.get("priority", "Medium"),
            "suggested_reply": (f"Hi, thanks for reporting this. We've logged it as {article} "
                                f"{category} issue and the "
                                f"{prediction.get('assigned_team', 'support')} team is working on it. "
                                "We'll update you here as soon as we have news."),
            "next_steps": steps,
            "kb_references": [a["id"] for a in articles],
        }
        return LLMResponse(text=json.dumps(answer))
