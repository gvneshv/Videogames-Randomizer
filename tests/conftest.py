"""Ensures app.config.Settings() can be instantiated during test collection without requiring a real .env file -
Settings is a module-level singleton built at import time, so these must be set before anything imports app.*.
"""

import os

os.environ.setdefault("STEAM_API_KEY", "test-key")
os.environ.setdefault("SESSION_SECRET_KEY", "test-secret")
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
