"""
Ticket API tests: classifier, tickets, SLA, history, reports, retraining.
Run:  python -m pytest -v
"""

from datetime import datetime

import pytest

import db
from classifier import classify, detect_priority
from conftest import new_ticket


# ---------- classifier ----------

@pytest.mark.parametrize("text,expected", [
    ("I forgot my password and my account is locked out of SAP", "Access"),
    ("The printer on floor two is jammed and shows paper feed error", "Printer"),
    ("VPN keeps disconnecting every few minutes", "Network"),
    ("I clicked a suspicious link in a phishing email", "Security"),
    ("MySQL database query returns a deadlock error", "Database"),
    ("My laptop battery does not charge and the laptop overheats", "Hardware"),
    ("Not receiving any emails in my Outlook mailbox", "Email"),
    ("MS Excel crashes every time I open it after the update", "Software"),
])
def test_classifier_predicts_expected_category(text, expected):
    assert classify(text)["category"] == expected


def test_priority_rules():
    assert detect_priority("The VPN is down for the whole team", "Network") == "Critical"
    assert detect_priority("Unable to open Excel", "Software") == "High"
    assert detect_priority("Please install Zoom when possible", "Software") == "Low"
    assert detect_priority("Monitor brightness looks odd", "Hardware") == "Medium"
    assert detect_priority("Saw an odd attachment", "Security") == "High"   # Security never below High


def test_classify_empty_text_raises():
    with pytest.raises(ValueError):
        classify("   ")


# ---------- basic API ----------

def test_health_is_public(anon):
    assert anon.get("/api/health").get_json() == {"status": "ok"}


def test_classify_endpoint(asha):
    body = asha.post("/api/classify", json={"text": "WiFi keeps disconnecting"}).get_json()
    assert body["category"] == "Network"
    assert body["assigned_team"] == "Network Operations"
    assert 0 < body["confidence"] <= 1
    assert len(body["alternatives"]) == 3


def test_create_and_get_ticket(asha):
    res = new_ticket(asha, "Account locked", "My account is locked out of Jira, cannot log in")
    assert res.status_code == 201
    ticket = res.get_json()
    assert ticket["category"] == "Access"
    assert ticket["priority"] == "High"
    assert ticket["status"] == "Open"
    assert ticket["requester_email"] == "asha@test.com"     # always the logged-in user
    assert ticket["assigned_team"] == "Identity & Access Management"
    assert asha.get(f"/api/tickets/{ticket['id']}").get_json()["title"] == "Account locked"


def test_create_ticket_validation(asha):
    assert new_ticket(asha, "", "desc").status_code == 400
    assert new_ticket(asha, "x" * 201, "desc").status_code == 400
    assert new_ticket(asha, "Title", "x" * 5001).status_code == 400


def test_staff_can_log_ticket_for_someone_else(staff):
    res = staff.post("/api/tickets", json={"title": "Printer", "description": "Printer jammed",
                                           "requester_email": "ravi@test.com"})
    assert res.get_json()["requester_email"] == "ravi@test.com"
    bad = staff.post("/api/tickets", json={"title": "Printer", "description": "Printer jammed",
                                           "requester_email": "not-an-email"})
    assert bad.status_code == 400


def test_list_filter_and_search(staff):
    new_ticket(staff, "Printer jam", "The printer on floor 2 is jammed")
    new_ticket(staff, "VPN issue", "Cannot connect to the VPN from home")
    new_ticket(staff, "Phishing", "I received a phishing email, please investigate")
    assert len(staff.get("/api/tickets").get_json()) == 3
    printers = staff.get("/api/tickets?category=Printer").get_json()
    assert len(printers) == 1 and printers[0]["title"] == "Printer jam"
    assert len(staff.get("/api/tickets?search=VPN").get_json()) == 1


def test_update_ticket_and_manual_correction(staff):
    ticket = new_ticket(staff, "Slow PC", "My desktop PC is very slow").get_json()
    assert staff.patch(f"/api/tickets/{ticket['id']}", json={"status": "In Progress"}).get_json()["status"] \
        == "In Progress"
    updated = staff.patch(f"/api/tickets/{ticket['id']}", json={"category": "Software"}).get_json()
    assert updated["category"] == "Software"
    assert updated["assigned_team"] == "Application Support"
    assert updated["manually_corrected"] is True
    assert staff.patch(f"/api/tickets/{ticket['id']}", json={"status": "Done"}).status_code == 400
    assert staff.patch(f"/api/tickets/{ticket['id']}", json={"colour": "red"}).status_code == 400
    assert staff.patch("/api/tickets/999", json={"status": "Closed"}).status_code == 404


def test_admin_can_delete_and_history_cascades(admin):
    t = new_ticket(admin, "Laptop", "Laptop overheating").get_json()
    admin.patch(f"/api/tickets/{t['id']}", json={"status": "Closed"})
    assert admin.delete(f"/api/tickets/{t['id']}").status_code == 204
    assert admin.get(f"/api/tickets/{t['id']}").status_code == 404
    assert db.query_all("SELECT * FROM ticket_history WHERE ticket_id = %s", (t["id"],)) == []


# ---------- SLA and overdue ----------

def _parse(iso):
    return datetime.fromisoformat(iso.rstrip("Z"))


def test_sla_due_time_matches_priority(asha):
    t = new_ticket(asha, "WiFi down", "WiFi is down for the whole team").get_json()
    assert t["priority"] == "Critical"
    assert (_parse(t["due_at"]) - _parse(t["created_at"])).total_seconds() == 4 * 3600
    assert t["is_overdue"] is False


def test_priority_change_moves_sla_deadline(staff):
    t = new_ticket(staff, "Monitor", "Monitor brightness looks odd").get_json()
    updated = staff.patch(f"/api/tickets/{t['id']}", json={"priority": "Low"}).get_json()
    assert (_parse(updated["due_at"]) - _parse(updated["created_at"])).total_seconds() == 72 * 3600


def test_overdue_tickets(staff):
    t = new_ticket(staff, "Printer jam", "The printer is jammed").get_json()
    new_ticket(staff, "Toner", "Need toner for the printer")
    db.execute("UPDATE tickets SET due_at = %s WHERE id = %s", ("2020-01-01 00:00:00", t["id"]))
    overdue = staff.get("/api/tickets?overdue=true").get_json()
    assert [x["id"] for x in overdue] == [t["id"]] and overdue[0]["is_overdue"] is True
    assert staff.get("/api/reports/summary").get_json()["overdue"] == 1
    staff.patch(f"/api/tickets/{t['id']}", json={"status": "Resolved"})
    assert staff.get("/api/tickets?overdue=true").get_json() == []


def test_sla_compliance(staff):
    a = new_ticket(staff, "Excel", "MS Excel crashes on start").get_json()
    b = new_ticket(staff, "VPN", "Cannot connect to the VPN").get_json()
    db.execute("UPDATE tickets SET due_at = %s WHERE id = %s", ("2020-01-01 00:00:00", b["id"]))
    staff.patch(f"/api/tickets/{a['id']}", json={"status": "Resolved"})
    staff.patch(f"/api/tickets/{b['id']}", json={"status": "Resolved"})
    assert staff.get("/api/reports/summary").get_json()["sla_compliance_pct"] == 50.0


def test_resolved_at_set_and_cleared(staff):
    t = new_ticket(staff, "Mouse", "Mouse not detected").get_json()
    assert staff.patch(f"/api/tickets/{t['id']}", json={"status": "Resolved"}).get_json()["resolved_at"]
    assert staff.patch(f"/api/tickets/{t['id']}", json={"status": "Open"}).get_json()["resolved_at"] is None


# ---------- audit trail ----------

def test_history_records_who_changed_what(staff, asha):
    t = new_ticket(asha, "Slow PC", "My desktop PC is very slow").get_json()
    staff.patch(f"/api/tickets/{t['id']}", json={"status": "In Progress"})
    staff.patch(f"/api/tickets/{t['id']}", json={"category": "Software"})
    staff.patch(f"/api/tickets/{t['id']}", json={"status": "In Progress"})   # no change, not logged
    history = asha.get(f"/api/tickets/{t['id']}/history").get_json()
    assert [h["action"] for h in history] == ["created", "status_changed", "category_corrected"]
    assert history[0]["changed_by"] == "asha@test.com"
    assert history[1]["changed_by"] == "agent@test.com"
    assert history[1]["old_value"] == "Open" and history[1]["new_value"] == "In Progress"


# ---------- reports and model ----------

def test_category_report(staff):
    new_ticket(staff, "Printer jam", "The printer is jammed")
    new_ticket(staff, "Printer offline", "Network printer shows offline")
    new_ticket(staff, "Locked", "Account locked out of SAP")
    rows = staff.get("/api/reports/categories").get_json()
    assert next(r for r in rows if r["category"] == "Printer")["total_tickets"] == 2


def test_model_metrics(asha):
    body = asha.get("/api/model/metrics").get_json()
    assert body["accuracy"] > 0.85 and len(body["labels"]) == 8


def test_admin_retrain_uses_agent_corrections(admin, staff):
    t = new_ticket(staff, "Badge reader", "Office door badge reader not opening the door").get_json()
    staff.patch(f"/api/tickets/{t['id']}", json={"category": "Hardware"})
    body = admin.post("/api/model/retrain").get_json()
    assert body["corrections_used"] == 1 and body["accuracy"] > 0.85
    assert admin.get("/api/model/metrics").get_json()["corrections_used"] == 1
