// ---------- the 7 pages of the website ----------
// Each page shows only the essentials: a few numbers, at most two charts, one table.
// Extra detail sits inside a "Show more" section that is closed by default.

function fold(title, inner) {
  return `<details class="fold"><summary>${esc(title)}</summary><div class="fold-body">${inner}</div></details>`;
}

// ===================================================== OVERVIEW
PAGES.overview = async (root) => {
  const d = await api("/api/overview");
  const k = d.kpis;
  const m = d.measures;            // 4 measures with interpretation, same order as below
  const card = (i, kind, sub) => `<div class="measure ${kind}"><div class="m-name">${esc(m[i].name)}</div>
      <div class="m-value">${esc(m[i].value)}</div><div class="m-sub">${esc(sub)}</div><div class="m-text">${esc(m[i].text)}</div></div>`;
  root.innerHTML = hero("Overview",
      "How supplier lots performed from receiving inspection to customer returns.",
      `<a class="btn" href="#/trace"><svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3"/></svg>Trace a lot</a>`) + `
    <div class="grid4">
      ${card(0, "", `${num(k.lots)} lots from ${d.suppliers} suppliers`)}
      ${card(1, "", `${num(k.products)} units tested`)}
      ${card(2, "warn", `${num(k.returns)} returns / ${num(k.shipped)} shipped`)}
      ${card(3, "", `${num(k.high_gaps)} serious lineage gaps`)}
    </div>
    <div class="grid2" style="margin-top:16px">
      ${chartCard("c-ret", "Returns traced back to each supplier", false, "Each return is linked to the lot of the material that failed")}
      ${chartCard("c-yield", "Weekly first-pass yield", false, "Share of units that passed the line test first time")}
    </div>`;

  const ret = [...d.scorecard].sort((a, b) => b.attributed_returns - a.attributed_returns);
  makeChart("c-ret", {
    type: "bar",
    data: { labels: ret.map(s => s.supplier_name), datasets: [{ data: ret.map(s => s.attributed_returns), backgroundColor: COLORS.navy, borderRadius: 4, maxBarThickness: 24 }] },
    options: { indexAxis: "y", plugins: { legend: { display: false }, tooltip: { callbacks: { label: c => `${c.raw} returns` } } },
               scales: { x: { title: { display: true, text: "returns" }, ticks: { precision: 0 } }, y: { grid: { display: false } } } },
  });
  makeChart("c-yield", {
    type: "line",
    data: { labels: d.weekly_yield.map(w => shortDate(w.week)), datasets: [{ data: d.weekly_yield.map(w => w.yield),
      borderColor: COLORS.navy, backgroundColor: "rgba(37,99,235,.08)", fill: true, tension: 0, pointRadius: 2.5, borderWidth: 2 }] },
    options: { plugins: { legend: { display: false }, tooltip: { callbacks: { label: c => pct(c.raw) } } },
               scales: { y: pctAxis(0.8, 1), x: { ticks: { maxRotation: 0, autoSkip: true, maxTicksLimit: 8 }, grid: { display: false } } } },
  });
};

// ===================================================== TRACE A LOT
const TRACE_KINDS = { "LOT": "Supplier lot", "SUB-ASSEMBLY": "Sub-assembly batch", "FINAL BATCH": "Final batch",
                      "PRODUCT": "Finished product (serial)", "RETURN": "Customer return" };
let traceIds = null;
const traceState = { kind: "RETURN", id: "RMA-0003", direction: "both", tab: 0 };

PAGES.trace = async (root) => {
  traceIds = traceIds || await api("/api/ids");
  root.innerHTML = hero("Lot trace", "Follow any record backward to its supplier lots and forward to products and customer returns.") + `
    <div class="toolbar">
      <div class="field"><label>Record type</label><select id="t-kind">${Object.entries(TRACE_KINDS).map(([k, v]) =>
        `<option value="${k}" ${k === traceState.kind ? "selected" : ""}>${v}</option>`).join("")}</select></div>
      <div class="field"><label>ID</label><select id="t-id"></select></div>
      <div class="field"><label>Direction</label><div class="segmented" id="t-dir">${["both", "backward", "forward"].map(d =>
        `<button data-d="${d}" class="${d === traceState.direction ? "on" : ""}">${d.charAt(0).toUpperCase() + d.slice(1)}</button>`).join("")}</div></div>
    </div>
    <div id="t-result"><div class="loading"><div class="spinner"></div>Tracing lineage</div></div>`;

  const kindSel = document.getElementById("t-kind"), idSel = document.getElementById("t-id");
  const fillIds = () => {
    const ids = traceIds[traceState.kind];
    if (!ids.includes(traceState.id)) traceState.id = (traceIds.defaults || {})[traceState.kind] || ids[0];
    idSel.innerHTML = ids.map(i => `<option ${i === traceState.id ? "selected" : ""}>${esc(i)}</option>`).join("");
  };
  fillIds();
  kindSel.onchange = () => { traceState.kind = kindSel.value; fillIds(); runTrace(); };
  idSel.onchange = () => { traceState.id = idSel.value; runTrace(); };
  document.querySelectorAll("#t-dir button").forEach(b => b.onclick = () => {
    traceState.direction = b.dataset.d;
    document.querySelectorAll("#t-dir button").forEach(x => x.classList.toggle("on", x === b));
    runTrace();
  });
  await runTrace();
};

async function runTrace() {
  const box = document.getElementById("t-result");
  if (!traceState.id) { box.innerHTML = `<div class="card"><p class="muted">There are no records of this type in the data yet.</p></div>`; return; }
  box.innerHTML = `<div class="loading"><div class="spinner"></div>Tracing lineage</div>`;
  const q = `kind=${encodeURIComponent(traceState.kind)}&id=${encodeURIComponent(traceState.id)}&direction=${traceState.direction}`;
  const tr = await api("/api/trace?" + q);
  const vcls = tr.verdict === "COMPLETE" ? "v-COMPLETE" : tr.verdict === "GAPS FOUND" ? "v-GAPS" : "v-WARN";
  const highs = tr.gaps.filter(g => g.severity === "HIGH").length;
  const fails = tr.products.filter(p => p.test_result === "FAIL").length;
  box.innerHTML = `
    <div class="controls" style="justify-content:space-between;align-items:center">
      <span class="verdict ${vcls}"><i></i>Trace status: ${esc(tr.verdict.charAt(0) + tr.verdict.slice(1).toLowerCase())}</span>
      <div class="btn-row">
        <a class="btn primary" href="${API_BASE}/api/trace/report?${q}"><svg viewBox="0 0 24 24"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="M7 10l5 5 5-5"/><path d="M12 15V3"/></svg>Trace report</a>
        <a class="btn" href="${API_BASE}/api/trace/csv?${q}">Export CSV</a>
      </div>
    </div>
    <div class="kpis">
      ${kpi("Supplier lots", tr.lots.length)}
      ${kpi("Batches", tr.batches.length)}
      ${kpi("Products", tr.products.length, `${fails} failed test, ${tr.returns.length} returned`)}
      ${kpi("Gaps", highs, `${tr.gaps.length - highs} warnings`, highs ? "warn" : "")}
    </div>
    <h2 class="section">Lineage graph</h2>
    <div class="card graph-card" id="t-graph"></div>
    <div class="tabs" id="t-tabs">${["Gaps", "Supplier lots", "Batches", "Products & returns"]
      .map((t, i) => `<button data-i="${i}" class="${i === traceState.tab ? "on" : ""}">${t}</button>`).join("")}</div>
    <div id="t-tab"></div>`;
  drawGraph(document.getElementById("t-graph"), tr);

  const tabs = [
    () => tr.gaps.length ? table(tr.gaps) : `<div class="ok-box">No gaps: every link in this trace is confirmed.</div>`,
    () => table(tr.lots, ["lot_key", "supplier_name", "material", "received_date", "inspection_status"]) +
          fold(`Receiving inspection records (${tr.inspections.length})`,
            table(tr.inspections, ["inspection_id", "lot_key", "inspection_date", "sample_size", "defects_found", "result"])),
    () => table(tr.batches, ["batch_id", "batch_type", "product_family", "line", "start_date"]) +
          fold(`Batch input records (${tr.inputs.length})`,
            table(tr.inputs, ["batch_id", "input_lot_key", "input_batch_id", "raw_input_ref", "qty_used", "link_status"])),
    () => table(tr.products, ["serial_no", "batch_id", "test_result", "ship_status", "customer"]) +
          (tr.returns.length ? `<h3>Customer returns</h3>` +
            table(tr.returns, ["return_id", "serial_no", "return_date", "reason", "disposition"]) : ""),
  ];
  const show = i => {
    traceState.tab = i;
    document.querySelectorAll("#t-tabs button").forEach(b => b.classList.toggle("on", +b.dataset.i === i));
    document.getElementById("t-tab").innerHTML = tabs[i]();
  };
  document.querySelectorAll("#t-tabs button").forEach(b => b.onclick = () => show(+b.dataset.i));
  show(Math.min(traceState.tab, tabs.length - 1));
  box.insertAdjacentHTML("beforeend", fold("How this trace was computed",
    `<p class="muted small">A recursive SQL query walks the lineage links inside the database. A NetworkX graph does the same walk in Python:
     ${tr.sql_matches_networkx ? "both give the same result." : "results differ."}</p><pre class="sql">${esc(tr.sql.trim())}</pre>` +
    table(tr.edges, ["parent_node", "child_node", "edge_type", "confidence"])));
}

// ===================================================== INSPECTIONS AND RETURNS
PAGES.inspections = async (root) => {
  const [d, ov] = await Promise.all([api("/api/inspections-returns"), api("/api/overview")]);
  root.innerHTML = hero("Inspections & returns", "Receiving inspection results and customer returns, by supplier.") + `
    <div class="grid2">
      ${chartCard("c-status", "Lot inspection result by supplier", false, "Final result of each lot's receiving inspection")}
      ${chartCard("c-reason", "Customer returns by reason", false, "Why customers sent products back")}
    </div>
    <h2 class="section">Supplier scorecard</h2>
    ${table(ov.scorecard.map(s => ({
      supplier: s.supplier_name, material: s.material, lots: s.lots_received, acceptance_rate: s.acceptance_rate,
      avg_lot_return_rate: s.avg_lot_return_rate, suspect_lots: s.suspect_lots, returns_traced: s.attributed_returns,
    })))}
    ${fold(`Suspect lots (${d.suspect_lots.length}): return rate at least twice the average`,
      table(d.suspect_lots, ["lot_key", "supplier_id", "material", "inspection_status", "products", "returns", "return_rate"]) +
      `<p class="muted small">Open any of these lots on the <a href="#/trace">Lot Trace</a> page to see what is behind the number.</p>`)}`;

  const sups = [...new Set(d.status.map(s => s.supplier_name))];
  const stColors = { PASS: "#16a34a", CONDITIONAL: "#f59e0b", FAIL: "#dc2626", "NOT INSPECTED": "#94a3b8" };
  const present = Object.keys(stColors).filter(s => d.status.some(x => x.inspection_status === s));
  makeChart("c-status", {
    type: "bar",
    data: { labels: sups, datasets: present.map(s => ({ label: s.charAt(0) + s.slice(1).toLowerCase(), backgroundColor: stColors[s], maxBarThickness: 26,
      data: sups.map(sp => (d.status.find(x => x.supplier_name === sp && x.inspection_status === s) || { lots: 0 }).lots) })) },
    options: { indexAxis: "y", scales: { x: { stacked: true, title: { display: true, text: "lots" }, ticks: { precision: 0 } },
                                         y: { stacked: true, grid: { display: false } } } },
  });
  const rs = [...d.reasons].sort((a, b) => b.returns - a.returns);
  makeChart("c-reason", {
    type: "bar",
    data: { labels: rs.map(r => r.reason), datasets: [{ data: rs.map(r => r.returns), backgroundColor: COLORS.navy, borderRadius: 4, maxBarThickness: 24 }] },
    options: { indexAxis: "y", plugins: { legend: { display: false }, tooltip: { callbacks: { label: c => `${c.raw} returns` } } },
               scales: { x: { title: { display: true, text: "returns" }, ticks: { precision: 0 } }, y: { grid: { display: false } } } },
  });
};

// ===================================================== PRODUCTION LINE TESTS
PAGES["line-tests"] = async (root) => {
  const d = await api("/api/line-tests");
  const top = d.top_sensors, s0 = top[0];
  root.innerHTML = hero("Production line tests", "End-of-line test of every unit: pass / fail result and sensor readings.") + `
    <div class="kpis">
      ${kpi("Units tested", num(d.units), `${num(d.sensors)} sensors compared`)}
      ${kpi("Failed the test", num(d.failed), pct(d.units ? d.failed / d.units : null) + " of units", "warn")}
      ${kpi("First-pass yield", pct(d.units ? 1 - d.failed / d.units : null), `${num(d.units - d.failed)} units passed first time`)}
    </div>
    <div class="grid2" style="margin-top:16px">
      ${top.length ? chartCard("c-sens", "Sensors that differ most on failed units", false, "Gap between failed and passed units, in standard deviations")
                   : `<div class="card"><h3>Sensors</h3><p class="muted">No sensor columns with both passed and failed units.</p></div>`}
      ${d.batch_fail.length ? chartCard("c-bt", "Failure rate by production batch", false, "Share of units in each final batch that failed the test")
                            : `<div class="card"><h3>Failure rate by batch</h3><p class="muted">The test units are not linked to finished products yet (finished_products.test_unit_id).</p></div>`}
    </div>
    ${s0 ? `<p class="muted small">Sensor ${esc(s0.sensor)} reads ${s0.mean_fail} on average for failed units and ${s0.mean_pass} for passed units.
      The sensors at the top of the chart are the first place to look when a unit fails.</p>` : ""}
    ${fold("Sensor comparison table (top 10)", table(top, ["sensor", "units_measured", "mean_pass", "mean_fail", "effect_size", "missing_pct"]))}`;

  if (top.length) makeChart("c-sens", {
    type: "bar",
    data: { labels: top.map(s => s.sensor), datasets: [{ data: top.map(s => s.effect_size), backgroundColor: COLORS.navy, borderRadius: 4, maxBarThickness: 22 }] },
    options: { indexAxis: "y", plugins: { legend: { display: false }, tooltip: { callbacks: {
                 label: c => [`gap: ${c.raw.toFixed(2)} std dev`, `failed avg ${top[c.dataIndex].mean_fail}`, `passed avg ${top[c.dataIndex].mean_pass}`] } } },
               scales: { x: { beginAtZero: true, title: { display: true, text: "difference (standard deviations)" } }, y: { grid: { display: false } } } },
  });
  const bt = d.batch_fail.filter(b => b.batch_id);
  const avg = d.units ? d.failed / d.units : 0;
  if (bt.length) makeChart("c-bt", {
    type: "bar",
    data: { labels: bt.map(b => b.batch_id), datasets: [{ data: bt.map(b => b.fail_rate),
      backgroundColor: bt.map(b => b.fail_rate >= 2 * avg && b.fails >= 2 ? "#dc2626" : COLORS.navy), borderRadius: 3 }] },
    options: { plugins: { legend: { display: false }, tooltip: { callbacks: { label: c => `${pct(c.raw)} failed (${bt[c.dataIndex].fails} of ${bt[c.dataIndex].units})` } } },
               scales: { y: { beginAtZero: true, ticks: { callback: v => Math.round(v * 100) + "%" } }, x: { grid: { display: false }, ticks: { maxRotation: 0, autoSkip: true, maxTicksLimit: 10 } } } },
  });
};

// ===================================================== RECORDS EXPLORER
const TABLE_NAMES = ["suppliers", "raw_lots", "receiving_inspections", "production_batches", "batch_inputs", "finished_products",
                     "line_tests", "sensor_stats", "customer_returns", "lineage_edges"];
const recState = { lot: "LOT-0014", table: "batch_inputs", q: "" };

PAGES.records = async (root) => {
  traceIds = traceIds || await api("/api/ids");
  if (!traceIds.LOT.includes(recState.lot)) recState.lot = (traceIds.defaults || {}).LOT || traceIds.LOT[0];
  root.innerHTML = hero("Records explorer", "All supporting records for one supplier lot.") + `
    <div class="toolbar"><div class="field"><label>Supplier lot</label><select id="r-lot">${traceIds.LOT.map(l =>
      `<option ${l === recState.lot ? "selected" : ""}>${esc(l)}</option>`).join("")}</select></div></div>
    <div id="r-lotbox"></div>
    ${fold("Browse all cleaned tables", `
      <div class="controls">
        <div class="field"><label>Table</label><select id="r-table">${TABLE_NAMES.map(t => `<option ${t === recState.table ? "selected" : ""}>${t}</option>`).join("")}</select></div>
        <div class="field"><label>Search</label><input type="text" id="r-q" value="${esc(recState.q)}" placeholder="e.g. FB-1005"></div>
        <a class="btn" id="r-csv">Download CSV</a>
      </div>
      <div id="r-tablebox"></div>`)}`;
  const loadLot = async () => {
    if (!recState.lot) { document.getElementById("r-lotbox").innerHTML = `<p class="muted">No supplier lots in the data.</p>`; return; }
    const d = await api("/api/lot/" + encodeURIComponent(recState.lot));
    const L = d.lot;
    const bad = ["FAIL", "NOT INSPECTED"].includes(L.inspection_status);
    document.getElementById("r-lotbox").innerHTML = `
      <div class="kpis">
        ${kpi("Supplier", L.supplier_name || L.supplier_id || "-", L.supplier_id || "")}
        ${kpi("Material", L.material || "-", L.qty_received ? `${num(L.qty_received)} ${L.uom || ""}` : "quantity missing")}
        ${kpi("Received", L.received_date || "-", L.grn_no)}
        ${kpi("Inspection result", L.inspection_status.charAt(0) + L.inspection_status.slice(1).toLowerCase(),
              L.is_reused_id ? "lot number was re-used" : "unique lot number", bad ? "warn" : "")}
      </div>
      <div class="grid2" style="margin-top:16px">
        <div><h3>Receiving inspections</h3>${table(d.inspections, ["inspection_id", "inspection_date", "sample_size", "defects_found", "result"])}</div>
        <div><h3>Used in these batches</h3>${table(d.consumed_by, ["batch_id", "qty_used", "link_status"])}</div>
      </div>
      ${d.dq_notes.length ? fold(`Data cleaning notes for this lot (${d.dq_notes.length})`,
          table(d.dq_notes, ["source_file", "column_name", "issue_type", "raw_value", "action_taken"])) : ""}`;
  };
  const loadTable = async () => {
    const d = await api(`/api/table/${recState.table}?q=${encodeURIComponent(recState.q)}&limit=500`);
    document.getElementById("r-csv").href = `${API_BASE}/api/table/${recState.table}/csv`;
    document.getElementById("r-tablebox").innerHTML =
      `<p class="muted small">${num(d.total)} rows${d.total > 500 ? " (showing first 500)" : ""}</p>` + table(d.rows);
  };
  document.getElementById("r-lot").onchange = e => { recState.lot = e.target.value; loadLot(); };
  document.getElementById("r-table").onchange = e => { recState.table = e.target.value; loadTable(); };
  let timer;
  document.getElementById("r-q").oninput = e => { clearTimeout(timer); timer = setTimeout(() => { recState.q = e.target.value; loadTable(); }, 350); };
  await Promise.all([loadLot(), loadTable()]);
};

// ===================================================== DATA QUALITY
PAGES["data-quality"] = async (root) => {
  const d = await api("/api/data-quality");
  const lp = d.lot_problems;
  // group the many issue types into a few plain-English groups for the chart
  const GROUPS = {
    "Lot ID format": ["lot_id_format"],
    "Re-used / ambiguous lot ID": ["reused_lot_id", "ambiguous_lot_id"],
    "Missing / unknown ID": ["missing_lot_id", "unknown_lot_id", "missing_batch_id", "unknown_batch_id", "missing_serial", "unknown_serial", "missing_inspection"],
    "Date format": ["date_format"],
    "Labels and text case": ["category_label", "text_case", "code_format", "batch_id_format", "serial_format"],
    "Numbers with units / bad values": ["units_in_number", "invalid_value", "missing_value"],
    "Duplicates": ["duplicate_row", "duplicate_key"],
  };
  const groups = Object.entries(GROUPS).map(([g, types]) => ({ g,
    n: d.by_type.filter(t => types.includes(t.issue_type)).reduce((a, t) => a + t.count, 0) })).sort((a, b) => b.n - a.n);
  const other = d.issues - groups.reduce((a, g) => a + g.n, 0);
  if (other > 0) groups.push({ g: "Other", n: other });
  root.innerHTML = hero("Data quality", "Problems found in the source files, and the lineage gaps that remain after cleaning.") + `
    <div class="kpis">
      ${kpi("Issues found and handled", num(d.issues), "by the cleaning step")}
      ${kpi("Lineage gaps", num(d.checks_high), `${d.checks} checks flagged in total`, "warn")}
      ${kpi("Products fully traced", pct(d.coverage), `${d.traced} of ${d.products} products`)}
    </div>
    <div class="grid2" style="margin-top:16px">
      ${chartCard("c-type", "What the cleaning step fixed", false, "Issues found in the source files, grouped by type")}
      <div class="card"><h3>How lot IDs were fixed</h3><ul class="tips">
        <li><b>${lp.lot_id_format} different formats</b> (<code>lot0042</code>, <code>L42</code>, <code>Lot 42</code>) changed to <code>LOT-0042</code>.</li>
        <li><b>${lp.reused_lot_id} re-used lot numbers</b> got a suffix (<code>LOT-0042-R2</code>) so each receipt has its own ID.</li>
        <li><b>${lp.missing_lot_id} missing lot IDs</b>: recovered from the goods receipt (GRN) number where possible, otherwise logged as a gap.</li>
        <li><b>${lp.ambiguous_lot_id} ambiguous references</b> to a re-used number were linked by date and marked "inferred".</li>
        <li><b>${lp.unknown_lot_id} unknown lot ID</b> that does not exist in receiving records was logged as a gap.</li>
      </ul></div>
    </div>
    <h2 class="section">Lineage gaps found</h2>
    ${table(d.validation.filter(v => v.severity === "HIGH"), ["check_name", "entity_id", "detail"])}
    ${fold(`Warnings (${d.validation.filter(v => v.severity !== "HIGH").length})`,
      table(d.validation.filter(v => v.severity !== "HIGH"), ["check_name", "entity_id", "detail"]))}
    ${fold(`Full cleaning log (${d.issues} rows)`,
      `<p><a class="btn btn-sm" href="${API_BASE}/api/table/dq_issues/csv">Download CSV</a></p>` +
      table(d.log, ["source_file", "row_ref", "column_name", "issue_type", "raw_value", "action_taken", "severity"]))}`;

  makeChart("c-type", {
    type: "bar",
    data: { labels: groups.map(g => g.g), datasets: [{ data: groups.map(g => g.n), backgroundColor: COLORS.navy, borderRadius: 4, maxBarThickness: 24 }] },
    options: { indexAxis: "y", plugins: { legend: { display: false }, tooltip: { callbacks: { label: c => `${c.raw} issues` } } },
               scales: { x: { title: { display: true, text: "issues" }, ticks: { precision: 0 } }, y: { grid: { display: false } } } },
  });
};

// ===================================================== SQL QUERIES
PAGES.sql = async (root) => {
  const saved = await api("/api/sql/saved");
  const names = Object.keys(saved);
  root.innerHTML = hero("SQL console", "Run read-only queries against the traceability database.") + `
    <div class="toolbar"><div class="field" style="flex:1"><label>Saved query</label><select id="s-saved">${names.map(n =>
      `<option>${esc(n)}</option>`).join("")}</select></div></div>
    <textarea id="s-sql">${esc(saved[names[0]])}</textarea>
    <p><button class="btn primary" id="s-run">Run query</button></p>
    <div id="s-out"></div>`;
  document.getElementById("s-saved").onchange = e => { document.getElementById("s-sql").value = saved[e.target.value]; };
  const run = async () => {
    const out = document.getElementById("s-out");
    out.innerHTML = `<div class="loading"><div class="spinner"></div>Running query</div>`;
    try {
      const d = await api("/api/sql", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sql: document.getElementById("s-sql").value }) });
      out.innerHTML = `<p class="muted small">${num(d.total)} rows</p>` + table(d.rows, d.columns);
    } catch (e) { out.innerHTML = `<div class="err-box">${esc(e.message)}</div>`; }
  };
  document.getElementById("s-run").onclick = run;
  run();
};
