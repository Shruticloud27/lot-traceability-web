"""
Flexible intake of CSV files (used by the ETL and by the website's upload page).

Any CSV can be loaded as long as it has the few REQUIRED columns of its dataset type.
- Column names are matched loosely: case, spaces, dashes and common synonyms do not matter
  ("Lot Number", "lot_no", "LOT-ID" and "lot" all mean lot_no).
- Missing OPTIONAL columns are added empty, extra columns are kept aside (line tests: used as sensors).
- The delimiter (, ; tab |) and the text encoding are detected automatically.
"""
import io
import re

import pandas as pd

# dataset -> file name, required columns, {canonical column: [synonyms]}
DATASETS = {
    "line_tests": dict(
        file="line_tests.csv", label="Line test results (one row per tested unit)",
        required=["result"],                 # unit_id is created (U-00001 ...) when the file has none
        columns={
            "unit_id": ["unit", "id", "part_id", "part", "wafer_id", "serial", "serial_no", "sample_id", "test_unit_id",
                        "udi", "product_id", "unit_no", "sample", "row_id", "record_id"],
            "test_time": ["time", "timestamp", "date", "datetime", "test_date", "tested_at"],
            "result": ["response", "label", "labels", "pass_fail", "passfail", "status", "outcome", "target", "class", "y",
                       "test_result", "qc_result", "defective", "is_defective", "failed", "fail", "failure", "machine_failure",
                       "pass", "passed", "quality", "qc", "result_flag", "anomaly"],
        }),
    "suppliers": dict(
        file="suppliers.csv", label="Suppliers",
        required=["supplier_id"],
        columns={
            "supplier_id": ["supplier", "supplier_code", "vendor_id", "vendor", "vendor_code"],
            "supplier_name": ["name", "vendor_name", "company"],
            "country": ["nation"],
            "material": ["material_name", "item", "part", "commodity"],
            "uom": ["unit", "units", "unit_of_measure"],
            "approved_since": ["approved", "approval_date", "since"],
        }),
    "raw_material_lots": dict(
        file="raw_material_lots.csv", label="Raw material lots received",
        required=["lot_no"],
        columns={
            "lot_no": ["lot", "lot_id", "lot_number", "lot_code", "supplier_lot"],
            "grn_no": ["grn", "grn_number", "receipt_no", "receipt_number", "goods_receipt", "gr_no"],
            "supplier_id": ["supplier", "vendor", "vendor_id", "supplier_code"],
            "material": ["material_name", "item", "part", "component"],
            "received_date": ["receipt_date", "date_received", "received", "date", "receiving_date"],
            "qty_received": ["quantity", "qty", "received_qty", "quantity_received"],
            "uom": ["unit", "units", "unit_of_measure"],
            "storage_location": ["location", "store", "warehouse", "bin"],
        }),
    "receiving_inspections": dict(
        file="receiving_inspections.csv", label="Receiving inspections",
        required=["lot_no", "result"],
        columns={
            "inspection_id": ["id", "insp_id", "inspection_no", "inspection_number"],
            "lot_no": ["lot", "lot_id", "lot_number", "lot_code"],
            "supplier_id": ["supplier", "vendor", "vendor_id"],
            "inspection_date": ["date", "inspected_on", "insp_date"],
            "sample_size": ["sample", "samples", "sample_qty", "n"],
            "defects_found": ["defects", "defect_count", "defective", "rejects", "nonconforming"],
            "defect_type": ["defect", "defect_code", "defect_description"],
            "result": ["status", "outcome", "decision", "disposition", "inspection_result", "pass_fail"],
            "inspector": ["inspected_by", "qa", "checker"],
        }),
    "production_batches": dict(
        file="production_batches.csv", label="Production batches",
        required=["batch_id"],
        columns={
            "batch_id": ["batch", "batch_no", "batch_number", "work_order", "wo", "order_no"],
            "batch_type": ["type", "level", "stage"],
            "product_family": ["product", "product_name", "family", "item"],
            "line": ["production_line", "line_no", "line_id"],
            "start_date": ["date", "production_date", "start", "started"],
            "end_date": ["end", "finish_date", "completed"],
            "planned_qty": ["qty", "quantity", "planned", "batch_size", "order_qty"],
            "status": ["batch_status", "state"],
        }),
    "batch_inputs": dict(
        file="batch_inputs.csv", label="Batch inputs (which lot went into which batch)",
        required=["batch_id", "input_ref"],
        columns={
            "line_no": ["line", "seq", "row", "id"],
            "batch_id": ["batch", "batch_no", "work_order", "output_batch", "parent_batch"],
            "input_ref": ["lot_no", "lot", "lot_id", "input_lot", "component_lot", "material_lot", "input", "consumed_lot", "input_batch"],
            "grn_no": ["grn", "receipt_no", "goods_receipt"],
            "qty_used": ["qty", "quantity", "consumed_qty", "used"],
            "operator": ["shift", "user", "operator_name"],
        }),
    "finished_products": dict(
        file="finished_products.csv", label="Finished products",
        required=["serial_no"],
        columns={
            "serial_no": ["serial", "sn", "serial_number", "product_id", "unit_serial"],
            "batch_id": ["batch", "batch_no", "work_order"],
            "test_unit_id": ["unit_id", "test_id", "part_id"],
            "product_family": ["product", "family", "model"],
            "build_date": ["date", "production_date", "built", "manufactured"],
            "ship_status": ["status", "shipping_status", "state"],
            "customer": ["customer_name", "client", "shipped_to"],
        }),
    "customer_returns": dict(
        file="customer_returns.csv", label="Customer returns",
        required=["return_id"],
        columns={
            "return_id": ["rma", "rma_no", "rma_number", "return_no", "return_number", "id", "complaint_id"],
            "serial_no": ["serial", "sn", "serial_number", "product_id"],
            "batch_id": ["batch", "batch_no"],
            "customer": ["customer_name", "client"],
            "return_date": ["date", "returned_on", "rma_date"],
            "reason": ["failure_reason", "complaint", "issue", "problem", "defect"],
            "disposition": ["action", "resolution", "outcome"],
            "failure_confirmed": ["confirmed", "verified", "fault_confirmed"],
        }),
}


def key(name):
    """'Lot Number ' -> 'lotnumber' (used only for matching)."""
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def read_any_csv(source, filename=""):
    """Read a CSV (or Excel) file from a path or bytes; detects delimiter and encoding. Everything is read as text."""
    raw = source if isinstance(source, bytes) else open(source, "rb").read()
    name = str(filename or (source if not isinstance(source, bytes) else "")).lower()
    if name.endswith((".xlsx", ".xls")) or raw[:4] == b"PK\x03\x04":
        df = pd.read_excel(io.BytesIO(raw), dtype=str).fillna("")
        df.columns = [str(c).strip() for c in df.columns]
        return df
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    first = text.splitlines()[0] if text.strip() else ""
    sep = max([",", ";", "\t", "|"], key=first.count) if first else ","
    if first and first.count(sep) == 0 and len(first.split()) > 1:
        sep = r"\s+"                                  # space separated (like the original SECOM files)
    df = pd.read_csv(io.StringIO(text), sep=sep, dtype=str, keep_default_na=False, skipinitialspace=True,
                     engine="python", on_bad_lines="warn")
    df.columns = [str(c).strip() or f"column_{i + 1}" for i, c in enumerate(df.columns)]
    df = df.loc[:, [not c.lower().startswith("unnamed:") or df[c].astype(str).str.strip().any() for c in df.columns]]
    return df


def map_columns(dataset, df, manual=None):
    """Rename df columns to the canonical names. manual = {canonical: column in file} chosen by the user.
    Returns (df, report)."""
    spec = DATASETS[dataset]
    lookup = {}
    for canon, syns in spec["columns"].items():
        for s in [canon] + syns:
            lookup.setdefault(key(s), canon)
    mapping, used = {}, set()
    for canon, col in (manual or {}).items():
        if canon in spec["columns"] and col in df.columns and col not in mapping:
            mapping[col] = canon
            used.add(canon)
    # exact canonical names first, then synonyms
    for col in df.columns:
        c = lookup.get(key(col))
        if c and c not in used and key(col) == key(c):
            mapping[col] = c
            used.add(c)
    for col in df.columns:
        c = lookup.get(key(col))
        if col not in mapping and c and c not in used:
            mapping[col] = c
            used.add(c)
    out = df.rename(columns=mapping)
    missing_required = [c for c in spec["required"] if c not in out.columns]
    missing_optional = [c for c in spec["columns"] if c not in out.columns and c not in spec["required"]]
    extra = [c for c in df.columns if c not in mapping]
    report = dict(mapped={k: v for k, v in mapping.items()}, missing_required=missing_required,
                  missing_optional=missing_optional, extra=extra)
    return out, report


def standardize(dataset, df, manual=None):
    """Map columns and add empty optional columns. Raises ValueError if a required column is missing."""
    out, rep = map_columns(dataset, df, manual)
    if rep["missing_required"]:
        raise ValueError(f"{DATASETS[dataset]['label']}: required column(s) not found: "
                         f"{', '.join(rep['missing_required'])}. Columns in the file: {', '.join(map(str, df.columns))}")
    for c in DATASETS[dataset]["columns"]:
        if c not in out.columns:
            out[c] = ""
    if dataset == "line_tests" and not out["unit_id"].astype(str).str.strip().any():
        out["unit_id"] = [f"U-{i:05d}" for i in range(1, len(out) + 1)]
    if dataset != "line_tests":   # line tests keep extra columns: they are the sensor readings
        out = out[list(DATASETS[dataset]["columns"])]
    out = out.loc[:, ~out.columns.duplicated()]
    return out.fillna("").astype(str), rep


def guess_dataset(df):
    """Pick the dataset type whose columns match best (used when the user chooses 'Detect').
    The best match is returned even if it misses a required column: the upload page then asks the user
    which column to use, instead of silently loading the file as the wrong type."""
    best, score = None, 0
    numeric = None
    for name, spec in DATASETS.items():
        _, rep = map_columns(name, df)
        n = len(rep["mapped"])
        s = n / len(spec["columns"]) + 0.5 * n                        # share of the type's columns + count found
        s -= 0.75 * len(rep["missing_required"])
        if name == "line_tests":
            if numeric is None:
                numeric = sum(pd.to_numeric(df[c], errors="coerce").notna().mean() > 0.5 for c in df.columns[:200])
            s += 2 if numeric >= 3 else -1
        if n and s > score:
            best, score = name, s
    return best
