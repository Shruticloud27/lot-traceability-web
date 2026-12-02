// Draws the lineage graph as SVG: supplier lots on the left, customer returns on the right.
const NODE_COLORS = { "LOT": "#0d9488", "SUB-ASSEMBLY": "#6366f1", "FINAL BATCH": "#2563eb", "PRODUCT": "#94a3b8", "RETURN": "#ef4444" };
const COLUMN_OF = { "LOT": 0, "SUB-ASSEMBLY": 1, "FINAL BATCH": 2, "PRODUCT": 3, "RETURN": 4 };
const COLUMN_NAMES = ["Supplier lots", "Sub-assembly", "Final batch", "Products", "Returns"];

function drawGraph(container, tr) {
  const W = 1100, colW = W / 5;
  const byCol = [[], [], [], [], []];
  tr.nodes.forEach(n => byCol[COLUMN_OF[n.type]].push(n));
  byCol.forEach(c => c.sort((a, b) => a.id.localeCompare(b.id)));
  const maxN = Math.max(...byCol.map(c => c.length));
  const rowH = maxN > 40 ? 11 : maxN > 20 ? 16 : 30;
  const H = Math.max(280, Math.min(1000, maxN * rowH + 90));
  const labels = tr.nodes.length <= 45;

  const gapText = tr.gaps.map(g => String(g.where)).join(" | ");
  const pos = {};
  byCol.forEach((col, ci) => {
    const n = col.length;
    const span = Math.min(H - 90, (n - 1) * rowH);
    col.forEach((node, i) => {
      const y = 45 + (H - 90) / 2 - span / 2 + (n > 1 ? (span * i) / (n - 1) : 0);
      pos[node.node] = { x: colW * ci + colW / 2, y };
    });
  });

  let svg = `<svg class="graph" viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet">`;
  COLUMN_NAMES.forEach((name, i) => {
    svg += `<text class="col-label" x="${colW * i + colW / 2}" y="${H - 10}" text-anchor="middle">${name}</text>`;
  });
  tr.edges.forEach(e => {
    const a = pos[e.parent_node], b = pos[e.child_node];
    if (!a || !b) return;
    const weak = e.confidence !== "CONFIRMED";
    const mx = (a.x + b.x) / 2;
    svg += `<path d="M${a.x},${a.y} C${mx},${a.y} ${mx},${b.y} ${b.x},${b.y}" fill="none"
             stroke="${weak ? "#f59e0b" : "#cbd5e1"}" stroke-width="${weak ? 2 : 1.2}" ${weak ? 'stroke-dasharray="6 4"' : ""}>
             <title>${esc(e.parent_node)} -> ${esc(e.child_node)} (${esc(e.confidence)})</title></path>`;
  });
  tr.nodes.forEach(n => {
    const p = pos[n.node];
    const isStart = n.node === tr.start;
    const r = isStart ? 10 : (maxN > 40 ? 4.5 : 7);
    const ring = n.flag === "bad" ? "#b91c1c" : (gapText.includes(n.id) ? "#f59e0b" : "#ffffff");
    svg += `<circle cx="${p.x}" cy="${p.y}" r="${r}" fill="${NODE_COLORS[n.type]}" stroke="${ring}" stroke-width="${ring === "#ffffff" ? 1.5 : 3}">
             <title>${esc(n.type)}: ${esc(n.id)}</title></circle>`;
    if (labels || isStart) {
      svg += `<text x="${p.x}" y="${p.y - r - 4}" text-anchor="middle" ${isStart ? 'font-weight="700"' : ""}>${esc(n.id)}</text>`;
    }
  });
  svg += "</svg>";
  const legend = Object.entries(NODE_COLORS).map(([k, c]) => `<span><i style="background:${c}"></i>${k.charAt(0) + k.slice(1).toLowerCase()}</span>`).join("") +
    `<span><i style="background:#fff;border:2.5px solid #b91c1c"></i>rejected lot / failed unit</span>
     <span><i style="background:#fff;border:2.5px solid #f59e0b"></i>record with a gap</span>
     <span style="color:#b45309">- - - recovered / inferred link</span>`;
  container.innerHTML = svg + `<div class="legend">${legend}</div>`;
}
