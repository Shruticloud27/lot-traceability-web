"""
ETL pipeline:  Extract raw CSVs -> Clean -> Combine / link -> Validate lineage -> Load into the database.

Run from the project folder:   python scripts/run_etl.py
"""
import re
import traceback
from datetime import datetime

import numpy as np
import pandas as pd

from src import config, db, intake
from src.cleaning import (DQLog, norm_batch, norm_line_result, norm_lot, norm_result, norm_serial, norm_supplier,
                          norm_text, parse_date, parse_qty, is_missing, to_int)

FILE_OF = {k: v["file"] for k, v in intake.DATASETS.items()}
_rows_read = {}


def read_raw(dataset, log=None):
    """Read one raw file with flexible column names. A missing file gives an empty table (logged)."""
    path = config.RAW_DIR / FILE_OF[dataset]
    cols = list(intake.DATASETS[dataset]["columns"])
    if not path.exists():
        if log is not None:
            log.add(FILE_OF[dataset], "*", "*", "missing_file", "", "file not found - treated as empty", "HIGH")
        _rows_read[dataset] = 0
        return pd.DataFrame(columns=cols)
    df = intake.read_any_csv(path)
    out, rep = intake.standardize(dataset, df)
    if log is not None:
        for src, canon in rep["mapped"].items():
            if str(src) != canon:
                log.add(FILE_OF[dataset], "header", canon, "column_name", src, f"column '{src}' read as {canon}")
    out = out.apply(lambda c: c.str.strip())
    out = out[~(out[cols].apply(lambda c: c.map(is_missing))).all(axis=1)].reset_index(drop=True)   # blank lines
    _rows_read[dataset] = len(out)
    return out


def _unique_ids(values, prefix):
    """Fill blank IDs (PREFIX-0001 ...) and make duplicates unique (ID-2, ID-3)."""
    seen, out = {}, []
    for n, v in enumerate(values, 1):
        v = norm_text(v) or f"{prefix}-{n:04d}"
        seen[v] = seen.get(v, 0) + 1
        out.append(v if seen[v] == 1 else f"{v}-{seen[v]}")
    return out


# =========================================================== EXTRACT + CLEAN
ISO = re.compile(r"\d{4}-\d{2}-\d{2}")


def _date(log, src, row, col, raw):
    d = parse_date(raw)
    if d and not ISO.fullmatch(str(raw)):
        log.add(src, row, col, "date_format", raw, f"converted to {d}")
    elif d is None and not is_missing(raw):
        log.add(src, row, col, "invalid_value", raw, "date could not be read - left empty", "MEDIUM")
    return d


def _label(v):
    t = norm_text(v)
    return t.capitalize() if t else None


def clean_suppliers(log):
    df = read_raw("suppliers", log)
    df["supplier_id"] = df["supplier_id"].map(norm_supplier)
    bad = df["supplier_id"].isna()
    for i in df[bad].index:
        log.add("suppliers.csv", i + 2, "supplier_id", "missing_value", "", "row dropped (no supplier code)", "MEDIUM")
    df = df[~bad].copy()
    df["supplier_name"] = df.apply(lambda r: (norm_text(r["supplier_name"]) or r["supplier_id"]).title()
                                   if norm_text(r["supplier_name"]) else r["supplier_id"], axis=1)
    dup = df.duplicated("supplier_id", keep="first")
    for i in df[dup].index:
        log.add("suppliers.csv", i + 2, "supplier_id", "duplicate_key", df.at[i, "supplier_id"], "dropped duplicate supplier row")
    df = df[~dup].copy()
    df["approved_since"] = [_date(log, "suppliers.csv", i + 2, "approved_since", v) for i, v in df["approved_since"].items()]
    for c in ("country", "material", "uom"):
        df[c] = df[c].map(norm_text)
    return df[["supplier_id", "supplier_name", "country", "material", "uom", "approved_since"]].reset_index(drop=True)


LOT_COLS = ["lot_key", "lot_no", "grn_no", "supplier_id", "material", "received_date", "qty_received", "uom",
            "storage_location", "is_reused_id", "inspection_status"]


def clean_lots(log, suppliers):
    known_materials = {str(m).upper(): m for m in suppliers["material"].dropna()}
    df = read_raw("raw_material_lots", log)
    n0 = len(df)
    dup = df.duplicated(keep="first")
    for i in df[dup].index:
        log.add("raw_material_lots.csv", i + 2, "*", "duplicate_row", df.at[i, "grn_no"], "dropped exact duplicate")
    df = df[~dup].copy()
    out, seen_grn = [], set()
    for i, r in df.iterrows():
        row = i + 2
        lot = norm_lot(r["lot_no"])
        if lot is None:
            log.add("raw_material_lots.csv", row, "lot_no", "missing_lot_id", r["lot_no"], "row dropped (no lot number)", "HIGH")
            continue
        if r["lot_no"] != lot:
            log.add("raw_material_lots.csv", row, "lot_no", "lot_id_format", r["lot_no"], f"standardised to {lot}")
        sup = norm_supplier(r["supplier_id"])
        if sup and r["supplier_id"] != sup:
            log.add("raw_material_lots.csv", row, "supplier_id", "code_format", r["supplier_id"], f"standardised to {sup}")
        d = _date(log, "raw_material_lots.csv", row, "received_date", r["received_date"])
        q, had_text = parse_qty(r["qty_received"])
        if q is None:
            log.add("raw_material_lots.csv", row, "qty_received", "missing_value", r["qty_received"], "left empty", "MEDIUM")
        elif q <= 0:
            log.add("raw_material_lots.csv", row, "qty_received", "invalid_value", r["qty_received"], "negative quantity set to empty", "MEDIUM")
            q = None
        elif had_text:
            log.add("raw_material_lots.csv", row, "qty_received", "units_in_number", r["qty_received"], f"converted to {q:g}")
        mat = norm_text(r["material"])
        fixed = known_materials.get((mat or "").upper(), mat)
        if mat and fixed != r["material"]:
            log.add("raw_material_lots.csv", row, "material", "text_case", r["material"], f"standardised to {fixed}")
            mat = fixed
        grn = norm_text(r["grn_no"])
        if grn and grn in seen_grn:
            log.add("raw_material_lots.csv", row, "grn_no", "duplicate_key", grn, "GRN number already used - cleared", "MEDIUM")
            grn = None
        seen_grn.add(grn)
        out.append(dict(lot_no=lot, grn_no=grn, supplier_id=sup, material=mat, received_date=d,
                        qty_received=q, uom=norm_text(r["uom"]), storage_location=norm_text(r["storage_location"])))
    lots = pd.DataFrame(out, columns=["lot_no", "grn_no", "supplier_id", "material", "received_date", "qty_received",
                                      "uom", "storage_location"])
    # ---- re-used lot IDs: same lot number on two different physical receipts
    lots = lots.sort_values(["lot_no", "received_date"], na_position="last").reset_index(drop=True)
    lots["seq"] = lots.groupby("lot_no").cumcount() + 1
    lots["lot_key"] = [n if q == 1 else f"{n}-R{q}" for n, q in zip(lots["lot_no"], lots["seq"])]
    lots["is_reused_id"] = lots["lot_no"].map(lots["lot_no"].value_counts()).gt(1).astype(int)
    for _, r in lots[lots["seq"] > 1].iterrows():
        log.add("raw_material_lots.csv", r["grn_no"] or r["lot_key"], "lot_no", "reused_lot_id", r["lot_no"],
                f"same lot number already used; this receipt stored as {r['lot_key']}", "HIGH")
    # every supplier on a lot must exist in the supplier list (database foreign key)
    if len(lots):
        material_of = suppliers.set_index("supplier_id")["material"].to_dict()
        for _, r in lots.iterrows():
            if r["material"] is None and r["supplier_id"] in material_of:
                lots.loc[lots["lot_key"] == r["lot_key"], "material"] = material_of[r["supplier_id"]]
    return lots.drop(columns="seq"), n0


def add_missing_suppliers(log, suppliers, lots):
    """Supplier codes used on lots but not in the supplier list are added (name = code) so nothing is lost."""
    known = set(suppliers["supplier_id"])
    extra = []
    for sid, grp in lots.dropna(subset=["supplier_id"]).groupby("supplier_id"):
        if sid not in known:
            mat = grp["material"].dropna()
            extra.append(dict(supplier_id=sid, supplier_name=sid, country=None,
                              material=mat.mode().iloc[0] if len(mat) else None, uom=None, approved_since=None))
            log.add("raw_material_lots.csv", sid, "supplier_id", "unknown_supplier", sid,
                    "supplier not in supplier list - added with its code as name", "MEDIUM")
    return pd.concat([suppliers, pd.DataFrame(extra)], ignore_index=True) if extra else suppliers


def resolve_lot(lots, lot_no, supplier=None, on_date=None, grn=None):
    """Find the right physical lot for a messy reference.  Returns (lot_key, status, note)."""
    if grn:
        hit = lots[lots["grn_no"] == grn]
        if len(hit):
            return hit.iloc[0]["lot_key"], "CONFIRMED" if lot_no else "RECOVERED", "matched by GRN number"
    if not lot_no:
        return None, "MISSING", "no lot number and no GRN"
    cands = lots[lots["lot_no"] == lot_no]
    if len(cands) == 0:                      # maybe the reference is already a lot_key (e.g. LOT-0042-R2)
        cands = lots[lots["lot_key"] == lot_no]
    if supplier:
        s = cands[cands["supplier_id"] == supplier]
        cands = s if len(s) else cands
    if len(cands) == 0:
        return None, "UNRESOLVED", f"{lot_no} not found in receiving records"
    if len(cands) == 1:
        return cands.iloc[0]["lot_key"], "CONFIRMED", "unique lot number"
    if on_date:
        before = cands[cands["received_date"].fillna("9999") <= on_date]
        if len(before):
            pick = before.sort_values("received_date").iloc[-1]
            return pick["lot_key"], "INFERRED", f"lot number re-used; picked latest receipt before {on_date}"
    pick = cands.sort_values("received_date", na_position="last").iloc[0]
    return pick["lot_key"], "INFERRED", "lot number re-used; picked earliest receipt"


INS_COLS = ["inspection_id", "lot_key", "lot_ref_raw", "supplier_id", "inspection_date", "sample_size", "defects_found",
            "defect_rate", "defect_type", "result", "inspector"]


def clean_inspections(log, lots):
    df = read_raw("receiving_inspections", log)
    ids = _unique_ids(df["inspection_id"], "INS")
    out = []
    for n, (i, r) in enumerate(df.iterrows()):
        row = i + 2
        lot = norm_lot(r["lot_no"])
        sup = norm_supplier(r["supplier_id"])
        d = _date(log, "receiving_inspections.csv", row, "inspection_date", r["inspection_date"])
        key, status, note = resolve_lot(lots, lot, sup, d)
        if key is None:
            log.add("receiving_inspections.csv", row, "lot_no", "unlinked_record", r["lot_no"], note, "HIGH")
        elif status == "INFERRED":
            log.add("receiving_inspections.csv", row, "lot_no", "ambiguous_lot_id", r["lot_no"], note, "MEDIUM")
        res = norm_result(r["result"])
        if res is None and not is_missing(r["result"]):
            res = str(r["result"]).strip().upper()[:20]
            log.add("receiving_inspections.csv", row, "result", "category_label", r["result"], "unknown result word - kept as is", "MEDIUM")
        elif res != r["result"]:
            log.add("receiving_inspections.csv", row, "result", "category_label", r["result"], f"mapped to {res}")
        sz, k = to_int(r["sample_size"]), to_int(r["defects_found"])
        out.append(dict(inspection_id=ids[n], lot_key=key, lot_ref_raw=r["lot_no"], supplier_id=sup,
                        inspection_date=d, sample_size=sz, defects_found=k,
                        defect_rate=round(k / sz, 4) if sz and k is not None else None,
                        defect_type=norm_text(r["defect_type"]), result=res, inspector=norm_text(r["inspector"])))
    ins = pd.DataFrame(out, columns=INS_COLS)
    # lot status = result of the LATEST inspection
    last = ins.dropna(subset=["lot_key", "result"]).sort_values(["inspection_date", "inspection_id"], na_position="first") \
        .groupby("lot_key")["result"].last()
    lots["inspection_status"] = lots["lot_key"].map(last).fillna("NOT INSPECTED")
    for k in lots.loc[lots["inspection_status"] == "NOT INSPECTED", "lot_key"]:
        log.add("receiving_inspections.csv", k, "lot_key", "missing_inspection", k, "lot has no receiving inspection record", "HIGH")
    return ins


BATCH_COLS = ["batch_id", "batch_type", "product_family", "line", "start_date", "end_date", "planned_qty", "status"]


def _batch_type(raw, batch_id, sub_ids):
    t = (norm_text(raw) or "").upper()
    if t:
        return "SUB-ASSEMBLY" if re.search(r"SUB|SA\b|ASSEMBLY|INTERMEDIATE|WIP|COMPONENT", t) else "FINAL"
    return "SUB-ASSEMBLY" if batch_id.startswith("SA") or batch_id in sub_ids else "FINAL"


def clean_batches(log, sub_ids=()):
    df = read_raw("production_batches", log)
    out = []
    for i, r in df.iterrows():
        row = i + 2
        b = norm_batch(r["batch_id"])
        if b is None:
            log.add("production_batches.csv", row, "batch_id", "missing_batch_id", r["batch_id"], "row dropped (no batch id)", "HIGH")
            continue
        if b != r["batch_id"]:
            log.add("production_batches.csv", row, "batch_id", "batch_id_format", r["batch_id"], f"standardised to {b}")
        status = _label(r["status"])
        if status and status != r["status"]:
            log.add("production_batches.csv", row, "status", "category_label", r["status"], f"mapped to {status}")
        out.append(dict(batch_id=b, batch_type=_batch_type(r["batch_type"], b, sub_ids), type_given=not is_missing(r["batch_type"]),
                        product_family=norm_text(r["product_family"]), line=norm_text(r["line"]),
                        start_date=_date(log, "production_batches.csv", row, "start_date", r["start_date"]),
                        end_date=_date(log, "production_batches.csv", row, "end_date", r["end_date"]),
                        planned_qty=to_int(r["planned_qty"]), status=status))
    bt = pd.DataFrame(out, columns=BATCH_COLS + ["type_given"])
    dup = bt.duplicated("batch_id")
    for b in bt.loc[dup, "batch_id"]:
        log.add("production_batches.csv", b, "batch_id", "duplicate_key", b, "dropped duplicate batch row", "MEDIUM")
    return bt[~dup].reset_index(drop=True)


INPUT_COLS = ["input_line_id", "batch_id", "input_type", "input_lot_key", "input_batch_id", "raw_input_ref", "grn_no",
              "qty_used", "link_status", "operator"]


def clean_batch_inputs(log, lots, batches, df=None):
    df = read_raw("batch_inputs", log) if df is None else df
    dup = df.drop(columns="line_no").duplicated(keep="first")
    for i in df[dup].index:
        log.add("batch_inputs.csv", i + 2, "*", "duplicate_row", df.at[i, "input_ref"], "dropped duplicate consumption line", "MEDIUM")
    df = df[~dup]
    start = batches.set_index("batch_id")["start_date"].to_dict()
    known_batches = set(batches["batch_id"])
    lot_numbers = set(lots["lot_no"]) | set(lots["lot_key"])
    out = []
    for i, r in df.iterrows():
        row = i + 2
        b = norm_batch(r["batch_id"])
        if b not in known_batches:
            log.add("batch_inputs.csv", row, "batch_id", "unknown_batch_id", r["batch_id"],
                    "batch not in production records - consumption line skipped", "HIGH")
            continue
        if b != r["batch_id"]:
            log.add("batch_inputs.csv", row, "batch_id", "batch_id_format", r["batch_id"], f"standardised to {b}")
        q, had_text = parse_qty(r["qty_used"])
        if had_text and q is not None:
            log.add("batch_inputs.csv", row, "qty_used", "units_in_number", r["qty_used"], f"converted to {q:g}")
        rec = dict(input_line_id=len(out) + 1, batch_id=b, input_type="LOT", input_lot_key=None, input_batch_id=None,
                   raw_input_ref=norm_text(r["input_ref"]), grn_no=norm_text(r["grn_no"]), qty_used=q, link_status=None,
                   operator=norm_text(r["operator"]))
        sub = norm_batch(r["input_ref"])
        lot = norm_lot(r["input_ref"])
        if sub and sub in known_batches and sub != b and lot not in lot_numbers:
            rec.update(input_type="BATCH", input_batch_id=sub, link_status="CONFIRMED")
        else:
            if lot and lot != r["input_ref"]:
                log.add("batch_inputs.csv", row, "input_ref", "lot_id_format", r["input_ref"], f"standardised to {lot}")
            key, status, note = resolve_lot(lots, lot, None, start.get(b), rec["grn_no"])
            rec.update(input_lot_key=key, link_status=status)
            if status == "RECOVERED":
                log.add("batch_inputs.csv", row, "input_ref", "missing_lot_id", r["input_ref"], f"recovered {key} from {rec['grn_no']}", "MEDIUM")
            elif status == "MISSING":
                log.add("batch_inputs.csv", row, "input_ref", "missing_lot_id", r["input_ref"], "cannot recover - lineage gap", "HIGH")
            elif status == "UNRESOLVED":
                log.add("batch_inputs.csv", row, "input_ref", "unknown_lot_id", r["input_ref"], note + " - lineage gap", "HIGH")
            elif status == "INFERRED":
                log.add("batch_inputs.csv", row, "input_ref", "ambiguous_lot_id", r["input_ref"], f"{note} -> {key}", "MEDIUM")
        out.append(rec)
    return pd.DataFrame(out, columns=INPUT_COLS)


PRODUCT_COLS = ["serial_no", "batch_id", "batch_ref_raw", "test_unit_id", "product_family", "build_date", "ship_status", "customer"]


def clean_products(log, batches, test_units=()):
    df = read_raw("finished_products", log)
    known = set(batches["batch_id"])
    family = batches.set_index("batch_id")["product_family"].to_dict()
    bdate = batches.set_index("batch_id")["start_date"].to_dict()
    tested = set(test_units)
    out = []
    for i, r in df.iterrows():
        row = i + 2
        sn = norm_serial(r["serial_no"])
        if sn is None:
            log.add("finished_products.csv", row, "serial_no", "missing_serial", r["serial_no"], "row dropped (no serial number)", "HIGH")
            continue
        if sn != r["serial_no"]:
            log.add("finished_products.csv", row, "serial_no", "serial_format", r["serial_no"], f"standardised to {sn}")
        b = norm_batch(r["batch_id"])
        if b is None:
            log.add("finished_products.csv", row, "batch_id", "missing_batch_id", r["batch_id"], "product cannot be traced to a batch", "HIGH")
        elif b not in known:
            log.add("finished_products.csv", row, "batch_id", "unknown_batch_id", r["batch_id"], "batch not in production records", "HIGH")
            b = None
        ship = _label(r["ship_status"])
        if ship and ship != r["ship_status"]:
            log.add("finished_products.csv", row, "ship_status", "category_label", r["ship_status"], f"mapped to {ship}")
        unit = norm_text(r["test_unit_id"])
        if unit is None and sn in tested:
            unit = sn                          # line test file uses the serial number itself
        out.append(dict(serial_no=sn, batch_id=b, batch_ref_raw=norm_text(r["batch_id"]), test_unit_id=unit,
                        product_family=norm_text(r["product_family"]) or family.get(b),
                        build_date=_date(log, "finished_products.csv", row, "build_date", r["build_date"]) or bdate.get(b),
                        ship_status=ship, customer=norm_text(r["customer"])))
    p = pd.DataFrame(out, columns=PRODUCT_COLS)
    dup = p.duplicated("serial_no")
    for s_ in p.loc[dup, "serial_no"]:
        log.add("finished_products.csv", s_, "serial_no", "duplicate_key", s_, "dropped duplicate product row", "MEDIUM")
    return p[~dup].reset_index(drop=True)


def clean_line_tests(log):
    """
    Production line test results, one row per tested unit (format of the UCI SECOM dataset, also accepts
    Bosch-style files with Id / Response). Every extra numeric column is treated as a sensor reading.
    Returns (line_tests, sensor_stats).
    """
    df = read_raw("line_tests", log)
    src = FILE_OF["line_tests"]
    base = list(intake.DATASETS["line_tests"]["columns"])
    cols = {}
    for c in [c for c in df.columns if c not in base]:
        v = pd.to_numeric(df[c].replace("", np.nan), errors="coerce")
        if v.notna().any():
            cols[str(c)] = v
    sensors = pd.DataFrame(cols, index=df.index)
    res = df["result"].map(norm_line_result)
    for i in res[res.isna()].index[:50]:
        log.add(src, i + 2, "result", "invalid_value", df.at[i, "result"], "test result not readable - unit kept, result empty", "MEDIUM")
    unit = df["unit_id"].map(norm_text)
    keep = unit.notna()
    for i in unit[~keep].index[:50]:
        log.add(src, i + 2, "unit_id", "missing_value", "", "row dropped (no unit id)", "MEDIUM")
    lt = pd.DataFrame(dict(unit_id=unit, test_time=df["test_time"].map(norm_text), result=res,
                           sensors_measured=sensors.notna().sum(axis=1).astype(int) if sensors.shape[1] else 0,
                           missing_pct=(sensors.isna().mean(axis=1) * 100).round(1) if sensors.shape[1] else 0.0))[keep]
    dup = lt.duplicated("unit_id")
    if dup.any():
        log.add(src, "*", "unit_id", "duplicate_key", f"{int(dup.sum())} rows", "dropped duplicate unit rows", "MEDIUM")
    lt = lt[~dup]
    sensors = sensors.loc[lt.index]
    if sensors.shape[1]:
        miss = sensors.isna().mean().mean() * 100
        if miss > 0:
            log.add(src, "*", "sensor columns", "sparse_measurements", f"{miss:.1f}% empty",
                    f"kept: {sensors.shape[1]} sensor columns, empty readings are ignored in averages")
        const = sensors.columns[sensors.nunique() <= 1]
        if len(const):
            log.add(src, "*", "sensor columns", "constant_column", f"{len(const)} columns",
                    "sensor never changes - left out of the sensor comparison")
    stats = []
    fail = lt["result"] == "FAIL"
    ok = lt["result"] == "PASS"
    for c in sensors.columns:
        v = sensors[c]
        if v.nunique() <= 1:
            continue
        sd = v.std()
        mp, mf = v[ok].mean(), v[fail].mean()
        eff = abs(mf - mp) / sd if sd and pd.notna(mp) and pd.notna(mf) else None
        stats.append(dict(sensor=c, units_measured=int(v.notna().sum()), mean_pass=mp, mean_fail=mf,
                          effect_size=eff, missing_pct=round(v.isna().mean() * 100, 1)))
    st = pd.DataFrame(stats, columns=["sensor", "units_measured", "mean_pass", "mean_fail", "effect_size", "missing_pct"])
    for c in ("mean_pass", "mean_fail", "effect_size"):
        st[c] = pd.to_numeric(st[c], errors="coerce").round(4)
    return lt.reset_index(drop=True), st.sort_values("effect_size", ascending=False, na_position="last").reset_index(drop=True)


RETURN_COLS = ["return_id", "serial_no", "serial_ref_raw", "batch_id", "customer", "return_date", "reason", "disposition",
               "failure_confirmed", "link_status"]


def clean_returns(log, products, batches):
    df = read_raw("customer_returns", log)
    dup = df.duplicated(keep="first")
    for i in df[dup].index:
        log.add("customer_returns.csv", i + 2, "*", "duplicate_row", df.at[i, "return_id"], "dropped duplicate return", "MEDIUM")
    df = df[~dup]
    ids = _unique_ids(df["return_id"], "RET")
    p_batch = products.set_index("serial_no")["batch_id"].to_dict()
    known_batches = set(batches["batch_id"])
    canon = {x.strip().upper(): x.strip() for x in df["reason"] if x and not x.isupper()}
    out = []
    for n, (i, r) in enumerate(df.iterrows()):
        row = i + 2
        sn = norm_serial(r["serial_no"])
        b = norm_batch(r["batch_id"])
        if b and b not in known_batches:
            log.add("customer_returns.csv", row, "batch_id", "unknown_batch_id", r["batch_id"], "batch not in production records", "MEDIUM")
            b = None
        status = "CONFIRMED"
        if sn and sn != r["serial_no"]:
            log.add("customer_returns.csv", row, "serial_no", "serial_format", r["serial_no"], f"standardised to {sn}")
        if sn and sn not in p_batch:
            log.add("customer_returns.csv", row, "serial_no", "unknown_serial", r["serial_no"], "serial not in production records", "HIGH")
            sn, status = None, "UNRESOLVED"
        if sn is None and b:
            status = "BATCH ONLY"
            log.add("customer_returns.csv", row, "serial_no", "missing_serial", r["serial_no"], f"linked to batch {b} only", "MEDIUM")
        elif sn is None and status != "UNRESOLVED":
            status = "UNRESOLVED"
        if sn and not b:
            b = p_batch.get(sn)
        reason = norm_text(r["reason"])
        if reason and reason.isupper():
            reason = canon.get(reason.upper(), reason.capitalize())
            log.add("customer_returns.csv", row, "reason", "text_case", r["reason"], f"standardised to {reason}")
        conf = (norm_text(r["failure_confirmed"]) or "").upper()[:1]
        conf = {"T": "Y", "1": "Y", "F": "N", "0": "N"}.get(conf, conf) or None
        out.append(dict(return_id=ids[n], serial_no=sn, serial_ref_raw=norm_text(r["serial_no"]), batch_id=b,
                        customer=norm_text(r["customer"]),
                        return_date=_date(log, "customer_returns.csv", row, "return_date", r["return_date"]),
                        reason=reason or "Not given", disposition=_label(r["disposition"]),
                        failure_confirmed=conf, link_status=status))
    return pd.DataFrame(out, columns=RETURN_COLS)


# =========================================================== COMBINE: lineage graph
def build_edges(inputs, products, returns):
    e = []
    for _, r in inputs.iterrows():
        if r["input_type"] == "BATCH":
            e.append((f"BATCH:{r['input_batch_id']}", f"BATCH:{r['batch_id']}", "SUBASSEMBLY_TO_BATCH", r["qty_used"], "CONFIRMED"))
        elif pd.notna(r["input_lot_key"]):
            e.append((f"LOT:{r['input_lot_key']}", f"BATCH:{r['batch_id']}", "LOT_TO_BATCH", r["qty_used"], r["link_status"]))
    for _, r in products[products["batch_id"].notna()].iterrows():
        e.append((f"BATCH:{r['batch_id']}", f"PRODUCT:{r['serial_no']}", "BATCH_TO_PRODUCT", 1, "CONFIRMED"))
    for _, r in returns.iterrows():
        if pd.notna(r["serial_no"]):
            e.append((f"PRODUCT:{r['serial_no']}", f"RETURN:{r['return_id']}", "PRODUCT_TO_RETURN", 1, "CONFIRMED"))
        elif pd.notna(r["batch_id"]):
            e.append((f"BATCH:{r['batch_id']}", f"RETURN:{r['return_id']}", "BATCH_TO_RETURN", 1, "INFERRED"))
    df = pd.DataFrame(e, columns=["parent_node", "child_node", "edge_type", "qty", "confidence"])
    df = df.groupby(["parent_node", "child_node", "edge_type", "confidence"], as_index=False)["qty"].sum()
    df.insert(0, "edge_id", range(1, len(df) + 1))
    return df[["edge_id", "parent_node", "child_node", "edge_type", "qty", "confidence"]]


# =========================================================== VALIDATE lineage
def validate(lots, batches, inputs, products, returns):
    v = []

    def add(name, etype, eid, node, sev, detail):
        v.append(dict(check_name=name, entity_type=etype, entity_id=eid, node_id=node, severity=sev, detail=detail))

    lot = lots.set_index("lot_key")
    start = batches.set_index("batch_id")["start_date"]
    for _, r in inputs.iterrows():
        b = r["batch_id"]
        if r["link_status"] in ("MISSING", "UNRESOLVED"):
            add("Input lot cannot be identified", "BATCH", b, f"BATCH:{b}", "HIGH",
                f"Consumption line {r['input_line_id']} (ref '{r['raw_input_ref'] if pd.notna(r['raw_input_ref']) else 'blank'}') has no traceable lot")
        if r["link_status"] == "INFERRED":
            add("Re-used lot ID (inferred link)", "BATCH", b, f"BATCH:{b}", "MEDIUM",
                f"'{r['raw_input_ref']}' matches more than one receipt; linked to {r['input_lot_key']} by date")
        k = r["input_lot_key"]
        if pd.notna(k) and k in lot.index:
            L = lot.loc[k]
            if L["received_date"] and start.get(b) and start[b] < L["received_date"]:
                add("Lot used before receipt", "BATCH", b, f"LOT:{k}", "HIGH",
                    f"{k} received {L['received_date']} but batch {b} started {start[b]}")
            if L["inspection_status"] == "FAIL":
                add("Rejected lot consumed", "LOT", k, f"LOT:{k}", "HIGH", f"{k} failed receiving inspection but was used in {b}")
            if L["inspection_status"] == "NOT INSPECTED":
                add("Uninspected lot consumed", "LOT", k, f"LOT:{k}", "MEDIUM", f"{k} has no inspection record but was used in {b}")
    used = inputs.groupby("input_lot_key")["qty_used"].sum()
    for k, q in used.items():
        if k in lot.index and pd.notna(lot.at[k, "qty_received"]) and q > lot.at[k, "qty_received"]:
            add("Consumed more than received", "LOT", k, f"LOT:{k}", "MEDIUM", f"used {q:g} but received {lot.at[k, 'qty_received']:g}")
    has_inputs = set(inputs["batch_id"])
    for b in batches["batch_id"]:
        if b not in has_inputs:
            add("Batch has no input records", "BATCH", b, f"BATCH:{b}", "HIGH", f"{b} has no material consumption recorded")
    fb_with_lot = set(inputs.loc[inputs["input_type"] == "LOT", "batch_id"])
    for _, r in products[products["batch_id"].isna()].iterrows():
        add("Product not linked to a batch", "PRODUCT", r["serial_no"], f"PRODUCT:{r['serial_no']}", "HIGH",
            f"batch reference '{r['batch_ref_raw'] if pd.notna(r['batch_ref_raw']) else 'blank'}' is missing or unknown")
    for _, r in returns[returns["link_status"] != "CONFIRMED"].iterrows():
        add("Return not linked to a product", "RETURN", r["return_id"], f"RETURN:{r['return_id']}",
            "MEDIUM" if r["link_status"] == "BATCH ONLY" else "HIGH",
            f"serial '{r['serial_ref_raw'] if pd.notna(r['serial_ref_raw']) else 'blank'}' - {r['link_status'].lower()}")
    df = pd.DataFrame(v, columns=["check_name", "entity_type", "entity_id", "node_id", "severity", "detail"])
    df.insert(0, "check_id", range(1, len(df) + 1))
    return df


# =========================================================== RUN
def _build(log, say):
    say("1/5 Extract + clean ...")
    suppliers = clean_suppliers(log)
    lots, n_lots_raw = clean_lots(log, suppliers)
    suppliers = add_missing_suppliers(log, suppliers, lots)
    inspections = clean_inspections(log, lots)
    batches = clean_batches(log)
    inputs = clean_batch_inputs(log, lots, batches)
    # a batch used as input to another batch is a sub-assembly (when the file did not say)
    sub = batches["batch_id"].isin(set(inputs["input_batch_id"].dropna())) & ~batches["type_given"]
    batches.loc[sub, "batch_type"] = "SUB-ASSEMBLY"
    batches = batches.drop(columns="type_given")
    line_tests, sensor_stats = clean_line_tests(log)
    products = clean_products(log, batches, line_tests["unit_id"])
    returns = clean_returns(log, products, batches)
    say("2/5 Combine records into lineage graph ...")
    edges = build_edges(inputs, products, returns)
    say("3/5 Validate lineage ...")
    checks = validate(lots, batches, inputs, products, returns)
    dq = log.frame()
    return dict(
        suppliers=suppliers, raw_lots=lots[LOT_COLS],
        receiving_inspections=inspections, production_batches=batches, batch_inputs=inputs,
        finished_products=products, line_tests=line_tests, sensor_stats=sensor_stats,
        customer_returns=returns, lineage_edges=edges, validation_results=checks, dq_issues=dq)


def run_etl(engine=None, verbose=True):
    """Runs the whole pipeline. Never crashes on bad data: problems go to the data-quality log.
    Returns a summary dict (with 'error' set if something could not be done)."""
    say = print if verbose else (lambda *a, **k: None)
    log = DQLog()
    _rows_read.clear()
    try:
        frames = _build(log, say)
    except Exception as e:                       # unexpected data problem: report it, keep the old database
        say(traceback.format_exc())
        return dict(ok=False, error=f"Cleaning step failed: {type(e).__name__}: {e}")
    checks, dq = frames["validation_results"], frames["dq_issues"]
    rows_read = sum(_rows_read.values())
    rows_loaded = sum(len(f) for f in frames.values())
    frames["etl_runs"] = pd.DataFrame([dict(run_id=1, run_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                                            rows_read=rows_read, rows_loaded=rows_loaded, dq_issues=len(dq),
                                            lineage_gaps=int((checks["severity"] == "HIGH").sum()))])
    say("4/5 Load into database ...")
    try:
        engine = engine or db.get_engine()
        db.create_schema(engine, frames)
        db.load_tables(engine, frames)
    except Exception as e:
        say(traceback.format_exc())
        return dict(ok=False, error=f"Saving to the database failed: {str(e).splitlines()[0][:300]}")
    say("5/5 Save cleaned CSV copies to data/processed/ ...")
    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    for name, f in frames.items():
        f.to_csv(config.PROCESSED_DIR / f"{name}.csv", index=False)
    summary = dict(ok=True, rows_read=rows_read, rows_loaded=rows_loaded, dq_issues=len(dq), checks=len(checks),
                   high_gaps=int((checks["severity"] == "HIGH").sum()), edges=len(frames["lineage_edges"]),
                   counts={k: int(len(v)) for k, v in frames.items() if k not in ("etl_runs",)})
    say(f"Done. {summary}")
    return summary
