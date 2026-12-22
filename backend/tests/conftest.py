"""Shared test setup: in-memory SQLite, temporary model folder, mock LLM, and one
logged-in user per role."""

import os
import sys
import tempfile

os.environ["DB_ENGINE"] = "sqlite"
os.environ["MODEL_DIR"] = tempfile.mkdtemp()   # never overwrite the real model files
os.environ["LLM_PROVIDER"] = "mock"            # tests never call a real LLM API
os.environ["JWT_SECRET"] = "test-secret-for-automated-tests-only-0123456789"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

import db  # noqa: E402
import observability  # noqa: E402
from app import create_app  # noqa: E402
from auth import create_user  # noqa: E402

PASSWORD = "Str0ngPass!"


class Client:
    """Test client that sends a user's JWT with every request."""

    def __init__(self, flask_client, token=None):
        self.c, self.token = flask_client, token

    def _headers(self):
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    def get(self, url):
        return self.c.get(url, headers=self._headers())

    def post(self, url, json=None):
        return self.c.post(url, json=json, headers=self._headers())

    def patch(self, url, json=None):
        return self.c.patch(url, json=json, headers=self._headers())

    def delete(self, url):
        return self.c.delete(url, headers=self._headers())


def login(flask_client, email, password=PASSWORD):
    res = flask_client.post("/api/auth/login", json={"email": email, "password": password})
    return res.get_json()["token"]


@pytest.fixture
def app_client():
    db.DB_ENGINE = "sqlite"
    db.reset_sqlite()
    observability.reset()
    app = create_app()
    app.config["TESTING"] = True
    flask_client = app.test_client()
    create_user("Admin", "admin@test.com", PASSWORD, "admin")
    create_user("Agent", "agent@test.com", PASSWORD, "agent")
    create_user("Asha", "asha@test.com", PASSWORD, "requester")
    create_user("Ravi", "ravi@test.com", PASSWORD, "requester")
    return flask_client


@pytest.fixture
def anon(app_client):
    return Client(app_client)


@pytest.fixture
def admin(app_client):
    return Client(app_client, login(app_client, "admin@test.com"))


@pytest.fixture
def staff(app_client):
    """A support agent."""
    return Client(app_client, login(app_client, "agent@test.com"))


@pytest.fixture
def asha(app_client):
    return Client(app_client, login(app_client, "asha@test.com"))


@pytest.fixture
def ravi(app_client):
    return Client(app_client, login(app_client, "ravi@test.com"))


def new_ticket(client, title, description):
    return client.post("/api/tickets", json={"title": title, "description": description})
