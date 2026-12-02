"""Project settings. Everything is read from the .env file (or the hosting service's environment variables)."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw"
PROCESSED_DIR = ROOT / "data" / "processed"
SCHEMA_FILE = ROOT / "database" / "schema.sql"

load_dotenv(ROOT / ".env")


def get_setting(name, default=None):
    return os.getenv(name) or default


# ---- the ONE setting that chooses the database ----------------------------
# DB_MODE=sqlite   -> local file data/traceability.db (no setup needed)
# DB_MODE=supabase -> PostgreSQL on Supabase, uses DATABASE_URL
DB_MODE = (get_setting("DB_MODE", "sqlite") or "sqlite").strip().lower()
DATABASE_URL = get_setting("DATABASE_URL", "")
SQLITE_PATH = ROOT / "data" / "traceability.db"
