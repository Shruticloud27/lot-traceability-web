"""
Convert the original SECOM files (data/source/secom/) into data/raw/line_tests.csv.

line_tests.csv columns:
  unit_id    U-0001 ... U-1567 (row order of the original file)
  test_time  date and time of the line test
  result     PASS or FAIL  (original label: -1 = pass, 1 = fail)
  S001..S590 the 590 sensor measurements (empty = not measured)

Run:  python scripts/prepare_secom.py
"""
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "data" / "source" / "secom"
OUT = ROOT / "data" / "raw" / "line_tests.csv"


def main():
    values = pd.read_csv(SRC / "secom.data", sep=" ", header=None)
    labels = pd.read_csv(SRC / "secom_labels.data", sep=" ", header=None, names=["label", "time"])
    values.columns = [f"S{i + 1:03d}" for i in range(values.shape[1])]
    out = pd.DataFrame({
        "unit_id": [f"U-{i + 1:04d}" for i in range(len(values))],
        "test_time": pd.to_datetime(labels["time"], format="%d/%m/%Y %H:%M:%S").dt.strftime("%Y-%m-%d %H:%M:%S"),
        "result": labels["label"].map({-1: "PASS", 1: "FAIL"}),
    })
    out = pd.concat([out, values], axis=1)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(OUT, index=False)
    print(f"Wrote {OUT.relative_to(ROOT)}: {len(out)} units, {values.shape[1]} sensors, "
          f"{(out['result'] == 'FAIL').sum()} failed.")


if __name__ == "__main__":
    main()
