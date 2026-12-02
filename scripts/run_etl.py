"""Run the full ETL:  python scripts/run_etl.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import config  # noqa: E402
from src.etl import run_etl  # noqa: E402

if __name__ == "__main__":
    print(f"Database mode: {config.DB_MODE}")
    run_etl()
