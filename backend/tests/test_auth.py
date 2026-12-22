"""Authentication (JWT, password hashing) and role-based authorization tests."""

from datetime import datetime, timedelta, timezone

import jwt
import pytest

import db
from conftest import PASSWORD, Client, new_ticket


def test_register_creates_requester_and_hashes_password(anon):
    res = anon.post("/api/auth/register", json={"name": "Neha", "email": "Neha@Test.com",
                                                "password": "longpassword"})
    assert res.status_code == 201
    body = res.get_json()
    assert body["user"]["role"] == "requester"           # self-registration can't pick a role
    assert body["user"]["email"] == "neha@test.com"      # emails are normalised
    assert "password_hash" not in body["user"]
    stored = db.query_one("SELECT password_hash FROM users WHERE email = %s", ("neha@test.com",))
    assert stored["password_hash"] != "longpassword"     # never stored in plain text


@pytest.mark.parametrize("payload,status", [
    ({"name": "X", "email": "bad-email", "password": "longpassword"}, 400),
    ({"name": "X", "email": "x@test.com", "password": "short"}, 400),
    ({"name": "", "email": "x@test.com", "password": "longpassword"}, 400),
    ({"name": "X", "email": "asha@test.com", "password": "longpassword"}, 409),   # duplicate
])
def test_register_validation(anon, payload, status):
    assert anon.post("/api/auth/register", json=payload).status_code == status


def test_register_ignores_role_field(anon):
    body = anon.post("/api/auth/register", json={"name": "Eve", "email": "eve@test.com",
                                                 "password": "longpassword", "role": "admin"}).get_json()
    assert body["user"]["role"] == "requester"


def test_login(anon):
    ok = anon.post("/api/auth/login", json={"email": "asha@test.com", "password": PASSWORD})
    assert ok.status_code == 200 and ok.get_json()["token"]
    wrong = anon.post("/api/auth/login", json={"email": "asha@test.com", "password": "wrong-password"})
    unknown = anon.post("/api/auth/login", json={"email": "nobody@test.com", "password": PASSWORD})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.get_json() == unknown.get_json()        # same message: emails can't be probed


def test_me(asha):
    assert asha.get("/api/auth/me").get_json()["email"] == "asha@test.com"


def test_requests_without_valid_token_are_rejected(app_client):
    assert Client(app_client).get("/api/tickets").status_code == 401
    assert Client(app_client, "not-a-real-token").get("/api/tickets").status_code == 401
    forged = jwt.encode({"sub": "1", "role": "admin", "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
                        "attacker-secret-that-is-long-enough-to-be-valid", algorithm="HS256")
    assert Client(app_client, forged).get("/api/tickets").status_code == 401


def test_expired_token_is_rejected(app_client):
    expired = jwt.encode({"sub": "1", "exp": datetime.now(timezone.utc) - timedelta(minutes=1)},
                         "test-secret-for-automated-tests-only-0123456789", algorithm="HS256")
    res = Client(app_client, expired).get("/api/tickets")
    assert res.status_code == 401 and "expired" in res.get_json()["error"].lower()


def test_requester_only_sees_own_tickets(asha, ravi, staff):
    mine = new_ticket(asha, "VPN", "VPN keeps disconnecting").get_json()
    new_ticket(ravi, "Printer", "Printer jammed")
    assert [t["id"] for t in asha.get("/api/tickets").get_json()] == [mine["id"]]
    assert len(staff.get("/api/tickets").get_json()) == 2
    # Someone else's ticket looks like it doesn't exist (404, not 403)
    assert ravi.get(f"/api/tickets/{mine['id']}").status_code == 404
    assert ravi.get(f"/api/tickets/{mine['id']}/history").status_code == 404


@pytest.mark.parametrize("method,url", [
    ("patch", "/api/tickets/1"),
    ("delete", "/api/tickets/1"),
    ("post", "/api/tickets/1/ai-triage"),
    ("get", "/api/reports/summary"),
    ("get", "/api/reports/categories"),
    ("post", "/api/model/retrain"),
    ("get", "/api/users"),
    ("get", "/api/metrics"),
])
def test_requester_is_forbidden_from_staff_actions(asha, method, url):
    new_ticket(asha, "VPN", "VPN keeps disconnecting")
    res = getattr(asha, method)(url) if method in ("get", "delete") else getattr(asha, method)(url, json={})
    assert res.status_code == 403


@pytest.mark.parametrize("method,url", [
    ("delete", "/api/tickets/1"),
    ("post", "/api/model/retrain"),
    ("get", "/api/users"),
    ("get", "/api/metrics"),
])
def test_agent_is_forbidden_from_admin_actions(staff, method, url):
    new_ticket(staff, "VPN", "VPN keeps disconnecting")
    res = getattr(staff, method)(url) if method in ("get", "delete") else getattr(staff, method)(url, json={})
    assert res.status_code == 403


def test_admin_manages_roles(admin, app_client):
    users = admin.get("/api/users").get_json()
    assert all("password_hash" not in u for u in users)
    ravi = next(u for u in users if u["email"] == "ravi@test.com")
    assert admin.patch(f"/api/users/{ravi['id']}", json={"role": "agent"}).get_json()["role"] == "agent"
    assert admin.patch(f"/api/users/{ravi['id']}", json={"role": "superuser"}).status_code == 400
    me = next(u for u in users if u["email"] == "admin@test.com")
    assert admin.patch(f"/api/users/{me['id']}", json={"role": "requester"}).status_code == 400


def test_role_change_takes_effect_immediately(admin, ravi):
    assert ravi.get("/api/reports/summary").status_code == 403
    ravi_id = next(u for u in admin.get("/api/users").get_json() if u["email"] == "ravi@test.com")["id"]
    admin.patch(f"/api/users/{ravi_id}", json={"role": "agent"})
    assert ravi.get("/api/reports/summary").status_code == 200      # same token, new role
