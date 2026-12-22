"""
Authentication and role-based authorization.

- Passwords are stored only as salted hashes (werkzeug / PBKDF2), never in plain text.
- Login returns a signed JWT (HS256) that expires after JWT_EXPIRY_HOURS.
- Every protected endpoint uses @require_auth(...) with the roles allowed to call it.

Roles (least privilege: each role only gets what it needs)
-----------------------------------------------------------
requester  raise tickets, see and track only their own tickets
agent      everything a requester can do, for all tickets, plus update tickets,
           run the AI triage agent and approve/reject its suggestions, see reports
admin      everything an agent can do, plus delete tickets, retrain the model,
           manage user roles and read service metrics
"""

import os
from datetime import datetime, timedelta, timezone
from functools import wraps

import jwt
from flask import g, jsonify, request
from werkzeug.security import check_password_hash, generate_password_hash

import db
from timeutil import db_time, utc_now

ROLES = ("requester", "agent", "admin")
STAFF = ("agent", "admin")
JWT_ALGORITHM = "HS256"


def _secret() -> str:
    secret = os.getenv("JWT_SECRET")
    if not secret:
        # Fine for local development only; production must set JWT_SECRET
        secret = "dev-only-secret-change-me-in-production"
    return secret


def hash_password(password: str) -> str:
    return generate_password_hash(password)


def create_token(user: dict) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user["id"]),
        "email": user["email"],
        "role": user["role"],
        "iat": now,
        "exp": now + timedelta(hours=float(os.getenv("JWT_EXPIRY_HOURS", "8"))),
    }
    return jwt.encode(payload, _secret(), algorithm=JWT_ALGORITHM)


def decode_token(token: str) -> dict:
    return jwt.decode(token, _secret(), algorithms=[JWT_ALGORITHM])


def authenticate(email: str, password: str):
    """Return the user if the email/password are correct, else None."""
    user = db.query_one("SELECT * FROM users WHERE email = %s", (email.strip().lower(),))
    if user and check_password_hash(user["password_hash"], password):
        return user
    # Same response for "no such user" and "wrong password" so attackers can't find valid emails
    return None


def create_user(name: str, email: str, password: str, role: str = "requester") -> int:
    return db.execute(
        "INSERT INTO users (name, email, password_hash, role, created_at) VALUES (%s, %s, %s, %s, %s)",
        (name.strip(), email.strip().lower(), hash_password(password), role, db_time(utc_now())),
    )


def public_user(user: dict) -> dict:
    """User fields that are safe to return to the browser (no password hash)."""
    return {"id": user["id"], "name": user["name"], "email": user["email"], "role": user["role"]}


def ensure_admin():
    """Create the first admin account from environment variables if none exists."""
    email = os.getenv("ADMIN_EMAIL")
    password = os.getenv("ADMIN_PASSWORD")
    if email and password and not db.query_one("SELECT id FROM users WHERE role = 'admin'"):
        create_user("Administrator", email, password, "admin")


def require_auth(*roles):
    """Decorator: the request must carry a valid token, and the user must have one of `roles`
    (any logged-in user if no roles are given)."""
    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            header = request.headers.get("Authorization", "")
            if not header.startswith("Bearer "):
                return jsonify({"error": "Login required"}), 401
            try:
                claims = decode_token(header[len("Bearer "):])
            except jwt.ExpiredSignatureError:
                return jsonify({"error": "Session expired, please log in again"}), 401
            except jwt.InvalidTokenError:
                return jsonify({"error": "Invalid token"}), 401

            # Re-read the user so a changed role or deleted account takes effect immediately
            user = db.query_one("SELECT * FROM users WHERE id = %s", (int(claims["sub"]),))
            if not user:
                return jsonify({"error": "Account no longer exists"}), 401
            if roles and user["role"] not in roles:
                return jsonify({"error": "You don't have permission to do this"}), 403
            g.user = user
            return view(*args, **kwargs)
        return wrapper
    return decorator
