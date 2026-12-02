"""
LotTrace API (FastAPI). Serves JSON for the HTML/CSS/JS website in web/ and also serves the website itself.

Run from the project folder:   python -m uvicorn api.main:app --reload
Then open:                     http://127.0.0.1:8000
API docs:                      http://127.0.0.1:8000/docs
"""
import json
import math
import re
import shutil
import threading
from datetime import datetime
from pathlib import Path

import pandas as pd
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from src import config, db, intake, lineage, metrics, report
from src.etl import run_etl

WEB_DIR = Path(__file__).resolve().parents[1] / "web"

app = FastAPI(title="LotTrace API", description="Manufacturing supplier lot traceability", version="1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

# ------------------------------------------------------------------ data cache
_state = {"engine": None, "tables": None, "graph": None}
_lock = threading.Lock()


def engine():
    if _state["engine"] is None:
        e = db.get_engine()
        if not db.has_data(e):
            run_etl(e, verbose=False)          # first start: build the database automatically
        _state["engine"] = e
    return _state["engine"]


def tables():
    with _lock:
        if _state["tables"] is None:
            _state["tables"] = metrics.load_all(engine())
            _state["graph"] = lineage.build_graph(_state["tables"]["lineage_edges"])
    return _state["tables"]


def graph():
    tables()
    return _state["graph"]


_cache = {}


def cached(fn):
    """Remember the answer of a heavy endpoint until the next ETL run."""
    import functools

    @functools.wraps(fn)
    def wrapper():
        if fn.__name__ not in _cache:
            _cache[fn.__name__] = fn()
        return _cache[fn.__name__]
    return wrapper


def records(df, limit=None):
    """DataFrame -> list of dicts that JSON can handle (NaN -> null, dates -> YYYY-MM-DD)."""
    if df is None:
        return []
    d = df.head(limit) if limit else df
    d = d.copy()
    for c in d.columns:
        if pd.api.types.is_datetime64_any_dtype(d[c]):
            d[c] = d[c].dt.strftime("%Y-%m-%d")
    return json.loads(d.to_json(orient="records"))


def clean_num(v):
    """numbers for JSON: NaN / None -> null."""
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return v
    return None if math.isnan(f) else f


# ------------------------------------------------------------------ endpoints
@app.get("/api/health")
def health():
    return {"status": "ok", "database": "Supabase PostgreSQL" if config.DB_MODE == "supabase" else "SQLite (local)"}


@app.get("/api/overview")
@cached
def overview():
    t = tables()
    k = metrics.kpis(t)
    sc = metrics.supplier_scorecard(t, graph())
    p = metrics.product_view(t)
    p = p.dropna(subset=["response", "build_date"])
    p["week"] = p["build_date"].dt.to_period("W").dt.start_time
    wk = p.groupby("week").agg(units=("serial_no", "size"), fails=("response", "sum")).reset_index()
    wk["yield"] = (1 - wk["fails"] / wk["units"]).round(4)
    r = t["customer_returns"].copy()
    r["month"] = r["return_date"].dt.to_period("M").astype(str)
    rm = r.groupby(["month", "reason"]).size().reset_index(name="returns")
    run = t["etl_runs"].iloc[0] if len(t["etl_runs"]) else {"run_at": "-", "rows_read": 0, "rows_loaded": 0}
    return {
        "kpis": {key: clean_num(v) for key, v in k.items()},
        "suppliers": int(len(t["suppliers"])),
        "measures": [dict(name=n, value=v, text=x) for n, v, x in metrics.interpret(t, sc, k)],
        "scorecard": records(sc),
        "weekly_yield": records(wk),
        "returns_by_month": records(rm),
        "etl": {"run_at": run["run_at"], "rows_read": int(run["rows_read"]), "rows_loaded": int(run["rows_loaded"])},
    }


@app.get("/api/ids")
def ids():
    t = tables()
    b = t["production_batches"]
    e = t["lineage_edges"]
    used = e[e["edge_type"] == "LOT_TO_BATCH"]["parent_node"].str.split(":", n=1).str[1].value_counts()
    v = t["validation_results"]
    rejected = v.loc[v["check_name"] == "Rejected lot consumed", "entity_id"]
    r = t["customer_returns"]
    linked = r.loc[r["link_status"] == "CONFIRMED", "return_id"]
    defaults = {"LOT": rejected.iloc[0] if len(rejected) else (used.index[0] if len(used) else None),
                "RETURN": "RMA-0003" if "RMA-0003" in set(linked) else (linked.iloc[0] if len(linked) else None)}
    return {
        "defaults": {k: v for k, v in defaults.items() if v},
        "LOT": sorted(t["raw_lots"]["lot_key"]),
        "SUB-ASSEMBLY": sorted(b.loc[b["batch_type"] == "SUB-ASSEMBLY", "batch_id"]),
        "FINAL BATCH": sorted(b.loc[b["batch_type"] != "SUB-ASSEMBLY", "batch_id"]),
        "PRODUCT": sorted(t["finished_products"]["serial_no"]),
        "RETURN": sorted(t["customer_returns"]["return_id"]),
    }


def _trace(kind, ident, direction):
    if direction not in ("both", "backward", "forward"):
        raise HTTPException(400, "direction must be both, backward or forward")
    return report.build_trace(engine(), tables(), lineage.make_node(kind, ident), direction)


@app.get("/api/trace")
def trace(kind: str = Query(..., description="LOT, SUB-ASSEMBLY, FINAL BATCH, PRODUCT or RETURN"),
          id: str = Query(...), direction: str = "both"):
    t = tables()
    tr = _trace(kind, id, direction)
    failed_lots = set(t["raw_lots"].loc[t["raw_lots"]["inspection_status"] == "FAIL", "lot_key"])
    failed_units = set(tr["products"].loc[tr["products"]["test_result"] == "FAIL", "serial_no"])
    nodes = tr["nodes"].copy()
    nodes["flag"] = nodes["id"].map(lambda i: "bad" if i in failed_lots or i in failed_units else "")
    return {
        "start": tr["start"], "verdict": tr["verdict"], "sql_matches_networkx": tr["sql_matches_networkx"],
        "nodes": records(nodes), "edges": records(tr["edges"]), "gaps": records(tr["gaps"]),
        "lots": records(tr["lots"]), "inspections": records(tr["inspections"]), "batches": records(tr["batches"]),
        "inputs": records(tr["inputs"]), "products": records(tr["products"]), "stations": records(tr["stations"]),
        "returns": records(tr["returns"]),
        "sql": lineage.BACKWARD_SQL if direction == "backward" else lineage.FORWARD_SQL,
    }


@app.get("/api/trace/report", response_class=HTMLResponse)
def trace_report(kind: str, id: str, direction: str = "both"):
    html = report.to_html(_trace(kind, id, direction))
    return HTMLResponse(html, headers={"Content-Disposition": f'attachment; filename="trace_{id}.html"'})


@app.get("/api/trace/csv", response_class=PlainTextResponse)
def trace_csv(kind: str, id: str, direction: str = "both"):
    csv = _trace(kind, id, direction)["nodes"].to_csv(index=False)
    return PlainTextResponse(csv, headers={"Content-Disposition": f'attachment; filename="trace_{id}.csv"'})


@app.get("/api/inspections-returns")
@cached
def inspections_returns():
    t = tables()
    lots = t["raw_lots"].merge(t["suppliers"][["supplier_id", "supplier_name"]], on="supplier_id", how="left")
    ins = t["receiving_inspections"]
    status = lots.groupby(["supplier_name", "inspection_status"]).size().reset_index(name="lots")
    defects = ins[ins["defect_type"].notna()].groupby("defect_type")["defects_found"].sum().reset_index()
    ret = t["customer_returns"]
    reasons = ret.groupby("reason").size().reset_index(name="returns").sort_values("returns", ascending=False)
    ar = metrics.attributed_returns(t, graph()).merge(t["suppliers"][["supplier_id", "supplier_name"]], on="supplier_id", how="left")
    ar["supplier_name"] = ar["supplier_name"].fillna("Not attributable")
    by_sup = ar.groupby("supplier_name").size().reset_index(name="returns").sort_values("returns", ascending=False)
    lq = metrics.lot_quality(t, graph())
    suspect = lq[lq["suspect"] == 1].drop(columns="suspect").sort_values("return_rate", ascending=False)
    disp = ret.groupby(["disposition", "failure_confirmed"]).size().reset_index(name="returns")
    return {"status": records(status), "defects": records(defects.sort_values("defects_found", ascending=False)),
            "reasons": records(reasons), "returns_by_supplier": records(by_sup), "suspect_lots": records(suspect),
            "dispositions": records(disp), "attributed": records(ar)}


@app.get("/api/line-tests")
@cached
def line_tests():
    t = tables()
    lt, st = t["line_tests"], t["sensor_stats"]
    tested = lt[lt["result"].notna()]
    failed = int((tested["result"] == "FAIL").sum())
    top = st.dropna(subset=["effect_size"]).head(10)
    p = metrics.product_view(t).dropna(subset=["response"])
    bt = p.groupby("batch_id").agg(units=("serial_no", "size"), fails=("response", "sum")).reset_index()
    bt["fail_rate"] = bt["fails"] / bt["units"]
    return {"units": int(len(tested)), "failed": failed, "sensors": int(len(st)),
            "avg_missing": clean_num(round(float(lt["missing_pct"].mean()), 1)) if len(lt) else None,
            "linked": int(len(p)), "top_sensors": records(top), "batch_fail": records(bt.sort_values("batch_id")),
            "units_table": records(tested.sort_values("test_time"), 500)}


@app.get("/api/lot/{lot_key}")
def lot_records(lot_key: str):
    t = tables()
    L = t["raw_lots"][t["raw_lots"]["lot_key"] == lot_key]
    if L.empty:
        raise HTTPException(404, f"{lot_key} not found")
    L = L.merge(t["suppliers"][["supplier_id", "supplier_name"]], on="supplier_id", how="left")
    r = L.iloc[0]
    dq = t["dq_issues"]
    lot_no = lot_key.split("-R")[0]
    notes = dq[dq["action_taken"].str.contains(lot_no, regex=False) | (dq["row_ref"] == r["grn_no"])]
    return {"lot": records(L)[0],
            "inspections": records(t["receiving_inspections"][t["receiving_inspections"]["lot_key"] == lot_key]),
            "consumed_by": records(t["batch_inputs"][t["batch_inputs"]["input_lot_key"] == lot_key]),
            "dq_notes": records(notes)}


TABLES = ["suppliers", "raw_lots", "receiving_inspections", "production_batches", "batch_inputs", "finished_products",
          "line_tests", "sensor_stats", "customer_returns", "lineage_edges", "validation_results", "dq_issues"]


@app.get("/api/table/{name}")
def table(name: str, q: str = "", limit: int = 500):
    if name not in TABLES:
        raise HTTPException(404, "unknown table")
    df = tables()[name]
    if q:
        df = df[df.astype(str).apply(lambda col: col.str.contains(q, case=False, regex=False)).any(axis=1)]
    return {"name": name, "total": int(len(df)), "rows": records(df, limit)}


@app.get("/api/table/{name}/csv", response_class=PlainTextResponse)
def table_csv(name: str):
    if name not in TABLES:
        raise HTTPException(404, "unknown table")
    return PlainTextResponse(tables()[name].to_csv(index=False),
                             headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})


@app.get("/api/data-quality")
@cached
def data_quality():
    t = tables()
    dq, v = t["dq_issues"], t["validation_results"]
    cov = metrics.traceability_coverage(t)
    bi = t["batch_inputs"]
    lot_types = ["lot_id_format", "reused_lot_id", "missing_lot_id", "unknown_lot_id", "ambiguous_lot_id"]
    return {
        "issues": int(len(dq)), "high": int((dq["severity"] == "HIGH").sum()),
        "checks": int(len(v)), "checks_high": int((v["severity"] == "HIGH").sum()),
        "coverage": float(cov["fully_traced"].mean()), "traced": int(cov["fully_traced"].sum()), "products": int(len(cov)),
        "by_type": records(dq.groupby(["issue_type", "severity"]).size().reset_index(name="count").sort_values("count", ascending=False)),
        "by_file": records(dq.groupby("source_file").size().reset_index(name="count").sort_values("count", ascending=False)),
        "lot_problems": {k: int((dq["issue_type"] == k).sum()) for k in lot_types},
        "link_status": records(bi[bi["input_type"] == "LOT"].groupby("link_status").size().reset_index(name="links")),
        "validation": records(v), "log": records(dq),
    }


SAVED_QUERIES = {
    "Lots consumed per batch (many-to-many link table)": """SELECT b.batch_id, b.batch_type, COUNT(i.input_lot_key) AS lots_used,
       SUM(CASE WHEN i.link_status <> 'CONFIRMED' THEN 1 ELSE 0 END) AS weak_links
FROM production_batches b
LEFT JOIN batch_inputs i ON i.batch_id = b.batch_id AND i.input_type = 'LOT'
GROUP BY b.batch_id, b.batch_type
ORDER BY weak_links DESC, b.batch_id""",
    "Supplier acceptance rate": """SELECT s.supplier_name, COUNT(*) AS lots,
       ROUND(100.0 * SUM(CASE WHEN l.inspection_status IN ('PASS','CONDITIONAL') THEN 1 ELSE 0 END)
             / SUM(CASE WHEN l.inspection_status <> 'NOT INSPECTED' THEN 1 ELSE 0 END), 1) AS acceptance_pct
FROM raw_lots l JOIN suppliers s ON s.supplier_id = l.supplier_id
GROUP BY s.supplier_name
ORDER BY acceptance_pct""",
    "Backward trace of a return (recursive CTE)": """WITH RECURSIVE up(node, depth) AS (
    SELECT CAST('RETURN:RMA-0003' AS VARCHAR(200)), 0
    UNION ALL
    SELECT e.parent_node, u.depth + 1
    FROM lineage_edges e JOIN up u ON e.child_node = u.node
    WHERE u.depth < 10
)
SELECT DISTINCT node, depth FROM up ORDER BY depth""",
    "Products per final batch with test failures and returns": """SELECT p.batch_id, COUNT(*) AS units,
       SUM(CASE WHEN lt.result = 'FAIL' THEN 1 ELSE 0 END) AS failed_test,
       COUNT(r.return_id) AS returns
FROM finished_products p
JOIN line_tests lt ON lt.unit_id = p.test_unit_id
LEFT JOIN customer_returns r ON r.serial_no = p.serial_no
GROUP BY p.batch_id
ORDER BY returns DESC""",
    "Sensors that best separate failed units": """SELECT sensor, units_measured, mean_pass, mean_fail, effect_size
FROM sensor_stats
WHERE effect_size IS NOT NULL
ORDER BY effect_size DESC
LIMIT 15""",
    "Rejected or uninspected lots that were consumed": """SELECT i.batch_id, l.lot_key, l.inspection_status, l.supplier_id
FROM batch_inputs i JOIN raw_lots l ON l.lot_key = i.input_lot_key
WHERE l.inspection_status IN ('FAIL', 'NOT INSPECTED')""",
    "Data-quality issues by type": """SELECT issue_type, severity, COUNT(*) AS issues
FROM dq_issues GROUP BY issue_type, severity ORDER BY issues DESC""",
}


@app.get("/api/sql/saved")
def saved_queries():
    return SAVED_QUERIES


class SqlIn(BaseModel):
    sql: str


@app.post("/api/sql")
def run_sql(body: SqlIn):
    sql = body.sql.strip().rstrip(";")
    if not re.match(r"^\s*(SELECT|WITH)\b", sql, re.I) or \
            re.search(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|TRUNCATE|GRANT)\b", sql, re.I) or ";" in sql:
        raise HTTPException(400, "Only one read-only SELECT / WITH query is allowed.")
    try:
        df = db.query(engine(), sql)
    except Exception as e:
        raise HTTPException(400, f"Query failed: {str(e).splitlines()[0]}")
    return {"total": int(len(df)), "columns": list(df.columns), "rows": records(df, 1000)}


def _reset_cache():
    with _lock:
        _state["tables"] = None
        _cache.clear()


def _etl():
    summary = run_etl(engine(), verbose=False)
    if summary.get("ok"):
        _reset_cache()
    return summary


@app.post("/api/etl")
def rerun_etl():
    summary = _etl()
    if not summary.get("ok"):
        raise HTTPException(422, summary.get("error", "ETL failed"))
    return summary


# ------------------------------------------------------------------ data management (upload your own CSV files)
ORIGINAL_DIR = config.RAW_DIR / "_original"     # the files that came with the project (for "Restore")
BACKUP_DIR = config.RAW_DIR / "_backup"         # the file that was there just before the last upload (for "Undo")


def _file_info(name):
    spec = intake.DATASETS[name]
    path = config.RAW_DIR / spec["file"]
    info = dict(dataset=name, label=spec["label"], file=spec["file"], required=spec["required"],
                optional=[c for c in spec["columns"] if c not in spec["required"]],
                synonyms={c: syn[:6] for c, syn in spec["columns"].items()},
                exists=path.exists(), rows=0, columns=0, modified=None,
                uploaded=(ORIGINAL_DIR / spec["file"]).exists(),
                can_undo=(BACKUP_DIR / spec["file"]).exists())
    if path.exists():
        try:
            df = intake.read_any_csv(path)
            info.update(rows=int(len(df)), columns=int(df.shape[1]))
        except Exception as e:
            info["error"] = str(e)[:200]
        info["modified"] = datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
    return info


@app.get("/api/datasets")
def datasets():
    return {"datasets": [_file_info(n) for n in intake.DATASETS], "database": health()["database"]}


@app.post("/api/upload")
async def upload(file: UploadFile = File(...), dataset: str = Form("auto"), mapping: str = Form("{}"),
                 run: bool = Form(True)):
    """
    Upload one CSV / Excel file. Steps: read -> detect data type -> match columns -> save to data/raw -> run the ETL.
    Returns what was matched, what was missing or ignored, and the ETL result. Never changes anything if a check fails.
    """
    raw = await file.read()
    if not raw.strip():
        raise HTTPException(400, "The file is empty.")
    try:
        df = intake.read_any_csv(raw, file.filename)
    except Exception as e:
        raise HTTPException(400, f"Could not read the file as CSV or Excel: {str(e).splitlines()[0][:200]}")
    if df.empty or df.shape[1] == 0:
        raise HTTPException(400, "The file has no data rows.")
    try:
        manual = json.loads(mapping or "{}")
    except ValueError:
        manual = {}
    detected = dataset == "auto"
    if detected:
        dataset = intake.guess_dataset(df)
    if dataset not in intake.DATASETS:
        need = "; ".join(f"{v['label']}: {', '.join(v['required'])}" for v in intake.DATASETS.values())
        return {"ok": False, "stage": "detect", "columns": list(map(str, df.columns))[:300], "rows": int(len(df)),
                "message": "Could not tell which data type this file is. Choose the data type in the list and upload again. "
                           f"Columns each type needs: {need}."}
    _, rep = intake.map_columns(dataset, df, manual)
    spec = intake.DATASETS[dataset]
    result = {"dataset": dataset, "label": spec["label"], "detected": detected, "file_name": file.filename,
              "rows": int(len(df)), "columns": list(map(str, df.columns))[:300],
              "mapped": rep["mapped"], "missing_required": rep["missing_required"],
              "missing_optional": rep["missing_optional"],
              "extra": rep["extra"][:50], "extra_count": len(rep["extra"]),
              "extra_note": "kept as sensor readings" if dataset == "line_tests" else "not needed, ignored",
              "preview": json.loads(df.head(5).iloc[:, :12].to_json(orient="records"))}
    if rep["missing_required"]:
        return {**result, "ok": False, "stage": "columns",
                "message": f"Required column(s) not found: {', '.join(rep['missing_required'])}. "
                           "Pick the matching column from your file below, then upload again."}
    # save: keep the project's original file once, and the previous file for undo
    target = config.RAW_DIR / spec["file"]
    ORIGINAL_DIR.mkdir(parents=True, exist_ok=True)
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if not (ORIGINAL_DIR / spec["file"]).exists():
            shutil.copy2(target, ORIGINAL_DIR / spec["file"])
        shutil.copy2(target, BACKUP_DIR / spec["file"])
    std, _ = intake.standardize(dataset, df, manual)
    std.to_csv(target, index=False)            # saved with the standard column names
    result.update(ok=True, stage="saved", message=f"Saved as data/raw/{spec['file']} ({len(std)} rows).")
    if run:
        summary = _etl()
        result["etl"] = summary
        if not summary.get("ok"):
            result.update(ok=False, stage="etl", message=summary.get("error"))
    return result


class RestoreIn(BaseModel):
    dataset: str = "all"          # a dataset name, or "all"
    mode: str = "original"        # "original" = files that came with the project, "undo" = file before the last upload


@app.post("/api/restore")
def restore(body: RestoreIn):
    names = list(intake.DATASETS) if body.dataset == "all" else [body.dataset]
    src_dir = ORIGINAL_DIR if body.mode == "original" else BACKUP_DIR
    done = []
    for n in names:
        if n not in intake.DATASETS:
            raise HTTPException(404, f"unknown dataset {n}")
        f = intake.DATASETS[n]["file"]
        if (src_dir / f).exists():
            shutil.copy2(src_dir / f, config.RAW_DIR / f)
            (src_dir / f).unlink()
            if body.mode == "original" and (BACKUP_DIR / f).exists():
                (BACKUP_DIR / f).unlink()
            done.append(f)
    if not done:
        return {"ok": True, "restored": [], "message": "Nothing to restore: the files are already the original ones."}
    summary = _etl()
    return {"ok": bool(summary.get("ok")), "restored": done, "etl": summary,
            "message": f"Restored {', '.join(done)} and rebuilt the database."}


@app.get("/api/template/{name}", response_class=PlainTextResponse)
def template(name: str):
    """An empty CSV with the standard column names (helps users prepare their own file)."""
    if name not in intake.DATASETS:
        raise HTTPException(404, "unknown dataset")
    return PlainTextResponse(",".join(intake.DATASETS[name]["columns"]) + "\n",
                             headers={"Content-Disposition": f'attachment; filename="{intake.DATASETS[name]["file"]}"'})


# ------------------------------------------------------------------ website
app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
