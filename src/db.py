"""Database connection (SQLAlchemy) - works with Supabase PostgreSQL or a local SQLite file."""
import re

import pandas as pd
from sqlalchemy import create_engine, inspect, text

from src import config

# load order (parents first). Deleting happens in reverse order.
TABLE_ORDER = [
    "suppliers", "raw_lots", "receiving_inspections", "production_batches", "batch_inputs",
    "finished_products", "line_tests", "sensor_stats", "customer_returns",
    "lineage_edges", "validation_results", "dq_issues", "etl_runs",
]
OLD_TABLES = ["bosch_parts", "station_measurements"]     # from an earlier version of the project


def get_engine():
    if config.DB_MODE == "supabase":
        url = config.DATABASE_URL
        if not url:
            raise RuntimeError("DB_MODE=supabase but DATABASE_URL is empty. Check your .env file.")
        url = re.sub(r"^postgres(ql)?://", "postgresql+psycopg2://", url)
        args = {"sslmode": "require"} if "supabase" in url and "sslmode" not in url else {}
        return create_engine(url, pool_pre_ping=True, connect_args=args)
    config.SQLITE_PATH.parent.mkdir(parents=True, exist_ok=True)
    return create_engine(f"sqlite:///{config.SQLITE_PATH}")


def _drop_all(engine):
    cascade = " CASCADE" if engine.dialect.name == "postgresql" else ""
    with engine.begin() as con:
        for t in list(reversed(TABLE_ORDER)) + OLD_TABLES:
            con.execute(text(f"DROP TABLE IF EXISTS {t}{cascade}"))


def create_schema(engine, frames=None):
    """Create the tables. If a table already exists with different columns (older version), rebuild them all."""
    if frames:
        insp = inspect(engine)
        for t, df in frames.items():
            if insp.has_table(t):
                have = {c["name"] for c in insp.get_columns(t)}
                if not set(df.columns) <= have:
                    _drop_all(engine)
                    break
    sql = config.SCHEMA_FILE.read_text(encoding="utf-8")
    sql = re.sub(r"--[^\n]*", "", sql)
    with engine.begin() as con:
        for stmt in [s.strip() for s in sql.split(";") if s.strip()]:
            con.execute(text(stmt))


def _fit_lengths(engine, t, df):
    """Cut text that is longer than its VARCHAR(n) column, so PostgreSQL never rejects a row."""
    for c in inspect(engine).get_columns(t):
        n = getattr(c["type"], "length", None)
        if n and c["name"] in df.columns and df[c["name"]].dtype == object:
            df[c["name"]] = df[c["name"]].map(lambda v: v[:n] if isinstance(v, str) else v)
    return df


def load_tables(engine, frames: dict):
    """Empty every table and insert the fresh DataFrames (keeps the schema / keys)."""
    frames = {t: _fit_lengths(engine, t, df.copy()) for t, df in frames.items() if df is not None}
    with engine.begin() as con:
        for t in reversed(TABLE_ORDER):
            con.execute(text(f"DELETE FROM {t}"))
        for t in TABLE_ORDER:
            df = frames.get(t)
            if df is not None and len(df):
                df = df.astype(object).where(pd.notna(df), None)
                df.to_sql(t, con, if_exists="append", index=False, method="multi", chunksize=400)


def has_data(engine):
    try:
        if not inspect(engine).has_table("etl_runs"):
            return False
        with engine.connect() as con:
            return con.execute(text("SELECT COUNT(*) FROM etl_runs")).scalar() > 0
    except Exception:
        return False


def query(engine, sql, params=None):
    with engine.connect() as con:
        return pd.read_sql(text(sql), con, params=params or {})
