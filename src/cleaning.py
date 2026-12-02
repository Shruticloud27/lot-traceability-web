"""Small cleaning helpers + the data-quality (DQ) issue log."""
import re
from datetime import datetime

import pandas as pd

MISSING = {"", "N/A", "NA", "NAN", "NONE", "NULL", "-", "?", "UNKNOWN", "TBD"}


class DQLog:
    """Collects every problem the ETL finds or fixes, so nothing is hidden."""

    def __init__(self):
        self.rows = []

    def add(self, source, row_ref, column, issue_type, raw_value, action, severity="LOW"):
        self.rows.append(dict(source_file=source, row_ref=str(row_ref), column_name=column,
                              issue_type=issue_type, raw_value="" if raw_value is None else str(raw_value)[:120],
                              action_taken=action, severity=severity))

    def frame(self):
        df = pd.DataFrame(self.rows, columns=["source_file", "row_ref", "column_name", "issue_type",
                                              "raw_value", "action_taken", "severity"])
        df.insert(0, "issue_id", range(1, len(df) + 1))
        return df


def is_missing(v):
    return v is None or (isinstance(v, float) and pd.isna(v)) or str(v).strip().upper() in MISSING


def norm_text(v):
    return None if is_missing(v) else re.sub(r"\s+", " ", str(v)).strip()


def clean_id(v):
    """Fallback for IDs in any other format: trimmed, upper case, inner spaces -> '-'."""
    return None if is_missing(v) else re.sub(r"\s+", "-", str(v).strip()).upper()


def norm_lot(v):
    """'LOT-0042', 'lot0042', 'L42', 'Lot 42', 'LOT_042' -> 'LOT-0042'. Other formats are kept (cleaned)."""
    if is_missing(v):
        return None
    m = re.fullmatch(r"\s*(?:LOT|L)[\s_\-]*0*(\d{1,6})\s*", str(v), flags=re.I)
    return f"LOT-{int(m.group(1)):04d}" if m else clean_id(v)


def norm_batch(v):
    """'fb1001', 'FB 1001', 'FB-1001' -> 'FB-1001' (also SA- sub-assembly batches). Other formats kept (cleaned)."""
    if is_missing(v):
        return None
    m = re.fullmatch(r"\s*(FB|SA)[\s_\-]*0*(\d{1,6})\s*", str(v), flags=re.I)
    return f"{m.group(1).upper()}-{int(m.group(2))}" if m else clean_id(v)


def norm_serial(v):
    if is_missing(v):
        return None
    m = re.fullmatch(r"\s*SN[\s_\-]*(\d{4,9})\s*", str(v), flags=re.I)
    return f"SN-{m.group(1)}" if m else clean_id(v)


def norm_supplier(v):
    if is_missing(v):
        return None
    m = re.fullmatch(r"\s*SUP[\s_\-]*0*(\d{1,3})\s*", str(v), flags=re.I)
    return f"SUP-{int(m.group(1)):02d}" if m else clean_id(v)


def to_int(v):
    """'50', '50.0', ' 12 pcs' -> int, anything else -> None."""
    q, _ = parse_qty(v)
    return None if q is None else int(round(q))


DATE_FORMATS = ["%Y-%m-%d", "%d/%m/%Y", "%d-%b-%Y", "%d-%m-%Y", "%Y/%m/%d", "%d.%m.%Y", "%d %b %Y",
                "%b %d, %Y", "%d-%b-%y", "%Y%m%d"]


def parse_date(v):
    """Returns ISO 'YYYY-MM-DD' text, or None."""
    if is_missing(v):
        return None
    s = str(v).strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    try:   # timestamps like '2008-07-19 11:55:00' or other formats pandas understands
        d = pd.to_datetime(s[:19], errors="coerce", dayfirst=not re.match(r"\d{4}", s))
        return None if pd.isna(d) else d.date().isoformat()
    except Exception:
        return None


def parse_qty(v):
    """'500', '500 kg', '1,200', '56pcs' -> 500.0 ; returns (value, had_units_or_text)."""
    if is_missing(v):
        return None, False
    s = str(v).strip()
    m = re.fullmatch(r"(-?[\d,]+(?:\.\d+)?)\s*([A-Za-z]*)", s)
    if not m:
        return None, True
    return float(m.group(1).replace(",", "")), bool(m.group(2)) or "," in m.group(1)


RESULT_MAP = {"PASS": "PASS", "OK": "PASS", "ACCEPTED": "PASS", "ACCEPT": "PASS", "PASSED": "PASS", "GOOD": "PASS",
              "PASS (AFTER SORT)": "PASS", "RELEASED": "PASS", "APPROVED": "PASS",
              "FAIL": "FAIL", "FAILED": "FAIL", "REJECTED": "FAIL", "REJECT": "FAIL", "REJ": "FAIL", "NG": "FAIL",
              "NOT OK": "FAIL", "NOK": "FAIL", "BAD": "FAIL",
              "DEFECTIVE": "FAIL", "DEFECT": "FAIL", "SCRAP": "FAIL", "NONCONFORMING": "FAIL", "CONFORMING": "PASS", "HOLD": "CONDITIONAL", "ON HOLD": "CONDITIONAL",
              "CONDITIONAL": "CONDITIONAL", "UAI": "CONDITIONAL"}


def norm_result(v):
    return None if is_missing(v) else RESULT_MAP.get(str(v).strip().upper())


# line test result: SECOM uses -1 = pass, 1 = fail; Bosch uses 0 = pass, 1 = fail
LINE_RESULT = {"-1": "PASS", "0": "PASS", "-1.0": "PASS", "0.0": "PASS", "1": "FAIL", "1.0": "FAIL",
               "Y": "FAIL", "N": "PASS", "TRUE": "FAIL", "FALSE": "PASS"}


def norm_line_result(v):
    if is_missing(v):
        return None
    s = str(v).strip().upper()
    return LINE_RESULT.get(s) or RESULT_MAP.get(s)
