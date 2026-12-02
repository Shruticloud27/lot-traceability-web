# SECOM dataset (real production line data)

- **What:** 1,567 production units from a real semiconductor manufacturing line. Each unit has 590 sensor
  measurements from the process steps, a timestamp, and a pass/fail result from the in-house line test
  (-1 = pass, 1 = fail). 104 units failed.
- **Period:** 19 July 2008 to 17 October 2008
- **Source:** UCI Machine Learning Repository, "SECOM" (McCann, M. & Johnston, A., 2008).
  https://archive.ics.uci.edu/dataset/179/secom  (DOI: 10.24432/C54305)
- **Licence:** Creative Commons Attribution 4.0 (CC BY 4.0)
- **Files here:** `secom.data` (sensor values, space separated, NaN = not measured) and
  `secom_labels.data` (result and timestamp). They are the original files, unchanged.
- `scripts/prepare_secom.py` converts them to `data/raw/line_tests.csv`, which the ETL reads.
