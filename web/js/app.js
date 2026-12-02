// ---------- shared helpers + page router ----------
const COLORS = {
  navy: "#2563eb", teal: "#0d9488", gold: "#f59e0b", orange: "#fb923c", coral: "#ef4444",
  red: "#b91c1c", blue: "#6366f1", grey: "#94a3b8",
};
const SEQ = ["#2563eb", "#0d9488", "#f59e0b", "#6366f1", "#ef4444", "#0ea5e9", "#94a3b8", "#a855f7"];
const BADGE_COLS = new Set(["severity", "result", "inspection_status", "link_status", "confidence", "test_result"]);

let charts = [];

async function api(path, options = {}) {
  const res = await fetch(API_BASE + path, options);
  if (!res.ok) {
    let msg = res.statusText;
    try { msg = (await res.json()).detail || msg; } catch (e) { /* not json */ }
    throw new Error(msg);
  }
  return res.json();
}

function esc(v) {
  return String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
const pct = (v, d = 1) => (v === null || v === undefined || isNaN(v)) ? "-" : (v * 100).toFixed(d) + "%";
const num = v => (v === null || v === undefined) ? "-" : Number(v).toLocaleString("en-IN");

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const shortDate = iso => { const d = new Date(iso); return isNaN(d) ? iso : `${d.getDate()} ${MONTHS[d.getMonth()]}`; };
const shortMonth = ym => { const [y, m] = String(ym).split("-"); return m ? `${MONTHS[+m - 1]} ${y.slice(2)}` : ym; };

function hero(title, text, actions = "") {
  return `<div class="page-head"><div><h1>${esc(title)}</h1><p>${esc(text)}</p></div>${actions}</div>`;
}

function kpi(label, value, sub = "", kind = "") {
  return `<div class="kpi ${kind}"><div class="label"><i></i>${esc(label)}</div><div class="value" title="${esc(value)}">${esc(value)}</div>
          <div class="sub">${esc(sub)}</div></div>`;
}

function badge(v) {
  if (v === null || v === undefined || v === "") return "-";
  const key = String(v).split(" ")[0].toUpperCase();
  return `<span class="badge b-${esc(key)}">${esc(v)}</span>`;
}

function fmtCell(col, v) {
  if (v === null || v === undefined || v === "") return { html: "-", cls: "" };
  if (BADGE_COLS.has(col)) return { html: badge(v), cls: "" };
  if (typeof v === "number") {
    const isRate = /rate|yield|pct_share/.test(col);
    const txt = isRate ? pct(v) : Number.isInteger(v) ? v.toLocaleString("en-IN") : (Math.round(v * 1000) / 1000).toString();
    return { html: txt, cls: "num" };
  }
  return { html: esc(v), cls: "" };
}

function table(rows, cols = null, maxHeight = null) {
  if (!rows || rows.length === 0) return `<div class="table-wrap"><div class="empty">No records.</div></div>`;
  cols = cols || Object.keys(rows[0]);
  const head = cols.map(c => `<th>${esc(c.replace(/_/g, " "))}</th>`).join("");
  const body = rows.map(r => "<tr>" + cols.map(c => {
    const f = fmtCell(c, r[c]);
    return `<td class="${f.cls}">${f.html}</td>`;
  }).join("") + "</tr>").join("");
  const style = maxHeight ? `style="max-height:${maxHeight}px"` : "";
  return `<div class="table-wrap" ${style}><table class="data"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
}

function chartCard(id, title, tall = false, sub = "") {
  return `<div class="card"><h3>${esc(title)}${sub ? `<small>${esc(sub)}</small>` : ""}</h3><div class="chart-box ${tall ? "tall" : ""}"><canvas id="${id}"></canvas></div></div>`;
}

let pendingCharts = [];
function makeChart(id, config) {
  const el = document.getElementById(id);
  if (el) { charts.push(new Chart(el, config)); return; }   // page already on screen (e.g. after a filter change)
  pendingCharts.push([id, config]);                         // page still being built: draw once it is shown
}
function afterRender() {
  const list = pendingCharts; pendingCharts = [];
  list.forEach(([id, config]) => makeChart(id, config));
}

Chart.defaults.font.family = '"Inter", "Segoe UI", system-ui, Arial, sans-serif';
Chart.defaults.font.size = 12;
Chart.defaults.color = "#64748b";
Chart.defaults.borderColor = "#eef2f7";
Chart.defaults.scale.grid.color = "#f1f5f9";
Chart.defaults.plugins.legend.labels.usePointStyle = true;
Chart.defaults.plugins.legend.labels.pointStyle = "circle";
Chart.defaults.plugins.tooltip.backgroundColor = "#0f172a";
Chart.defaults.plugins.tooltip.padding = 10;
Chart.defaults.plugins.tooltip.cornerRadius = 6;
Chart.defaults.datasets.bar.maxBarThickness = 34;
Chart.defaults.plugins.legend.position = "bottom";
Chart.defaults.plugins.legend.labels.boxWidth = 7;
Chart.defaults.plugins.legend.labels.boxHeight = 7;
Chart.defaults.plugins.legend.labels.padding = 14;
Chart.defaults.maintainAspectRatio = false;

const pctAxis = (min = 0, max = 1) => ({ min, max, ticks: { callback: v => Math.round(v * 100) + "%" } });

function loading() {
  document.getElementById("app").innerHTML = `<div class="loading"><div class="spinner"></div>Loading</div>`;
}

function showError(e) {
  document.getElementById("app").innerHTML = `<div class="err-box">Could not load data: ${esc(e.message)}.<br>
    Is the API running? Start it with <code>python -m uvicorn api.main:app --reload</code></div>`;
}

// ---------- router ----------
const PAGES = {};   // filled in pages.js

async function route() {
  let name = (location.hash.replace("#/", "") || "overview").split("?")[0];
  if (!PAGES[name]) name = "overview";
  const page = PAGES[name];
  document.querySelectorAll("#nav a").forEach(a => {
    a.classList.toggle("active", a.dataset.page === name);
    if (a.dataset.page === name) document.getElementById("crumb").textContent = a.textContent.trim();
  });
  document.getElementById("sidebar").classList.remove("open");
  charts.forEach(c => c.destroy());
  charts = [];
  pendingCharts = [];
  const token = String(Date.now() + Math.random());
  document.getElementById("app").dataset.token = token;
  loading();
  window.scrollTo(0, 0);
  // each visit renders into its own container; if the user moves on before a slow page finishes,
  // the old container is already detached, so the old page cannot overwrite the new one
  const app = document.getElementById("app");
  const view = document.createElement("div");
  app.appendChild(view);
  try {
    await page(view);
    if (app.dataset.token === token) { app.querySelector(".loading")?.remove(); afterRender(); }
  } catch (e) { console.error(e); if (app.dataset.token === token) showError(e); }
}

window.addEventListener("hashchange", route);
window.addEventListener("DOMContentLoaded", async () => {
  try {
    const h = await api("/api/health");
    document.getElementById("db-name").textContent = h.database;
    document.getElementById("db-status").classList.add("ok");
  } catch (e) {
    document.getElementById("db-name").textContent = "API offline";
    document.getElementById("db-status").classList.add("bad");
  }
  document.getElementById("btn-etl").addEventListener("click", async (ev) => {
    const b = ev.currentTarget, label = b.querySelector("span");
    b.disabled = true; label.textContent = "Running ETL";
    try { await api("/api/etl", { method: "POST" }); traceIds = null; label.textContent = "Data refreshed"; route(); }
    catch (e) { label.textContent = "ETL failed"; }
    setTimeout(() => { b.disabled = false; label.textContent = "Refresh data"; }, 2500);
  });
  route();
});
