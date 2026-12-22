"""
Smart IT Support Ticket Classifier - Flask REST API
Author: Segu Gopi Trishank

Roles: requester (own tickets only) < agent (all tickets, AI triage) < admin (everything)

Endpoints                                              Who can call it
------------------------------------------------------ ----------------------------
GET    /api/health                                     anyone
POST   /api/auth/register                              anyone (creates a requester)
POST   /api/auth/login                                 anyone, returns a JWT
GET    /api/auth/me                                    logged in
POST   /api/classify                                   logged in
POST   /api/tickets                                    logged in
GET    /api/tickets                                    logged in (requesters see only their own)
GET    /api/tickets/<id>                               logged in (requesters: own only)
GET    /api/tickets/<id>/history                       logged in (requesters: own only)
PATCH  /api/tickets/<id>                               agent, admin
DELETE /api/tickets/<id>                               admin
POST   /api/tickets/<id>/ai-triage                     agent, admin  (runs the AI agent)
GET    /api/tickets/<id>/ai-suggestions                agent, admin
POST   /api/ai-suggestions/<id>/approve                agent, admin  (human approval)
POST   /api/ai-suggestions/<id>/reject                 agent, admin
GET    /api/reports/categories                         agent, admin
GET    /api/reports/summary                            agent, admin
GET    /api/model/metrics                              logged in
POST   /api/model/retrain                              admin
GET    /api/users                                      admin
PATCH  /api/users/<id>                                 admin (change role)
GET    /api/metrics                                    admin (JSON or ?format=prometheus)
"""

import json
import os
import re
from datetime import timedelta

from flask import Flask, Response, g, jsonify, request

import agent
import db
import observability as obs
from auth import (ROLES, STAFF, authenticate, create_token, create_user, ensure_admin,
                  public_user, require_auth)
from classifier import SLA_HOURS, TEAM_ROUTING, classify, get_model, reload_model
from timeutil import db_time, to_datetime, utc_now
from train_model import METRICS_PATH, train

VALID_STATUS = ["Open", "In Progress", "Resolved", "Closed"]
VALID_PRIORITY = ["Low", "Medium", "High", "Critical"]
OPEN_STATUSES = ("Open", "In Progress")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_TEXT = 5000


# ---------------------------------------------------------------- helpers

def load_env_file(path=".env"):
    """Minimal .env loader so no extra package is needed."""
    if os.path.exists(path):
        with open(path) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, value = line.split("=", 1)
                    os.environ.setdefault(key.strip(), value.strip())


def is_overdue(ticket: dict, now) -> bool:
    return ticket["status"] in OPEN_STATUSES and to_datetime(ticket["due_at"]) < now


def serialize(row: dict) -> dict:
    """Convert DB values (Decimal, datetime, 0/1, JSON text) into JSON-friendly values."""
    out = {}
    for key, value in row.items():
        if key == "password_hash":
            continue                                    # never leaves the server
        if key in ("created_at", "due_at", "resolved_at", "changed_at", "reviewed_at"):
            value = to_datetime(value)
        if hasattr(value, "isoformat") and hasattr(value, "hour"):
            value = value.isoformat() + "Z"            # stored as UTC
        elif value.__class__.__name__ == "Decimal":
            value = float(value)
        if key == "manually_corrected":
            value = bool(value)
        if key in ("next_steps", "kb_references", "tool_trace") and isinstance(value, str):
            value = json.loads(value)
        out[key] = value
    return out


def serialize_ticket(ticket: dict, now=None) -> dict:
    out = serialize(ticket)
    out["is_overdue"] = is_overdue(ticket, now or utc_now())
    return out


def log_history(ticket_id: int, action: str, old=None, new=None):
    user = g.get("user")
    db.execute(
        """INSERT INTO ticket_history (ticket_id, action, old_value, new_value, changed_by, changed_at)
           VALUES (%s, %s, %s, %s, %s, %s)""",
        (ticket_id, action, old, new, user["email"] if user else "system", db_time(utc_now())),
    )


def history_for(ticket_id: int) -> list:
    rows = db.query_all(
        """SELECT h.id, h.action, h.old_value, h.new_value, h.changed_by, h.changed_at
           FROM ticket_history h
           JOIN tickets t ON t.id = h.ticket_id
           WHERE t.id = %s
           ORDER BY h.changed_at, h.id""",
        (ticket_id,),
    )
    return [serialize(r) for r in rows]


def error(message, status=400):
    return jsonify({"error": message}), status


def visible_ticket(ticket_id: int):
    """Fetch a ticket the current user may see. Requesters only see their own tickets;
    for anyone else's ticket they get None (reported as 404, so ticket ids can't be probed)."""
    ticket = db.query_one("SELECT * FROM tickets WHERE id = %s", (ticket_id,))
    if ticket and g.user["role"] == "requester" and ticket["requester_email"] != g.user["email"]:
        return None
    return ticket


def apply_changes(ticket: dict, data: dict):
    """Validate and apply status / priority / category changes, writing the audit trail.
    Returns an error message, or None on success. Used by PATCH and by AI approval."""
    updates, params, changes = [], [], []

    if "status" in data:
        status = data["status"]
        if status not in VALID_STATUS:
            return f"status must be one of {VALID_STATUS}"
        if status != ticket["status"]:
            updates += ["status = %s", "resolved_at = %s"]
            # Record when a ticket is resolved; clear it if the ticket is reopened
            params += [status, db_time(utc_now()) if status in ("Resolved", "Closed") else None]
            changes.append(("status_changed", ticket["status"], status))

    if "priority" in data:
        priority = data["priority"]
        if priority not in VALID_PRIORITY:
            return f"priority must be one of {VALID_PRIORITY}"
        if priority != ticket["priority"]:
            # New priority means a new SLA deadline, counted from creation time
            due = to_datetime(ticket["created_at"]) + timedelta(hours=SLA_HOURS[priority])
            updates += ["priority = %s", "due_at = %s"]
            params += [priority, db_time(due)]
            changes.append(("priority_changed", ticket["priority"], priority))

    if "category" in data:
        category = data["category"]
        if category not in TEAM_ROUTING:
            return f"category must be one of {list(TEAM_ROUTING)}"
        if category != ticket["category"]:
            # A support agent corrected the model: re-route to the right team
            updates += ["category = %s", "assigned_team = %s", "manually_corrected = %s"]
            params += [category, TEAM_ROUTING[category], 1]
            changes.append(("category_corrected", ticket["category"], category))

    if updates:
        db.execute(f"UPDATE tickets SET {', '.join(updates)} WHERE id = %s", (*params, ticket["id"]))
        for action, old, new in changes:
            log_history(ticket["id"], action, old, new)
    return None


# ---------------------------------------------------------------- app

def create_app():
    app = Flask(__name__)
    obs.init_app(app)
    ensure_admin()

    @app.after_request
    def add_headers(response):
        # Allow the React dev server (different port) to call this API
        response.headers["Access-Control-Allow-Origin"] = os.getenv("FRONTEND_ORIGIN", "*")
        response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, PATCH, DELETE, OPTIONS"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.get("/api/health")
    def health():
        return jsonify({"status": "ok"})

    # ---------- auth ----------

    @app.post("/api/auth/register")
    def register():
        data = request.get_json(silent=True) or {}
        name = (data.get("name") or "").strip()
        email = (data.get("email") or "").strip().lower()
        password = data.get("password") or ""
        if not name or len(name) > 100:
            return error("'name' is required (max 100 characters)")
        if not EMAIL_RE.match(email):
            return error("A valid 'email' is required")
        if len(password) < 8:
            return error("Password must be at least 8 characters")
        if db.query_one("SELECT id FROM users WHERE email = %s", (email,)):
            return error("An account with this email already exists", 409)
        # Self-registration always creates a requester. Only an admin can grant agent/admin.
        user_id = create_user(name, email, password, "requester")
        user = db.query_one("SELECT * FROM users WHERE id = %s", (user_id,))
        obs.record_event("users_registered")
        return jsonify({"token": create_token(user), "user": public_user(user)}), 201

    @app.post("/api/auth/login")
    def login():
        data = request.get_json(silent=True) or {}
        user = authenticate(data.get("email") or "", data.get("password") or "")
        if not user:
            obs.record_event("login_failures")
            return error("Incorrect email or password", 401)
        obs.record_event("logins")
        return jsonify({"token": create_token(user), "user": public_user(user)})

    @app.get("/api/auth/me")
    @require_auth()
    def me():
        return jsonify(public_user(g.user))

    # ---------- classification ----------

    @app.post("/api/classify")
    @require_auth()
    def classify_text():
        data = request.get_json(silent=True) or {}
        text = (data.get("text") or "").strip()
        if not text:
            return error("'text' is required")
        return jsonify(classify(text[:MAX_TEXT]))

    # ---------- tickets ----------

    @app.post("/api/tickets")
    @require_auth()
    def create_ticket():
        data = request.get_json(silent=True) or {}
        title = (data.get("title") or "").strip()
        description = (data.get("description") or "").strip()
        if not title or not description:
            return error("'title' and 'description' are required")
        if len(title) > 200:
            return error("'title' must be 200 characters or fewer")
        if len(description) > MAX_TEXT:
            return error(f"'description' must be {MAX_TEXT} characters or fewer")

        # Requesters always raise tickets as themselves; staff may log one for someone else
        email = g.user["email"]
        if g.user["role"] in STAFF and data.get("requester_email"):
            email = data["requester_email"].strip().lower()
            if not EMAIL_RE.match(email):
                return error("'requester_email' is not a valid email")

        result = classify(f"{title}. {description}")
        created = utc_now()
        due = created + timedelta(hours=SLA_HOURS[result["priority"]])
        ticket_id = db.execute(
            """INSERT INTO tickets
               (title, description, requester_email, category, confidence, priority,
                assigned_team, created_at, due_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (title, description, email, result["category"], result["confidence"],
             result["priority"], result["assigned_team"], db_time(created), db_time(due)),
        )
        log_history(ticket_id, "created", None, f"{result['category']} / {result['priority']}")
        obs.record_event("tickets_created")
        ticket = db.query_one("SELECT * FROM tickets WHERE id = %s", (ticket_id,))
        out = serialize_ticket(ticket)
        out["alternatives"] = result["alternatives"]
        return jsonify(out), 201

    @app.get("/api/tickets")
    @require_auth()
    def list_tickets():
        query = "SELECT * FROM tickets WHERE 1=1"
        params = []
        if g.user["role"] == "requester":
            query += " AND requester_email = %s"
            params.append(g.user["email"])
        for field in ("category", "status", "priority"):
            value = request.args.get(field)
            if value:
                query += f" AND {field} = %s"   # field name comes from our fixed list, not the user
                params.append(value)
        search = (request.args.get("search") or "").strip()[:100]
        if search:
            query += " AND (title LIKE %s OR description LIKE %s OR requester_email LIKE %s)"
            params += [f"%{search}%"] * 3
        if request.args.get("overdue") == "true":
            query += " AND status IN ('Open', 'In Progress') AND due_at < %s"
            params.append(db_time(utc_now()))
        # Open work first, then most urgent priority, then nearest SLA deadline
        query += """ ORDER BY CASE WHEN status IN ('Open', 'In Progress') THEN 0 ELSE 1 END,
                        CASE priority
                        WHEN 'Critical' THEN 1 WHEN 'High' THEN 2
                        WHEN 'Medium' THEN 3 ELSE 4 END, due_at, id DESC"""
        now = utc_now()
        return jsonify([serialize_ticket(t, now) for t in db.query_all(query, tuple(params))])

    @app.get("/api/tickets/<int:ticket_id>")
    @require_auth()
    def get_ticket(ticket_id):
        ticket = visible_ticket(ticket_id)
        if not ticket:
            return error("Ticket not found", 404)
        return jsonify(serialize_ticket(ticket))

    @app.get("/api/tickets/<int:ticket_id>/history")
    @require_auth()
    def ticket_history(ticket_id):
        if not visible_ticket(ticket_id):
            return error("Ticket not found", 404)
        return jsonify(history_for(ticket_id))

    @app.patch("/api/tickets/<int:ticket_id>")
    @require_auth(*STAFF)
    def update_ticket(ticket_id):
        ticket = db.query_one("SELECT * FROM tickets WHERE id = %s", (ticket_id,))
        if not ticket:
            return error("Ticket not found", 404)
        data = request.get_json(silent=True) or {}
        if not any(k in data for k in ("status", "priority", "category")):
            return error("Nothing to update. Send status, priority or category.")
        problem = apply_changes(ticket, data)
        if problem:
            return error(problem)
        return jsonify(serialize_ticket(db.query_one("SELECT * FROM tickets WHERE id = %s", (ticket_id,))))

    @app.delete("/api/tickets/<int:ticket_id>")
    @require_auth("admin")
    def delete_ticket(ticket_id):
        if not db.query_one("SELECT id FROM tickets WHERE id = %s", (ticket_id,)):
            return error("Ticket not found", 404)
        db.execute("DELETE FROM tickets WHERE id = %s", (ticket_id,))
        return "", 204

    # ---------- AI triage agent (human-in-the-loop) ----------

    @app.post("/api/tickets/<int:ticket_id>/ai-triage")
    @require_auth(*STAFF)
    def run_ai_triage(ticket_id):
        ticket = db.query_one("SELECT * FROM tickets WHERE id = %s", (ticket_id,))
        if not ticket:
            return error("Ticket not found", 404)
        result = agent.triage(ticket, history_lookup=history_for)
        obs.record_event("agent_runs")
        if result["source"] == "fallback":
            obs.record_event("agent_fallbacks")
        obs.log("agent_run", request_id=g.get("request_id"), ticket_id=ticket_id, source=result["source"],
                model=result["model"], tools=[t["tool"] for t in result["tool_trace"]],
                latency_ms=result["latency_ms"], fallback_reason=result["fallback_reason"])
        suggestion_id = db.execute(
            """INSERT INTO ai_suggestions
               (ticket_id, status, summary, category, priority, suggested_reply, next_steps,
                kb_references, tool_trace, source, model, requested_by, created_at)
               VALUES (%s, 'pending', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (ticket_id, result["summary"][:500], result["category"], result["priority"],
             result["suggested_reply"][:MAX_TEXT], json.dumps(result["next_steps"]),
             json.dumps(result["kb_references"]), json.dumps(result["tool_trace"]),
             result["source"], result["model"], g.user["email"], db_time(utc_now())),
        )
        log_history(ticket_id, "ai_triage_requested", None, f"suggestion #{suggestion_id} ({result['source']})")
        suggestion = serialize(db.query_one("SELECT * FROM ai_suggestions WHERE id = %s", (suggestion_id,)))
        suggestion["fallback_reason"] = result["fallback_reason"]
        suggestion["latency_ms"] = result["latency_ms"]
        return jsonify(suggestion), 201

    @app.get("/api/tickets/<int:ticket_id>/ai-suggestions")
    @require_auth(*STAFF)
    def list_ai_suggestions(ticket_id):
        rows = db.query_all("SELECT * FROM ai_suggestions WHERE ticket_id = %s ORDER BY id DESC", (ticket_id,))
        return jsonify([serialize(r) for r in rows])

    def _pending_suggestion(suggestion_id):
        suggestion = db.query_one("SELECT * FROM ai_suggestions WHERE id = %s", (suggestion_id,))
        if not suggestion:
            return None, error("Suggestion not found", 404)
        if suggestion["status"] != "pending":
            return None, error(f"Suggestion was already {suggestion['status']}", 409)
        return suggestion, None

    @app.post("/api/ai-suggestions/<int:suggestion_id>/approve")
    @require_auth(*STAFF)
    def approve_suggestion(suggestion_id):
        suggestion, problem = _pending_suggestion(suggestion_id)
        if problem:
            return problem
        data = request.get_json(silent=True) or {}
        final_reply = (data.get("final_reply") or suggestion["suggested_reply"]).strip()[:MAX_TEXT]
        changes = {}
        if data.get("apply_category", True):
            changes["category"] = suggestion["category"]
        if data.get("apply_priority", True):
            changes["priority"] = suggestion["priority"]
        ticket = db.query_one("SELECT * FROM tickets WHERE id = %s", (suggestion["ticket_id"],))
        problem = apply_changes(ticket, changes)
        if problem:
            return error(problem)
        db.execute(
            """UPDATE ai_suggestions SET status = 'approved', reviewed_by = %s, reviewed_at = %s,
               final_reply = %s, review_note = %s WHERE id = %s""",
            (g.user["email"], db_time(utc_now()), final_reply, (data.get("note") or "")[:500], suggestion_id),
        )
        log_history(ticket["id"], "ai_suggestion_approved", None, f"suggestion #{suggestion_id}")
        obs.record_event("suggestions_approved")
        return jsonify({
            "suggestion": serialize(db.query_one("SELECT * FROM ai_suggestions WHERE id = %s", (suggestion_id,))),
            "ticket": serialize_ticket(db.query_one("SELECT * FROM tickets WHERE id = %s", (ticket["id"],))),
        })

    @app.post("/api/ai-suggestions/<int:suggestion_id>/reject")
    @require_auth(*STAFF)
    def reject_suggestion(suggestion_id):
        suggestion, problem = _pending_suggestion(suggestion_id)
        if problem:
            return problem
        note = ((request.get_json(silent=True) or {}).get("note") or "").strip()[:500]
        db.execute(
            """UPDATE ai_suggestions SET status = 'rejected', reviewed_by = %s, reviewed_at = %s,
               review_note = %s WHERE id = %s""",
            (g.user["email"], db_time(utc_now()), note, suggestion_id),
        )
        log_history(suggestion["ticket_id"], "ai_suggestion_rejected", None, f"suggestion #{suggestion_id}")
        obs.record_event("suggestions_rejected")
        return jsonify(serialize(db.query_one("SELECT * FROM ai_suggestions WHERE id = %s", (suggestion_id,))))

    # ---------- reports ----------

    @app.get("/api/reports/categories")
    @require_auth(*STAFF)
    def category_report():
        rows = db.query_all(
            """SELECT category,
                      COUNT(*) AS total_tickets,
                      SUM(CASE WHEN status IN ('Open', 'In Progress') THEN 1 ELSE 0 END) AS open_tickets,
                      SUM(CASE WHEN priority IN ('High', 'Critical') THEN 1 ELSE 0 END) AS urgent_tickets,
                      SUM(CASE WHEN status IN ('Open', 'In Progress') AND due_at < %s
                               THEN 1 ELSE 0 END) AS overdue_tickets,
                      ROUND(AVG(confidence) * 100, 1) AS avg_confidence_pct
               FROM tickets
               GROUP BY category
               ORDER BY total_tickets DESC""",
            (db_time(utc_now()),),
        )
        return jsonify([{k: (int(v) if k.endswith("_tickets") else v)
                         for k, v in serialize(r).items()} for r in rows])

    @app.get("/api/reports/summary")
    @require_auth(*STAFF)
    def summary_report():
        now = utc_now()
        by_status = db.query_all("SELECT status, COUNT(*) AS count FROM tickets GROUP BY status")
        by_priority = db.query_all("SELECT priority, COUNT(*) AS count FROM tickets GROUP BY priority")
        total = db.query_one("SELECT COUNT(*) AS total FROM tickets")["total"]
        corrected = db.query_one("SELECT COUNT(*) AS n FROM tickets WHERE manually_corrected = 1")["n"]
        overdue = db.query_one(
            "SELECT COUNT(*) AS n FROM tickets WHERE status IN ('Open', 'In Progress') AND due_at < %s",
            (db_time(now),))["n"]
        resolved = db.query_all("SELECT due_at, resolved_at FROM tickets WHERE resolved_at IS NOT NULL")
        met = sum(1 for r in resolved if to_datetime(r["resolved_at"]) <= to_datetime(r["due_at"]))
        ai = {r["status"]: int(r["n"]) for r in
              db.query_all("SELECT status, COUNT(*) AS n FROM ai_suggestions GROUP BY status")}
        reviewed = ai.get("approved", 0) + ai.get("rejected", 0)
        return jsonify({
            "total_tickets": int(total),
            "by_status": {r["status"]: int(r["count"]) for r in by_status},
            "by_priority": {r["priority"]: int(r["count"]) for r in by_priority},
            "overdue": int(overdue),
            "manually_corrected": int(corrected),
            "sla_compliance_pct": round(100 * met / len(resolved), 1) if resolved else None,
            "ai_suggestions": ai,
            # How often humans accept the agent's suggestion: a live measure of agent reliability
            "ai_approval_rate_pct": round(100 * ai.get("approved", 0) / reviewed, 1) if reviewed else None,
        })

    # ---------- model ----------

    @app.get("/api/model/metrics")
    @require_auth()
    def model_metrics():
        get_model()  # makes sure the model (and its metrics file) exists
        with open(METRICS_PATH) as f:
            metrics = json.load(f)
        keys = ("accuracy", "train_size", "test_size", "labels", "corrections_used")
        return jsonify({k: metrics.get(k, 0) for k in keys})

    @app.post("/api/model/retrain")
    @require_auth("admin")
    def retrain_model():
        """Human-in-the-loop learning: tickets that agents corrected become extra
        training examples, so the model learns from its mistakes."""
        corrected = db.query_all(
            "SELECT title, description, category FROM tickets WHERE manually_corrected = 1")
        extra = [{"text": f"{r['title']}. {r['description']}", "category": r["category"]}
                 for r in corrected]
        metrics = train(verbose=False, extra_rows=extra)
        reload_model()
        obs.record_event("model_retrains")
        return jsonify({
            "message": f"Model retrained with {len(extra)} agent correction(s)",
            "accuracy": metrics["accuracy"],
            "train_size": metrics["train_size"],
            "corrections_used": metrics["corrections_used"],
        })

    # ---------- users (admin) ----------

    @app.get("/api/users")
    @require_auth("admin")
    def list_users():
        rows = db.query_all("SELECT id, name, email, role, created_at FROM users ORDER BY id")
        return jsonify([serialize(r) for r in rows])

    @app.patch("/api/users/<int:user_id>")
    @require_auth("admin")
    def change_role(user_id):
        role = (request.get_json(silent=True) or {}).get("role")
        if role not in ROLES:
            return error(f"role must be one of {list(ROLES)}")
        user = db.query_one("SELECT * FROM users WHERE id = %s", (user_id,))
        if not user:
            return error("User not found", 404)
        if user["id"] == g.user["id"] and role != "admin":
            return error("You can't remove your own admin role")
        db.execute("UPDATE users SET role = %s WHERE id = %s", (role, user_id))
        obs.log("role_changed", by=g.user["email"], user=user["email"], old=user["role"], new=role)
        return jsonify(public_user(db.query_one("SELECT * FROM users WHERE id = %s", (user_id,))))

    # ---------- observability ----------

    @app.get("/api/metrics")
    @require_auth("admin")
    def metrics():
        if request.args.get("format") == "prometheus":
            return Response(obs.prometheus_text(), mimetype="text/plain")
        return jsonify(obs.snapshot())

    return app


if __name__ == "__main__":
    load_env_file()
    db.DB_ENGINE = os.getenv("DB_ENGINE", "mysql")
    create_app().run(host="0.0.0.0", port=int(os.getenv("PORT", "5000")),
                     debug=os.getenv("FLASK_DEBUG", "0") == "1")
