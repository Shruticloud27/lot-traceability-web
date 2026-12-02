"""Summary measures (with a short plain-English interpretation for each)."""
import re

import pandas as pd

from src import db, lineage


def load_all(engine):
    t = {}
    for name in ["suppliers", "raw_lots", "receiving_inspections", "production_batches", "batch_inputs",
                 "finished_products", "line_tests", "sensor_stats", "customer_returns",
                 "lineage_edges", "validation_results", "dq_issues", "etl_runs"]:
        t[name] = db.query(engine, f"SELECT * FROM {name}")
    for name, cols in {"raw_lots": ["received_date"], "receiving_inspections": ["inspection_date"],
                       "production_batches": ["start_date", "end_date"], "finished_products": ["build_date"],
                       "customer_returns": ["return_date"]}.items():
        for c in cols:
            t[name][c] = pd.to_datetime(t[name][c], errors="coerce")
    lineage.set_sub_batches(t["production_batches"])
    return t


def product_view(t):
    """One row per finished product with its batch, test result and return flag."""
    lt = t["line_tests"][["unit_id", "result"]].rename(columns={"unit_id": "test_unit_id", "result": "line_result"})
    p = t["finished_products"].merge(lt, on="test_unit_id", how="left")
    p["response"] = p["line_result"].map({"PASS": 0, "FAIL": 1})          # 1 = failed the line test
    p = p.merge(t["production_batches"][["batch_id", "line", "start_date"]], on="batch_id", how="left")
    returned = set(t["customer_returns"]["serial_no"].dropna())
    p["returned"] = p["serial_no"].isin(returned).astype(int)
    p["test_result"] = p["response"].map({0: "PASS", 1: "FAIL"}).fillna("NO DATA")
    return p


def is_shipped(p):
    """Shipped units. If the file has no shipping status at all, every product counts as shipped."""
    s = p["ship_status"].fillna("").astype(str).str.lower()
    if not s.str.strip().any():
        return pd.Series(True, index=p.index)
    return s.str.contains("ship|deliver|sold|dispatch|customer|closed")


def kpis(t):
    lots = t["raw_lots"]
    inspected = lots[lots["inspection_status"] != "NOT INSPECTED"]
    acc = inspected["inspection_status"].isin(["PASS", "CONDITIONAL"]).mean()
    p = product_view(t)
    lt = t["line_tests"]
    tested = p["response"].dropna()
    fpy = 1 - tested.mean() if len(tested) else (lt["result"].eq("PASS").sum() / lt["result"].notna().sum()
                                                 if lt["result"].notna().any() else None)
    shipped = p[is_shipped(p)]
    ret_rate = shipped["returned"].mean()
    cov = traceability_coverage(t)
    return dict(lots=len(lots), acceptance=acc, fpy=fpy, products=len(p) if len(tested) else int(lt["result"].notna().sum()), shipped=len(shipped),
                returns=len(t["customer_returns"]), return_rate=ret_rate,
                coverage=cov["fully_traced"].mean() if len(cov) else None,
                dq_issues=len(t["dq_issues"]), high_gaps=int((t["validation_results"]["severity"] == "HIGH").sum()))


REASON_MATERIAL = {"Leak at housing": "Aluminium housing", "Leak at seal": "Rubber seal kit",
                   "No power / PCB fault": "Control PCB", "Noise / vibration": "Ball bearing",
                   "Shaft wear": "Steel shaft bar", "Potting crack": "Resin compound"}


def reason_material(reason, materials):
    """Which material does a return reason point to? Known reasons first, then shared words
    ('Leak at housing' -> 'Aluminium housing')."""
    r = str(reason or "").lower()
    known = {k.lower(): v for k, v in REASON_MATERIAL.items()}.get(r)
    if known in materials:
        return known
    words = set(re.findall(r"[a-z]{4,}", r))
    for m in materials:
        if words & set(re.findall(r"[a-z]{4,}", str(m).lower())):
            return m
    return None


def lot_quality(t, g=None):
    """One row per supplier lot: how its downstream products performed."""
    g = g or lineage.build_graph(t["lineage_edges"])
    p = product_view(t).set_index("serial_no")
    down = lineage.lot_downstream(g)
    rows = []
    for _, L in t["raw_lots"].iterrows():
        prods = [s for s in down.get(L["lot_key"], []) if s in p.index]
        pp = p.loc[prods]
        shipped = pp[is_shipped(pp)]
        rows.append(dict(lot_key=L["lot_key"], supplier_id=L["supplier_id"], material=L["material"],
                         received_date=L["received_date"], inspection_status=L["inspection_status"],
                         products=len(pp), test_fails=int(pp["response"].fillna(0).sum()) if len(pp) else 0,
                         returns=int(shipped["returned"].sum()) if len(shipped) else 0,
                         return_rate=shipped["returned"].mean() if len(shipped) else None))
    lq = pd.DataFrame(rows, columns=["lot_key", "supplier_id", "material", "received_date", "inspection_status",
                                     "products", "test_fails", "returns", "return_rate"])
    avg = lq["return_rate"].mean()
    lq["suspect"] = ((lq["return_rate"] >= 2 * avg) & (lq["returns"] >= 2)).astype(int)
    return lq


def attributed_returns(t, g=None):
    """Link each return to the supplier lot of the material named in the return reason."""
    g = g or lineage.build_graph(t["lineage_edges"])
    lots = t["raw_lots"].set_index("lot_key")
    mats = lineage.all_materials(t)
    out = []
    for _, r in t["customer_returns"].iterrows():
        mat = reason_material(r["reason"], mats)
        node = f"PRODUCT:{r['serial_no']}" if pd.notna(r["serial_no"]) else f"RETURN:{r['return_id']}"
        lot_key = sup = None
        if mat and node in g:
            keys = [a.split(":", 1)[1] for a in lineage.trace_nx(g, node, "backward") if a.startswith("LOT:")]
            keys = [k for k in keys if k in lots.index and lots.at[k, "material"] == mat]
            if keys:
                lot_key = ", ".join(sorted(keys))
                sup = lots.at[keys[0], "supplier_id"]
        out.append(dict(return_id=r["return_id"], serial_no=r["serial_no"], reason=r["reason"],
                        material=mat or "-", suspect_lots=lot_key, supplier_id=sup))
    return pd.DataFrame(out, columns=["return_id", "serial_no", "reason", "material", "suspect_lots", "supplier_id"])


def supplier_scorecard(t, g=None):
    g = g or lineage.build_graph(t["lineage_edges"])
    lots = t["raw_lots"]
    ins = t["receiving_inspections"]
    lq = lot_quality(t, g)
    ar = attributed_returns(t, g)
    rows = []
    for sid, grp in lots.groupby("supplier_id"):
        inspected = grp[grp["inspection_status"] != "NOT INSPECTED"]
        q = lq[lq["supplier_id"] == sid]
        rows.append(dict(
            supplier_id=sid, lots_received=len(grp),
            acceptance_rate=inspected["inspection_status"].isin(["PASS", "CONDITIONAL"]).mean(),
            avg_sample_defect_rate=ins[ins["lot_key"].isin(grp["lot_key"])]["defect_rate"].mean(),
            avg_lot_return_rate=q["return_rate"].mean(),
            suspect_lots=int(q["suspect"].sum()),
            attributed_returns=int((ar["supplier_id"] == sid).sum())))
    sc = pd.DataFrame(rows, columns=["supplier_id", "lots_received", "acceptance_rate", "avg_sample_defect_rate",
                                     "avg_lot_return_rate", "suspect_lots", "attributed_returns"]).merge(t["suppliers"][["supplier_id", "supplier_name", "material"]], on="supplier_id")
    return sc[["supplier_id", "supplier_name", "material", "lots_received", "acceptance_rate",
               "avg_sample_defect_rate", "avg_lot_return_rate", "suspect_lots", "attributed_returns"]]


def traceability_coverage(t):
    """A product is 'fully traced' if it reaches a confirmed supplier lot for every material, with no gaps."""
    edges = t["lineage_edges"]
    g = lineage.build_graph(edges)
    lots = t["raw_lots"].set_index("lot_key")
    bi = t["batch_inputs"]
    bad_batches = set(bi.loc[bi["link_status"].isin(["MISSING", "UNRESOLVED"]), "batch_id"])
    expected = lineage.all_materials(t)
    out = []
    for sn in t["finished_products"]["serial_no"]:
        node = f"PRODUCT:{sn}"
        anc = lineage.trace_nx(g, node, "backward") if node in g else {node}
        lot_keys = [a.split(":", 1)[1] for a in anc if a.startswith("LOT:")]
        mats = set(lots.loc[[k for k in lot_keys if k in lots.index], "material"])
        sub = lineage.sub_edges(edges, anc)
        weak = sub[sub["confidence"] != "CONFIRMED"]
        missing = [m for m in expected if m not in mats]
        gap_batches = [a.split(":", 1)[1] for a in anc if a.split(":", 1)[1] in bad_batches]
        out.append(dict(serial_no=sn, lots_traced=len(lot_keys), materials_traced=len(mats),
                        missing_materials=", ".join(missing), weak_links=len(weak),
                        batches_with_unknown_input=", ".join(sorted(gap_batches)),
                        fully_traced=int(bool(lot_keys) and not missing and weak.empty and not gap_batches)))
    return pd.DataFrame(out, columns=["serial_no", "lots_traced", "materials_traced", "missing_materials", "weak_links",
                                      "batches_with_unknown_input", "fully_traced"])


def _p(v):
    return "-" if v is None or pd.isna(v) else f"{v:.1%}"


def interpret(t, sc, k):
    """The four summary measures with a plain-English interpretation. Works with any uploaded data."""
    out = []
    acc_txt = "No lots have an inspection result yet."
    s = sc.dropna(subset=["acceptance_rate"])
    if k["acceptance"] is not None and pd.notna(k["acceptance"]) and len(s):
        w = s.sort_values("acceptance_rate").iloc[0]
        acc_txt = (f"{k['acceptance']:.0%} of inspected lots were accepted. {w['supplier_name']} "
                   f"({str(w['material'] or 'its material').lower()}) has the lowest acceptance at {w['acceptance_rate']:.0%}, "
                   f"so its lots need tighter incoming checks.")
    out.append(("Receiving acceptance rate", _p(k["acceptance"]), acc_txt))
    p = product_view(t)
    by_line = p.dropna(subset=["response", "line"]).groupby("line")["response"].mean().sort_values()
    fpy_txt = "No line test results are linked to products yet."
    if k["fpy"] is not None and pd.notna(k["fpy"]):
        fpy_txt = f"{k['fpy']:.1%} of units passed the end-of-line test first time."
        if len(by_line) >= 2:
            fpy_txt += (f" Line {by_line.index[-1]} has the higher failure rate ({by_line.iloc[-1]:.1%}) "
                        f"vs {by_line.index[0]} ({by_line.iloc[0]:.1%}).")
        elif len(by_line) == 1:
            fpy_txt += f" All tested units come from line {by_line.index[0]}."
    out.append(("First-pass yield (line test)", _p(k["fpy"]), fpy_txt))
    ret_txt = f"{k['returns']} returns against {k['shipped']} shipped units."
    if len(sc) and sc["attributed_returns"].max() > 0:
        w = sc.sort_values("attributed_returns", ascending=False).iloc[0]
        ret_txt += (f" Tracing each return back to the lot of the failed material puts {w['supplier_name']} on top with "
                    f"{w['attributed_returns']} returns ({w['suspect_lots']} suspect lots), so that is where root-cause work should start.")
    out.append(("Customer return rate", _p(k["return_rate"]), ret_txt))
    n_mat = len(lineage.all_materials(t))
    out.append(("Traceability coverage", _p(k["coverage"]),
                f"{_p(k['coverage'])} of products trace back to a confirmed supplier lot for all {n_mat} materials. "
                f"The rest have a missing, unknown or re-used lot ID somewhere in their history."))
    return out
