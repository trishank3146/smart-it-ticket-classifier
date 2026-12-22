"""
Creates demo users (one per role) and sample tickets, for trying the app locally.

Usage:  python seed_demo.py
Demo logins (local use only, all with password Demo@12345):
    admin@demo.local    agent@demo.local    asha@demo.local (requester)
"""

import os

import db
from app import create_app, load_env_file

DEMO_PASSWORD = "Demo@12345"
USERS = [("Demo Admin", "admin@demo.local", "admin"),
         ("Kiran (Support Agent)", "agent@demo.local", "agent"),
         ("Asha (Employee)", "asha@demo.local", "requester")]
TICKETS = [
    ("VPN keeps disconnecting", "VPN drops every few minutes when working from home"),
    ("Phishing email received", "I clicked a suspicious link in a phishing email by mistake"),
    ("Printer jammed", "The printer on floor two is jammed and shows a paper feed error"),
    ("Locked out of SAP", "My account is locked out of SAP, I cannot log in"),
    ("Production DB timeout", "SQL Server timeout in production, orders are failing"),
    ("Excel crashes", "MS Excel crashes every time I open it after the update"),
]


def main():
    load_env_file()
    db.DB_ENGINE = os.getenv("DB_ENGINE", "mysql")
    app = create_app()
    client = app.test_client()
    for name, email, role in USERS:
        if not db.query_one("SELECT id FROM users WHERE email = %s", (email,)):
            from auth import create_user
            create_user(name, email, DEMO_PASSWORD, role)
    token = client.post("/api/auth/login", json={"email": "asha@demo.local",
                                                 "password": DEMO_PASSWORD}).get_json()["token"]
    for title, description in TICKETS:
        client.post("/api/tickets", json={"title": title, "description": description},
                    headers={"Authorization": f"Bearer {token}"})
    print(f"Created demo users ({', '.join(u[1] for u in USERS)}) with password {DEMO_PASSWORD}")
    print(f"Created {len(TICKETS)} sample tickets")


if __name__ == "__main__":
    main()
