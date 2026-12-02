// ===================================================== DATA MANAGEMENT (upload your own files)
// Upload any CSV / Excel file -> the server detects the data type, matches the columns (names, case, spaces and
// common synonyms do not matter), saves it and rebuilds the database. Nothing is changed if a check fails.

const dataState = { last: null, file: null };

function dataChanged() {           // other pages must reload their lists after new data
  traceIds = null;
}

PAGES.data = async (root) => {
  const d = await api("/api/datasets");
  const sets = d.datasets;
  const uploaded = sets.filter(s => s.uploaded).length;
  root.innerHTML = hero("Data management",
      "Upload your own CSV or Excel files. Columns are matched automatically and the database is rebuilt.") + `
    <div class="card upload-card">
      <div class="controls">
        <div class="field"><label>Data type</label><select id="u-type">
          <option value="auto">Detect automatically</option>
          ${sets.map(s => `<option value="${s.dataset}">${esc(s.label)}</option>`).join("")}
        </select></div>
      </div>
      <label class="drop" id="u-drop">
        <input type="file" id="u-file" accept=".csv,.txt,.tsv,.xlsx,.xls">
        <svg viewBox="0 0 24 24"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="M17 8l-5-5-5 5"/><path d="M12 3v12"/></svg>
        <span id="u-name">Choose a file or drag it here</span>
        <small>CSV (comma, semicolon, tab or | separated) or Excel</small>
      </label>
      <div class="btn-row"><button class="btn primary" id="u-go" disabled>Upload and rebuild database</button></div>
    </div>
    <div id="u-result"></div>
    <h2 class="section">Data files in use <span class="muted small">(${esc(d.database)})</span></h2>
    ${filesTable(sets)}
    <div class="btn-row" style="margin-top:12px">
      <button class="btn" id="u-restore" ${uploaded ? "" : "disabled"}>Restore all original files</button>
    </div>
    ${fold("Which columns each file needs", columnsHelp(sets))}`;

  const fileIn = document.getElementById("u-file"), go = document.getElementById("u-go"), drop = document.getElementById("u-drop");
  const pick = f => {
    dataState.file = f || null;
    document.getElementById("u-name").textContent = f ? `${f.name} (${(f.size / 1024).toFixed(0)} KB)` : "Choose a file or drag it here";
    go.disabled = !f;
  };
  fileIn.onchange = () => pick(fileIn.files[0]);
  ["dragover", "dragenter"].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach(ev => drop.addEventListener(ev, e => { e.preventDefault(); drop.classList.remove("over"); }));
  drop.addEventListener("drop", e => pick(e.dataTransfer.files[0]));
  go.onclick = () => doUpload({});
  document.getElementById("u-restore").onclick = () => doRestore({ dataset: "all", mode: "original" });
  root.querySelectorAll("[data-undo]").forEach(b => b.onclick = () => doRestore({ dataset: b.dataset.undo, mode: "undo" }));
  if (dataState.last) { showResult(dataState.last); dataState.last = null; }
};

function filesTable(sets) {
  const rows = sets.map(s => `<tr>
      <td>${esc(s.label)}</td><td><code>${esc(s.file)}</code></td>
      <td class="num">${s.exists ? num(s.rows) : "-"}</td><td class="num">${s.exists ? num(s.columns) : "-"}</td>
      <td>${s.exists ? (s.uploaded ? badge("UPLOADED") : badge("ORIGINAL")) : badge("MISSING")}</td>
      <td>${esc(s.modified || "-")}</td>
      <td class="actions"><a class="btn btn-sm" href="${API_BASE}/api/template/${s.dataset}">Template</a>
        ${s.can_undo ? `<button class="btn btn-sm" data-undo="${s.dataset}">Undo</button>` : ""}</td></tr>`).join("");
  return `<div class="table-wrap"><table class="data"><thead><tr><th>data</th><th>file</th><th>rows</th><th>columns</th>
    <th>status</th><th>last changed</th><th></th></tr></thead><tbody>${rows}</tbody></table></div>`;
}

function columnsHelp(sets) {
  return sets.map(s => `<div class="col-help"><b>${esc(s.label)}</b>
      <div>Required: ${s.required.map(c => `<code>${esc(c)}</code>`).join(" ")}</div>
      <div class="muted small">Optional: ${s.optional.map(c => `<code>${esc(c)}</code>`).join(" ")}</div>
      <div class="muted small">Also accepted, for example: ${Object.entries(s.synonyms).filter(([, v]) => v.length)
        .slice(0, 3).map(([c, v]) => `${esc(v.slice(0, 3).join(", "))} &rarr; ${esc(c)}`).join("; ")}</div></div>`).join("") +
    `<p class="muted small">Line test files keep every extra numeric column as a sensor reading
     (for example the UCI SECOM file with 590 sensors, or a Bosch file with <code>Id</code> and <code>Response</code>).</p>`;
}

async function doUpload(mapping) {
  const box = document.getElementById("u-result"), go = document.getElementById("u-go");
  if (!dataState.file) return;
  go.disabled = true;
  box.innerHTML = `<div class="loading"><div class="spinner"></div>Reading the file and rebuilding the database</div>`;
  const fd = new FormData();
  fd.append("file", dataState.file);
  fd.append("dataset", mapping.__dataset || document.getElementById("u-type").value);
  delete mapping.__dataset;
  fd.append("mapping", JSON.stringify(mapping));
  try {
    const r = await api("/api/upload", { method: "POST", body: fd });
    dataState.last = r;
    if (r.ok) { dataChanged(); route(); return; }       // reload page: file list + result
    showResult(r);
  } catch (e) {
    box.innerHTML = `<div class="err-box">${esc(e.message)}</div>`;
  }
  go.disabled = false;
}

async function doRestore(body) {
  const box = document.getElementById("u-result");
  box.innerHTML = `<div class="loading"><div class="spinner"></div>Restoring and rebuilding the database</div>`;
  try {
    const r = await api("/api/restore", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    dataState.last = { restored: true, ...r };
    dataChanged(); route();
  } catch (e) { box.innerHTML = `<div class="err-box">${esc(e.message)}</div>`; }
}

function showResult(r) {
  const box = document.getElementById("u-result");
  if (!box) return;
  if (r.restored) {
    box.innerHTML = `<div class="${r.ok ? "ok-box" : "err-box"}">${esc(r.message)}</div>`;
    dataState.last = null;
    return;
  }
  const mapped = Object.entries(r.mapped || {});
  const etl = r.etl || {};
  let html = r.ok
    ? `<div class="ok-box"><b>${esc(r.file_name)}</b> loaded as <b>${esc(r.label)}</b>${r.detected ? " (detected automatically)" : ""}.
         ${esc(r.message)} The database was rebuilt: every page now uses the new data.</div>`
    : `<div class="err-box">${esc(r.message)}</div>`;
  if (etl.ok) html += `<div class="kpis">
      ${kpi("Rows in file", num(r.rows), `${num(r.columns.length)} columns`)}
      ${kpi("Rows loaded to database", num(etl.rows_loaded), "all tables")}
      ${kpi("Problems fixed or logged", num(etl.dq_issues), "see Data Quality page")}
      ${kpi("Lineage gaps", num(etl.high_gaps), `${num(etl.checks)} checks flagged`, etl.high_gaps ? "warn" : "")}
    </div>`;
  if (r.stage === "columns") {
    const opts = `<option value="">choose a column</option>` + r.columns.map(c => `<option>${esc(c)}</option>`).join("");
    html += `<div class="card"><h3>Match the missing columns</h3>
      ${r.missing_required.map(c => `<div class="field"><label>Column for <code>${esc(c)}</code></label>
        <select data-map="${esc(c)}">${opts}</select></div>`).join("")}
      <div class="btn-row"><button class="btn primary" id="u-retry">Upload again with these columns</button></div></div>`;
  }
  if (r.stage === "detect") {
    html += `<p class="muted small">Columns in your file: ${r.columns.slice(0, 40).map(c => `<code>${esc(c)}</code>`).join(" ")}</p>`;
  }
  if (r.dataset) {
    html += `<div class="grid2" style="margin-top:16px">
      <div class="card"><h3>Columns used</h3>${mapped.length ? `<table class="data mini"><thead><tr><th>column in your file</th><th>used as</th></tr></thead><tbody>
        ${mapped.map(([a, b]) => `<tr><td>${esc(a)}</td><td><code>${esc(b)}</code></td></tr>`).join("")}</tbody></table>` : `<p class="muted">None.</p>`}</div>
      <div class="card"><h3>Columns not in your file</h3>
        ${r.missing_required.length ? `<p><b>Required, missing:</b> ${r.missing_required.map(c => `<code>${esc(c)}</code>`).join(" ")}</p>` : ""}
        <p>${r.missing_optional.length ? `Optional, left empty: ${r.missing_optional.map(c => `<code>${esc(c)}</code>`).join(" ")}` : "All optional columns were found."}</p>
        <p class="muted small">${r.extra_count ? `${num(r.extra_count)} other column(s) ${esc(r.extra_note)}: ` +
          r.extra.slice(0, 12).map(c => `<code>${esc(c)}</code>`).join(" ") + (r.extra_count > 12 ? " ..." : "") : "No other columns."}</p>
      </div></div>`;
    if (r.preview && r.preview.length) html += fold(`First rows of the file (${num(r.rows)} rows)`, table(r.preview));
  }
  box.innerHTML = html;
  const retry = document.getElementById("u-retry");
  if (retry) retry.onclick = () => {
    const m = { __dataset: r.dataset };
    box.querySelectorAll("[data-map]").forEach(s => { if (s.value) m[s.dataset.map] = s.value; });
    doUpload(m);
  };
}
