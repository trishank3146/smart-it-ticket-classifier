"""
AI triage agent.

How it works (an agent loop with tool use):
1. The ticket is sent to the LLM with a system prompt and a list of tools.
2. The LLM decides which tools to call (classify the text, search the knowledge
   base, find similar tickets, read the ticket history). The agent runs each tool
   and sends the results back.
3. When the LLM has enough facts, it returns a JSON suggestion: summary,
   category, priority, a reply to the user, next steps and the runbooks it used.
4. Guardrails validate the JSON. If the LLM fails, times out or returns
   something invalid, the agent falls back to a safe rule-based suggestion.

The agent NEVER changes a ticket itself. Its output is stored as a *pending*
suggestion, and a human support agent must approve (or reject) it.
"""

import json
import re
import time

from classifier import PRIORITY_ORDER, TEAM_ROUTING, classify
from llm import LLMError, get_client
from retrieval import _load_kb, find_similar_tickets, search_knowledge_base

MAX_STEPS = 5
REQUIRED_TOOLS = {"classify_ticket", "search_knowledge_base"}

SYSTEM_PROMPT = """You are an IT support triage assistant working alongside human support agents.
Your job: read one support ticket, gather facts with the tools, and propose a triage decision.

Rules:
- Always call classify_ticket and search_knowledge_base before answering.
- Base the reply and next steps ONLY on the knowledge base articles you retrieved. Do not invent policies.
- Never ask the user for their password or other secrets.
- Security incidents (phishing, malware, data leaks, lost devices) are at least "High" priority.
- Keep the reply short, polite and clear for a non-technical user.
- A human agent will review your suggestion before anything is sent or changed.

When you are done, reply with ONLY a JSON object, no other text:
{
  "summary": "one sentence describing the problem",
  "category": one of %s,
  "priority": one of %s,
  "suggested_reply": "message to send to the user",
  "next_steps": ["step for the support agent", "..."],
  "kb_references": ["KB-00X", "..."]
}""" % (json.dumps(list(TEAM_ROUTING)), json.dumps(PRIORITY_ORDER))

TOOLS = [
    {
        "name": "classify_ticket",
        "description": "Predict the ticket category and priority with the trained ML classifier. "
                       "Returns category, confidence (0-1), priority and the team it routes to.",
        "parameters": {"type": "object",
                       "properties": {"text": {"type": "string", "description": "Ticket title and description"}},
                       "required": ["text"]},
    },
    {
        "name": "search_knowledge_base",
        "description": "Search the IT runbook knowledge base. Returns the most relevant articles "
                       "with their resolution steps.",
        "parameters": {"type": "object",
                       "properties": {"query": {"type": "string", "description": "What to search for"}},
                       "required": ["query"]},
    },
    {
        "name": "find_similar_tickets",
        "description": "Find past tickets with similar text, with their category and status.",
        "parameters": {"type": "object",
                       "properties": {"query": {"type": "string"}},
                       "required": ["query"]},
    },
    {
        "name": "get_ticket_history",
        "description": "Get the change history (audit trail) of the ticket being triaged.",
        "parameters": {"type": "object", "properties": {}},
    },
]


def _run_tool(name: str, arguments: dict, ticket: dict, history_lookup):
    """Execute one tool call. Tools are scoped to the current ticket (least privilege):
    the model can't read or change any other ticket."""
    if name == "classify_ticket":
        result = classify(str(arguments.get("text") or f"{ticket['title']}. {ticket['description']}"))
        return {k: result[k] for k in ("category", "confidence", "priority", "assigned_team")}
    if name == "search_knowledge_base":
        return search_knowledge_base(str(arguments.get("query", "")))
    if name == "find_similar_tickets":
        return find_similar_tickets(str(arguments.get("query", "")), exclude_id=ticket.get("id"))
    if name == "get_ticket_history":
        return history_lookup(ticket["id"]) if ticket.get("id") else []
    return {"error": f"Unknown tool '{name}'"}


def _parse_json(text: str):
    """Extract the JSON object from the model's reply (tolerates extra text or code fences)."""
    match = re.search(r"\{.*\}", text or "", re.S)
    if not match:
        return None
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError:
        return None


def validate(answer, known_kb_ids) -> list:
    """Guardrails: return a list of problems (empty list = valid)."""
    if not isinstance(answer, dict):
        return ["response was not a JSON object"]
    problems = []
    for key in ("summary", "suggested_reply"):
        if not isinstance(answer.get(key), str) or not answer[key].strip():
            problems.append(f"'{key}' is missing")
    if answer.get("category") not in TEAM_ROUTING:
        problems.append(f"invalid category {answer.get('category')!r}")
    if answer.get("priority") not in PRIORITY_ORDER:
        problems.append(f"invalid priority {answer.get('priority')!r}")
    if not isinstance(answer.get("next_steps", []), list):
        problems.append("'next_steps' must be a list")
    bad_refs = [r for r in answer.get("kb_references", []) if r not in known_kb_ids]
    if bad_refs:
        problems.append(f"unknown knowledge base references {bad_refs}")   # catches made-up sources
    if "password" in str(answer.get("suggested_reply", "")).lower() and "reset" not in \
            str(answer.get("suggested_reply", "")).lower():
        problems.append("reply mentions a password without a reset context")
    return problems


def _fallback(ticket: dict, reason: str) -> dict:
    """Safe rule-based suggestion when the LLM is unavailable or its answer is invalid."""
    text = f"{ticket['title']}. {ticket['description']}"
    prediction = classify(text)
    articles = search_knowledge_base(text)
    steps = articles[0]["resolution_steps"][:3] if articles else []
    return {
        "summary": ticket["title"],
        "category": prediction["category"],
        "priority": prediction["priority"],
        "suggested_reply": "Hi, thanks for reporting this. Our support team is looking into it "
                           "and will update you shortly.",
        "next_steps": steps,
        "kb_references": [a["id"] for a in articles],
        "source": "fallback",
        "fallback_reason": reason,
    }


def triage(ticket: dict, history_lookup=lambda ticket_id: [], client=None) -> dict:
    """Run the agent on one ticket. Always returns a suggestion (LLM or fallback) plus a
    trace of every tool call, for transparency and evaluation."""
    client = client or get_client()
    started = time.monotonic()
    trace = []
    messages = [{"role": "user", "content":
                 "Triage this support ticket.\n"
                 f"<ticket>\n{ticket['title']}\n{ticket['description']}\n</ticket>\n"
                 f"Current category: {ticket.get('category', 'unknown')}, "
                 f"priority: {ticket.get('priority', 'unknown')}, status: {ticket.get('status', 'Open')}."}]
    known_kb_ids = {a["id"] for a in _load_kb()[0]}

    result = None
    try:
        for _ in range(MAX_STEPS):
            response = client.chat(SYSTEM_PROMPT, messages, TOOLS)
            if not response.tool_calls:
                answer = _parse_json(response.text)
                problems = validate(answer, known_kb_ids)
                called = {t["tool"] for t in trace}
                if not REQUIRED_TOOLS <= called:
                    problems.append(f"skipped required tools {sorted(REQUIRED_TOOLS - called)}")
                result = _fallback(ticket, "; ".join(problems)) if problems else {**answer, "source": "llm"}
                break
            messages.append({"role": "assistant", "text": response.text, "tool_calls": response.tool_calls})
            results = []
            for call in response.tool_calls:
                output = _run_tool(call["name"], call.get("input") or {}, ticket, history_lookup)
                trace.append({"tool": call["name"], "input": call.get("input") or {},
                              "result_preview": json.dumps(output)[:300]})
                results.append({"id": call["id"], "name": call["name"], "content": json.dumps(output)})
            messages.append({"role": "tool_results", "results": results})
        if result is None:
            result = _fallback(ticket, f"agent did not finish within {MAX_STEPS} steps")
    except LLMError as exc:
        result = _fallback(ticket, str(exc))

    result.setdefault("fallback_reason", None)
    result["next_steps"] = [str(s) for s in result.get("next_steps", [])]
    result["kb_references"] = [str(r) for r in result.get("kb_references", [])]
    result["tool_trace"] = trace
    result["model"] = f"{client.name}:{getattr(client, 'model', '')}"
    result["latency_ms"] = round((time.monotonic() - started) * 1000)
    return result
