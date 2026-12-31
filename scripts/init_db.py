"""Idempotent database initialization CLI.

Usage:
    python -m scripts.init_db
    SEED_DEMO=1 python -m scripts.init_db
"""
import logging
from app.services.seed_service import init_db

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

if __name__ == "__main__":
    init_db()
    logging.info("Database initialization complete.")
