"""Builds a trace (evidence + gaps) for one lot / batch / product / return, and exports it as an HTML report."""
from datetime import datetime
import html

import pandas as pd

from src import lineage


def build_trace(engine, t, start, direction="both"):
    nodes = lineage.trace_sql(engine, start, direction)            # recursive CTE in the database
    g = lineage.build_graph(t["lineage_edges"])
    nx_nodes = lineage.trace_nx(g, start, direction)                # NetworkX cross-check
    edges = lineage.sub_edges(t["lineage_edges"], nodes["node"])
    ids = {k: nodes.loc[nodes["type"].isin(v), "id"].tolist() for k, v in
           {"lot": ["LOT"], "batch": ["SUB-ASSEMBLY", "FINAL BATCH"], "product": ["PRODUCT"], "return": ["RETURN"]}.items()}

    lots = t["raw_lots"][t["raw_lots"]["lot_key"].isin(ids["lot"])].merge(
        t["suppliers"][["supplier_id", "supplier_name"]], on="supplier_id", how="left")
    insp = t["receiving_inspections"][t["receiving_inspections"]["lot_key"].isin(ids["lot"])]
    batches = t["production_batches"][t["production_batches"]["batch_id"].isin(ids["batch"])]
    inputs = t["batch_inputs"][t["batch_inputs"]["batch_id"].isin(ids["batch"])]
    lt = t["line_tests"].rename(columns={"unit_id": "test_unit_id", "result": "test_result"})
    prods = t["finished_products"][t["finished_products"]["serial_no"].isin(ids["product"])].merge(
        lt[["test_unit_id", "test_result", "test_time", "sensors_measured"]], on="test_unit_id", how="left")
    prods["test_result"] = prods["test_result"].fillna("NO DATA")
    rets = t["customer_returns"][t["customer_returns"]["return_id"].isin(ids["return"])]
    # line test evidence for the units in this trace that failed
    stations = prods.loc[prods["test_result"] == "FAIL", ["serial_no", "test_unit_id", "test_time", "test_result", "sensors_measured"]]

    # ---------------------------------------------------------------- gaps
    gaps = []
    v = t["validation_results"]
    hit = v[v["node_id"].isin(nodes["node"]) | v["entity_id"].isin(nodes["id"])]
    for r in hit.drop_duplicates(["check_name", "entity_id", "detail"]).itertuples():
        gaps.append(dict(severity=r.severity, gap=r.check_name, where=r.entity_id, evidence=r.detail))
    for r in edges[edges["confidence"] != "CONFIRMED"].itertuples():
        if r.confidence in ("RECOVERED",):
            sev, msg = "LOW", "lot ID was blank, link rebuilt from the GRN number"
        else:
            sev, msg = "MEDIUM", "link based on date rule, not a confirmed ID"
        gaps.append(dict(severity=sev, gap=f"{r.confidence.title()} link", where=f"{r.parent_node} -> {r.child_node}", evidence=msg))
    start_type = lineage.node_type(start)
    if start_type in ("PRODUCT", "FINAL BATCH", "RETURN") and direction in ("backward", "both"):
        expected = lineage.all_materials(t)
        found = set(lots["material"])
        for m in expected:
            if m not in found:
                gaps.append(dict(severity="HIGH", gap="No supplier lot traced", where=m,
                                 evidence=f"no {m} lot can be linked to {start.split(':', 1)[1]}"))
    if start not in set(t["lineage_edges"]["parent_node"]) | set(t["lineage_edges"]["child_node"]):
        gaps.append(dict(severity="HIGH", gap="Not in lineage graph", where=start,
                         evidence="no input or output links exist for this record"))
    gaps = pd.DataFrame(gaps, columns=["severity", "gap", "where", "evidence"])
    order = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
    gaps = gaps.sort_values("severity", key=lambda s: s.map(order)).reset_index(drop=True)

    if (gaps["severity"] == "HIGH").any():
        verdict = "GAPS FOUND"
    elif len(gaps):
        verdict = "COMPLETE WITH WARNINGS"
    else:
        verdict = "COMPLETE"
    return dict(start=start, direction=direction, nodes=nodes, edges=edges, lots=lots, inspections=insp,
                batches=batches, inputs=inputs, products=prods, returns=rets, stations=stations, gaps=gaps,
                verdict=verdict, sql_matches_networkx=set(nodes["node"]) == nx_nodes)


# ====================================================================== HTML export
def _table(df, cols=None, max_rows=200):
    if df is None or df.empty:
        return "<p class='muted'>No records.</p>"
    d = df[cols] if cols else df
    d = d.head(max_rows).copy()
    for c in d.columns:
        if pd.api.types.is_datetime64_any_dtype(d[c]):
            d[c] = d[c].dt.strftime("%Y-%m-%d")
    return d.to_html(index=False, border=0, classes="t", na_rep="-", float_format=lambda x: f"{x:,.3g}")


def to_html(tr):
    color = {"COMPLETE": "#1b7f4b", "COMPLETE WITH WARNINGS": "#b7791f", "GAPS FOUND": "#c0392b"}[tr["verdict"]]
    counts = tr["nodes"]["type"].value_counts().to_dict()
    summary = " &middot; ".join(f"{v} {k.lower()}" for k, v in counts.items())
    fails = int((tr["products"]["test_result"] == "FAIL").sum())
    parts = [f"""<!doctype html><html><head><meta charset='utf-8'>
<title>Trace report {html.escape(tr['start'])}</title>
<style>
body{{font-family:Segoe UI,Arial,sans-serif;margin:32px;color:#1d2433}}
h1{{margin:0 0 4px;font-size:24px}} h2{{margin-top:28px;font-size:17px;border-bottom:2px solid #e3e8f0;padding-bottom:4px}}
.badge{{display:inline-block;padding:6px 12px;border-radius:6px;color:#fff;background:{color};font-weight:600}}
.muted{{color:#667}} table.t{{border-collapse:collapse;width:100%;font-size:12px}}
table.t th{{background:#1f3b5c;color:#fff;text-align:left;padding:5px 6px}} table.t td{{border-bottom:1px solid #e3e8f0;padding:4px 6px}}
.grid{{display:flex;gap:12px;flex-wrap:wrap}} .card{{border:1px solid #e3e8f0;border-radius:8px;padding:10px 14px;min-width:120px}}
.card b{{font-size:20px;display:block}}
</style></head><body>
<h1>Lot Trace Report: {html.escape(tr['start'].split(':', 1)[1])}</h1>
<p class='muted'>Record type: {lineage.node_type(tr['start'])} &middot; Direction: {tr['direction']} &middot;
Generated {datetime.now():%Y-%m-%d %H:%M}</p>
<p><span class='badge'>{tr['verdict']}</span></p>
<div class='grid'>
<div class='card'><b>{len(tr['nodes'])}</b>linked records</div>
<div class='card'><b>{len(tr['lots'])}</b>supplier lots</div>
<div class='card'><b>{len(tr['batches'])}</b>batches</div>
<div class='card'><b>{len(tr['products'])}</b>products</div>
<div class='card'><b>{fails}</b>failed line test</div>
<div class='card'><b>{len(tr['returns'])}</b>customer returns</div>
<div class='card'><b>{len(tr['gaps'])}</b>gaps / warnings</div>
</div>
<p class='muted'>Trace contains: {summary}. Lineage computed with a recursive SQL query and checked with a NetworkX graph
({'results match' if tr['sql_matches_networkx'] else 'results differ'}).</p>
<h2>1. Gaps and warnings</h2>{_table(tr['gaps'])}
<h2>2. Lineage links (input &rarr; output)</h2>{_table(tr['edges'], ['parent_node', 'child_node', 'edge_type', 'qty', 'confidence'])}
<h2>3. Evidence: supplier lots</h2>{_table(tr['lots'], ['lot_key', 'supplier_name', 'material', 'received_date', 'qty_received', 'uom', 'grn_no', 'inspection_status'])}
<h2>4. Evidence: receiving inspections</h2>{_table(tr['inspections'], ['inspection_id', 'lot_key', 'inspection_date', 'sample_size', 'defects_found', 'defect_type', 'result', 'inspector'])}
<h2>5. Evidence: production batches</h2>{_table(tr['batches'], ['batch_id', 'batch_type', 'product_family', 'line', 'start_date', 'end_date', 'planned_qty'])}
<h2>6. Evidence: batch input records</h2>{_table(tr['inputs'], ['batch_id', 'input_type', 'input_lot_key', 'input_batch_id', 'raw_input_ref', 'grn_no', 'qty_used', 'link_status'])}
<h2>7. Evidence: finished products and line test</h2>{_table(tr['products'], ['serial_no', 'batch_id', 'test_unit_id', 'test_time', 'test_result', 'ship_status', 'customer'])}
<h2>8. Evidence: units that failed the line test</h2>{_table(tr['stations'], ['serial_no', 'test_unit_id', 'test_time', 'sensors_measured'])}
<h2>9. Evidence: customer returns</h2>{_table(tr['returns'], ['return_id', 'serial_no', 'batch_id', 'customer', 'return_date', 'reason', 'disposition', 'failure_confirmed', 'link_status'])}
</body></html>"""]
    return "".join(parts)
