"""
Lot lineage tracing.

Two ways, giving the same answer:
  1. SQL recursive CTE  (runs inside the database - PostgreSQL or SQLite)
  2. NetworkX directed graph (in Python, also used to draw the trace)

Node IDs look like  LOT:LOT-0042 , BATCH:SA-2003 , BATCH:FB-1010 , PRODUCT:SN-260015 , RETURN:RMA-0004
Edge direction is always  input -> output  (supplier lot ... -> customer return).
"""
import networkx as nx
import pandas as pd

from src import db

TRACE_SQL = """
WITH RECURSIVE walk(node, depth, path) AS (
    SELECT CAST(:start AS VARCHAR(200)), 0, CAST('|' || :start || '|' AS VARCHAR(4000))
    UNION ALL
    SELECT e.{nxt}, w.depth + 1, CAST(w.path || e.{nxt} || '|' AS VARCHAR(4000))
    FROM lineage_edges e
    JOIN walk w ON e.{cur} = w.node
    WHERE w.depth < 12
      AND w.path NOT LIKE ('%|' || e.{nxt} || '|%')
)
SELECT node, MIN(depth) AS depth
FROM walk
GROUP BY node
ORDER BY MIN(depth), node
"""

FORWARD_SQL = TRACE_SQL.format(cur="parent_node", nxt="child_node")   # where did this lot go?
BACKWARD_SQL = TRACE_SQL.format(cur="child_node", nxt="parent_node")  # where did this come from?

# filled from the data (production_batches.batch_type) every time tables are loaded
SUB_BATCHES = set()


def set_sub_batches(batches):
    SUB_BATCHES.clear()
    SUB_BATCHES.update(batches.loc[batches["batch_type"] == "SUB-ASSEMBLY", "batch_id"])


def all_materials(t):
    """Materials a product is expected to trace back to = every material received as a supplier lot."""
    return sorted(set(t["raw_lots"]["material"].dropna()))


def node_type(node):
    kind, ident = node.split(":", 1)
    if kind == "BATCH":
        return "SUB-ASSEMBLY" if ident in SUB_BATCHES or (not SUB_BATCHES and ident.startswith("SA")) else "FINAL BATCH"
    return kind


def make_node(kind, ident):
    kind = {"SUB-ASSEMBLY": "BATCH", "FINAL BATCH": "BATCH"}.get(kind, kind)
    return f"{kind}:{ident}"


def trace_sql(engine, start, direction="both"):
    """Recursive CTE trace. direction = 'backward', 'forward' or 'both'."""
    parts = []
    if direction in ("backward", "both"):
        b = db.query(engine, BACKWARD_SQL, {"start": start})
        b["direction"] = "backward"
        b["depth"] = -b["depth"]
        parts.append(b)
    if direction in ("forward", "both"):
        f = db.query(engine, FORWARD_SQL, {"start": start})
        f["direction"] = "forward"
        parts.append(f)
    out = pd.concat(parts, ignore_index=True)
    out.loc[out["node"] == start, "direction"] = "start"
    out = out.drop_duplicates("node")
    out["type"] = out["node"].map(node_type)
    out["id"] = out["node"].str.split(":", n=1).str[1]
    return out.sort_values(["depth", "node"]).reset_index(drop=True)


def build_graph(edges: pd.DataFrame) -> nx.DiGraph:
    g = nx.DiGraph()
    for r in edges.itertuples():
        g.add_edge(r.parent_node, r.child_node, edge_type=r.edge_type, qty=r.qty, confidence=r.confidence)
    return g


def trace_nx(g, start, direction="both"):
    if start not in g:
        return {start}
    nodes = {start}
    if direction in ("backward", "both"):
        nodes |= nx.ancestors(g, start)
    if direction in ("forward", "both"):
        nodes |= nx.descendants(g, start)
    return nodes


def sub_edges(edges, nodes):
    s = set(nodes)
    return edges[edges["parent_node"].isin(s) & edges["child_node"].isin(s)].copy()


def lot_downstream(g):
    """For every supplier lot: the set of finished products it ended up in."""
    out = {}
    for n in g.nodes:
        if n.startswith("LOT:"):
            out[n.split(":", 1)[1]] = [d.split(":", 1)[1] for d in nx.descendants(g, n) if d.startswith("PRODUCT:")]
    return out
