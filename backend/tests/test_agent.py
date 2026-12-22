"""AI triage agent tests: tool use, retrieval, guardrails, fallback, human approval,
logging and metrics. All offline, using the mock LLM or small fake LLMs."""

import json

import agent
import observability
from conftest import new_ticket
from llm import LLMError, LLMResponse, MockClient
from retrieval import search_knowledge_base

TICKET = {"id": None, "title": "Clicked phishing link",
          "description": "I clicked a suspicious link in a phishing email by mistake"}


# ---------- retrieval ----------

def test_knowledge_base_retrieval_finds_the_right_runbook():
    cases = {"VPN keeps disconnecting from home": "KB-001", "clicked a phishing link": "KB-007",
             "printer paper jam": "KB-006", "account locked out": "KB-002",
             "SQL deadlock in production": "KB-008"}
    for query, expected in cases.items():
        results = search_knowledge_base(query)
        assert results[0]["id"] == expected
        assert results[0]["resolution_steps"]


# ---------- agent loop ----------

def test_agent_uses_tools_and_returns_valid_suggestion():
    result = agent.triage(TICKET, client=MockClient())
    assert result["source"] == "llm"
    assert {"classify_ticket", "search_knowledge_base"} <= {t["tool"] for t in result["tool_trace"]}
    assert result["category"] == "Security" and result["priority"] in ("High", "Critical")
    assert "KB-007" in result["kb_references"]
    assert agent.validate(result, {"KB-007", "KB-003", "KB-002"}) == []


class FakeLLM:
    """Replays a fixed list of responses."""
    name, model = "fake", "fake-1"

    def __init__(self, responses):
        self.responses = list(responses)

    def chat(self, system, messages, tools):
        return self.responses.pop(0)


def _tool_round():
    return LLMResponse(tool_calls=[
        {"id": "a", "name": "classify_ticket", "input": {"text": "phishing"}},
        {"id": "b", "name": "search_knowledge_base", "input": {"query": "phishing"}}])


def test_guardrails_reject_invalid_category_and_made_up_sources():
    bad = LLMResponse(text=json.dumps({"summary": "x", "category": "Weather", "priority": "High",
                                       "suggested_reply": "hi", "next_steps": [], "kb_references": ["KB-999"]}))
    result = agent.triage(TICKET, client=FakeLLM([_tool_round(), bad]))
    assert result["source"] == "fallback"
    assert "invalid category" in result["fallback_reason"]
    assert "KB-999" in result["fallback_reason"]


def test_guardrail_requires_tools_before_answering():
    lazy = LLMResponse(text=json.dumps({"summary": "x", "category": "Security", "priority": "High",
                                        "suggested_reply": "hi", "next_steps": [], "kb_references": []}))
    result = agent.triage(TICKET, client=FakeLLM([lazy]))
    assert result["source"] == "fallback" and "skipped required tools" in result["fallback_reason"]


def test_agent_accepts_json_wrapped_in_text():
    good = {"summary": "Phishing link clicked", "category": "Security", "priority": "High",
            "suggested_reply": "Please disconnect from the network.", "next_steps": ["Reset password"],
            "kb_references": ["KB-007"]}
    reply = LLMResponse(text="Here is my answer:\n```json\n" + json.dumps(good) + "\n```")
    result = agent.triage(TICKET, client=FakeLLM([_tool_round(), reply]))
    assert result["source"] == "llm" and result["summary"] == "Phishing link clicked"


def test_agent_falls_back_gracefully_when_llm_is_down():
    class Down:
        name, model = "down", "x"

        def chat(self, *args):
            raise LLMError("timeout")
    result = agent.triage(TICKET, client=Down())
    assert result["source"] == "fallback" and "timeout" in result["fallback_reason"]
    assert result["category"] == "Security" and result["suggested_reply"]


def test_agent_stops_after_max_steps():
    endless = FakeLLM([_tool_round() for _ in range(agent.MAX_STEPS)])
    result = agent.triage(TICKET, client=endless)
    assert result["source"] == "fallback" and "did not finish" in result["fallback_reason"]


def test_unknown_tool_is_handled():
    weird = LLMResponse(tool_calls=[{"id": "z", "name": "delete_all_tickets", "input": {}}])
    result = agent.triage(TICKET, client=FakeLLM([weird, _tool_round(), LLMResponse(text="not json")]))
    assert result["source"] == "fallback"
    assert "Unknown tool" in result["tool_trace"][0]["result_preview"]


# ---------- human-in-the-loop API ----------

def test_ai_triage_creates_pending_suggestion_without_changing_ticket(staff, asha):
    t = new_ticket(asha, "Phishing", "I clicked a suspicious link in a phishing email").get_json()
    res = staff.post(f"/api/tickets/{t['id']}/ai-triage")
    assert res.status_code == 201
    s = res.get_json()
    assert s["status"] == "pending" and s["source"] == "llm"
    assert s["tool_trace"] and s["kb_references"]
    # Nothing on the ticket changed: a human must approve first
    assert staff.get(f"/api/tickets/{t['id']}").get_json()["category"] == t["category"]


def test_approve_applies_changes_and_is_audited(staff):
    t = new_ticket(staff, "Door badge", "The door badge reader at reception is not opening").get_json()
    s = staff.post(f"/api/tickets/{t['id']}/ai-triage").get_json()
    db_suggestion = {"category": "Hardware"}
    import db
    db.execute("UPDATE ai_suggestions SET category = %s WHERE id = %s", (db_suggestion["category"], s["id"]))

    res = staff.post(f"/api/ai-suggestions/{s['id']}/approve", json={"final_reply": "Edited by a human"})
    body = res.get_json()
    assert body["suggestion"]["status"] == "approved"
    assert body["suggestion"]["reviewed_by"] == "agent@test.com"
    assert body["suggestion"]["final_reply"] == "Edited by a human"
    assert body["ticket"]["category"] == "Hardware"
    actions = [h["action"] for h in staff.get(f"/api/tickets/{t['id']}/history").get_json()]
    assert "ai_triage_requested" in actions and "ai_suggestion_approved" in actions
    # Can't approve twice
    assert staff.post(f"/api/ai-suggestions/{s['id']}/approve").status_code == 409


def test_approve_without_applying_changes(staff):
    t = new_ticket(staff, "VPN", "VPN keeps disconnecting").get_json()
    s = staff.post(f"/api/tickets/{t['id']}/ai-triage").get_json()
    body = staff.post(f"/api/ai-suggestions/{s['id']}/approve",
                      json={"apply_category": False, "apply_priority": False}).get_json()
    assert body["ticket"]["category"] == t["category"] and body["ticket"]["priority"] == t["priority"]


def test_reject_suggestion(staff):
    t = new_ticket(staff, "VPN", "VPN keeps disconnecting").get_json()
    s = staff.post(f"/api/tickets/{t['id']}/ai-triage").get_json()
    rejected = staff.post(f"/api/ai-suggestions/{s['id']}/reject", json={"note": "Wrong team"}).get_json()
    assert rejected["status"] == "rejected" and rejected["review_note"] == "Wrong team"
    assert staff.post(f"/api/ai-suggestions/{s['id']}/reject").status_code == 409
    assert staff.post("/api/ai-suggestions/999/approve").status_code == 404
    assert len(staff.get(f"/api/tickets/{t['id']}/ai-suggestions").get_json()) == 1


def test_ai_approval_rate_in_summary(staff):
    t = new_ticket(staff, "VPN", "VPN keeps disconnecting").get_json()
    a = staff.post(f"/api/tickets/{t['id']}/ai-triage").get_json()
    b = staff.post(f"/api/tickets/{t['id']}/ai-triage").get_json()
    staff.post(f"/api/ai-suggestions/{a['id']}/approve")
    staff.post(f"/api/ai-suggestions/{b['id']}/reject")
    assert staff.get("/api/reports/summary").get_json()["ai_approval_rate_pct"] == 50.0


# ---------- observability ----------

def test_metrics_and_request_ids(admin, staff):
    t = new_ticket(staff, "VPN", "VPN keeps disconnecting").get_json()
    res = staff.post(f"/api/tickets/{t['id']}/ai-triage")
    assert len(res.headers["X-Request-ID"]) > 0
    metrics = admin.get("/api/metrics").get_json()
    assert metrics["events"]["tickets_created"] == 1
    assert metrics["events"]["agent_runs"] == 1
    assert metrics["requests_total"] >= 3 and "p95" in metrics["latency_ms"]
    text = admin.get("/api/metrics?format=prometheus").get_data(as_text=True)
    assert 'app_events_total{event="agent_runs"} 1' in text


def test_unexpected_error_returns_clean_500(admin, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("database exploded")
    monkeypatch.setattr(agent, "triage", boom)
    t = new_ticket(admin, "VPN", "VPN keeps disconnecting").get_json()
    res = admin.post(f"/api/tickets/{t['id']}/ai-triage")
    assert res.status_code == 500
    body = res.get_json()
    assert "database exploded" not in body["error"]       # internals are not leaked
    assert body["request_id"]
    assert observability.snapshot()["events"]["errors"] == 1


# ---------- evaluation harness ----------

def test_evaluation_harness_runs_and_reports_metrics(tmp_path, monkeypatch):
    import eval_agent
    monkeypatch.setattr(eval_agent, "EVAL_DIR", str(tmp_path))
    summary = eval_agent.evaluate(client=MockClient(), per_category=2, verbose=False)
    assert summary["cases"] == 16
    assert summary["required_tools_rate"] == 1.0
    assert summary["valid_output_rate"] == 1.0
    assert summary["category_accuracy"] >= 0.8
    assert (tmp_path / "results_mock.json").exists()
