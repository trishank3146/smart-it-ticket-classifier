"""Production entry point (used by gunicorn in Docker):  gunicorn wsgi:app"""

import os

import db
from app import create_app, load_env_file

load_env_file()
if len(os.getenv("JWT_SECRET", "")) < 32:
    # Refuse to run in production with a missing or weak signing key
    raise RuntimeError("Set JWT_SECRET to a random value of at least 32 characters")
db.DB_ENGINE = os.getenv("DB_ENGINE", "mysql")
app = create_app()
