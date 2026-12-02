# LotTrace: Manufacturing Supplier Lot Traceability (HTML / CSS / JS version)

Traces raw-material lots through **receiving inspection → production batches → finished products → customer returns**,
cleans messy lot IDs (different formats, missing and re-used IDs), validates the lineage, and produces a
downloadable trace report that shows the evidence and the gaps.

**Stack:**
- **Frontend:** plain HTML, CSS and JavaScript in a clean business-dashboard design, with Chart.js for the charts and SVG for the lineage graph (`web/`)
- **Backend:** FastAPI, which serves JSON at `/api/...` and also serves the website (`api/main.py`)
- **Data processing:** Pandas for the ETL and cleaning, NetworkX and a recursive SQL query for the lineage
- **Database:** SQLAlchemy with PostgreSQL on Supabase, or SQLite when you change one setting

One command starts everything: the API and the website run together on the same address.

---

## 1. Run it on your laptop (Windows, VS Code)

Do one step at a time. Type each command in the VS Code terminal (**Terminal → New Terminal**).

**Step 1.** Unzip `lot_traceability_real_data.zip` to your Desktop. In VS Code: **File → Open Folder →** `Desktop\lot-traceability-web`.

**Step 2.** Create a virtual environment:
```
python -m venv venv
```

**Step 3.** Turn it on:
```
venv\Scripts\activate
```
You should now see `(venv)` at the start of the line.
(If PowerShell says "running scripts is disabled", run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`, type `Y`, then try again.)

**Step 4.** Install the libraries (1-3 minutes):
```
pip install -r requirements.txt
```

**Step 5.** Copy `.env.example`, paste it in the same folder and rename the copy to `.env`.
- **Recommended: Supabase (PostgreSQL in the cloud).** Follow section 2 below to fill in `.env`, then come back to Step 6.
- **Quick offline demo:** leave `DB_MODE=sqlite`. Nothing else to set up.

**Step 6.** Run the ETL (clean + combine + validate + load):
```
python scripts/run_etl.py
```
Expected last line:
```
Done. {'ok': True, 'rows_read': 4012, 'rows_loaded': 8070, 'dq_issues': 1497, 'checks': 33, 'high_gaps': 21, 'edges': 2063, ...}
```

**Step 7.** Start the website + API:
```
python -m uvicorn api.main:app --reload
```
Wait for `Application startup complete.` then open **http://127.0.0.1:8000** in your browser.
The API documentation is at **http://127.0.0.1:8000/docs**. Stop it with `Ctrl + C`.

---

## 2. Connect Supabase (PostgreSQL)

1. Go to https://supabase.com and click **New project**. Save the database password.
2. In the project, click **Connect → Session pooler** and copy the URI.
3. Open `.env` and set:
   ```
   DB_MODE=supabase
   DATABASE_URL=<paste the URI, and replace [YOUR-PASSWORD] with your password>
   ```
4. Run `python scripts/run_etl.py` again. It creates all the tables from `database/schema.sql` and loads them.
   You can check them in Supabase under **Table Editor**.
5. Run `python -m uvicorn api.main:app --reload`. The status pill at the top right now says **Supabase PostgreSQL** with a green dot.

To go back to SQLite, set `DB_MODE=sqlite`. That one setting is the only switch.

---

## 3. Deploy online on Render (free)

1. Put the project on GitHub. The `.gitignore` file already keeps `.env` and the database file out.
   ```
   git init
   git add .
   git commit -m "Lot traceability website"
   git branch -M main
   git remote add origin https://github.com/<your-user>/lot-traceability-web.git
   git push -u origin main
   ```
2. Go to https://render.com and sign in with GitHub. Click **New → Blueprint** and pick your repository.
   Render reads `render.yaml` on its own.
3. When Render asks for `DATABASE_URL`, paste your Supabase Session pooler URI. Then click **Apply**.
4. Wait 3-5 minutes for the build. You get a link like `https://lottrace.onrender.com`, and that one link
   serves both the website and the API. On first start the app runs the ETL by itself if the database is empty.

*Note: the free Render plan goes to sleep after 15 minutes without visitors. The first visit after that takes about 50 seconds.*

---

## 4. Data sources

| File (data/raw/) | What it is |
|---|---|
| `line_tests.csv` | **Real data: UCI SECOM dataset.** End-of-line test of 1,567 units from a real semiconductor production line (19 Jul to 17 Oct 2008). 590 sensor readings per unit (`S001` ... `S590`) and the test result (104 units failed). Source: McCann, M. & Johnston, A. (2008), *SECOM*, UCI Machine Learning Repository, https://doi.org/10.24432/C54305, licence CC BY 4.0. The original files are in `data/source/secom/` and `scripts/prepare_secom.py` converts them. |
| `suppliers.csv`, `raw_material_lots.csv`, `receiving_inspections.csv`, `production_batches.csv`, `batch_inputs.csv`, `finished_products.csv`, `customer_returns.csv` | Plant lineage records (lots → batches → products → returns). Companies do not publish these links, so `scripts/generate_lineage_data.py` builds them around the **real SECOM units and production days**: every SECOM unit is one finished product, and its real PASS/FAIL result is used. The files contain typical data problems (mixed ID formats, re-used and missing lot IDs, mixed date formats) so the cleaning step has real work to do. |

**Why not the Bosch Kaggle data?** Kaggle needs a login, and the full files are about 2 GB. SECOM is the same kind of
data (production line sensor tests with a pass/fail label), is openly downloadable, and fits in the zip.
If you download a Bosch file yourself you can still upload it: a file with `Id` and `Response` columns is read as line tests.

---

## 5. Upload your own data (Data Management page)

Open **Data Management** in the sidebar.

1. Leave **Data type** on *Detect automatically* (or pick the type yourself).
2. Click the box and choose a CSV or Excel file, then click **Upload and rebuild database**.
3. The page shows which of your columns were used, which optional columns were missing (left empty) and which
   extra columns were ignored. The database (SQLite or Supabase) is rebuilt and every page uses the new data.
4. If a required column is not found, the page lets you **pick the matching column** from your file and upload again.
   Nothing is changed until the file passes the check.
5. **Undo** puts back the file from before the last upload. **Restore all original files** goes back to the data in the zip.

What is accepted:
- Column names in any style: `Lot Number`, `lot_no`, `LOT-ID` and `Lot` all mean `lot_no`. Common synonyms work too
  (`Vendor` = supplier, `Work Order` = batch, `RMA No` = return, `Response` / `Pass/Fail` / `Machine failure` = test result).
- Comma, semicolon, tab or `|` separated files, UTF-8 or Windows (Excel) encoding, and `.xlsx` files.
- Any ID format (`RM-V100-7`, `WO5001`, `SM3-5000-01` ...), most date formats, numbers with units (`500 kg`).
- Results such as PASS / OK / Accept / -1 / 0 (pass) and FAIL / NG / Reject / 1 (fail).
- Line test files: every extra numeric column is used as a sensor reading.

Each type needs only a few columns (the **Template** button downloads an empty file with all column names):

| Data type | Required | Useful optional columns |
|---|---|---|
| Line tests | result | unit_id, test_time, any sensor columns |
| Suppliers | supplier_id | supplier_name, material, country |
| Raw material lots | lot_no | grn_no, supplier_id, material, received_date, qty_received |
| Receiving inspections | lot_no, result | inspection_date, sample_size, defects_found |
| Production batches | batch_id | batch_type, product_family, line, start_date |
| Batch inputs | batch_id, input_ref | grn_no, qty_used |
| Finished products | serial_no | batch_id, test_unit_id, build_date, ship_status |
| Customer returns | return_id | serial_no, batch_id, return_date, reason |

You can also copy files into `data/raw/` by hand (same file names) and run `python scripts/run_etl.py`.

---

## 6. What the project does (for the viva)

**ETL** (`src/etl.py`): Extract the CSVs, Clean them, Combine them into a lineage graph, Validate the lineage, and Load everything into the database.

**Cleaning** (`src/cleaning.py`): every fix is logged in the `dq_issues` table.
- **Lot ID formats:** `LOT-0042`, `lot0042`, `L42`, `Lot 42` and `LOT_042` all become `LOT-0042`.
- **Re-used lot IDs:** the second receipt with the same number becomes `LOT-0042-R2`.
- **Missing lot IDs:** recovered from the GRN number when possible. Otherwise they are logged as a gap.
- **Ambiguous references:** linked to the latest receipt before the batch date and marked `INFERRED`.
- **Other fixes:** mixed date formats, units inside numbers, bad quantities, duplicate rows, label variants, unknown serial numbers and batch IDs.
- **Line tests (SECOM):** 590 sensor columns, about 4.5% empty. Constant sensors are left out, and each sensor's average for failed vs passed units is stored in `sensor_stats`.
- **Never crashes:** missing files, missing optional columns, unknown codes and bad values are logged, not fatal. If something still fails, the old database is kept and the error is shown.

**Database** (`database/schema.sql`): 13 tables with primary and foreign keys (`line_tests` and `sensor_stats` hold the SECOM test data).
- `batch_inputs` is the **many-to-many link table**: one lot can feed many batches, and one batch can use many lots.
- `lineage_edges` stores the whole graph: LOT → SUB-ASSEMBLY → FINAL BATCH → PRODUCT → RETURN.

**Lineage** (`src/lineage.py`): a **recursive CTE** (`WITH RECURSIVE`) traces forward and backward inside the database.
**NetworkX** checks that it gets the same answer.

**Summary measures**, each with an interpretation on the Overview page:
- inspection acceptance rate
- first-pass yield
- return rate, with returns traced back to the supplier lot
- traceability coverage

**Trace report:** shows the verdict, the graph, the evidence tables and the gaps. You can download it as HTML or CSV.

### Website pages
Each page shows only the essentials. Extra detail sits behind a "+" section that opens on click.

| Page | Shows |
|---|---|
| Overview | the 4 key measures with a short explanation, returns traced to each supplier, weekly first-pass yield |
| Inspections & Returns | lot inspection result by supplier, returns by reason, supplier scorecard (+ suspect lots) |
| Production Line Tests | sensors that differ most on failed units, failure rate by batch (+ sensor table) |
| Lot Trace | pick a lot / batch / product / return, trace status, lineage graph, gaps and evidence tabs, report download |
| Records Explorer | all supporting records of one lot (+ browse and download every cleaned table) |
| Data Quality | what the cleaning fixed, how lot IDs were fixed, lineage gaps (+ warnings and full log) |
| Data Management | upload a CSV / Excel file, see how its columns were matched, rebuild the database, undo or restore |
| SQL Console | saved SQL queries (including the recursive CTE) and your own SELECT queries |

### API endpoints (all GET unless noted)
`/api/health` · `/api/overview` · `/api/ids` · `/api/trace?kind=&id=&direction=` · `/api/trace/report` · `/api/trace/csv` ·
`/api/inspections-returns` · `/api/line-tests` · `/api/lot/{lot_key}` · `/api/table/{name}` · `/api/data-quality` ·
`/api/sql/saved` · `POST /api/sql` · `POST /api/etl` · `/api/datasets` · `POST /api/upload` · `POST /api/restore` · `/api/template/{name}`

### Folder structure
```
lot-traceability-web/
├── api/main.py             # FastAPI: JSON endpoints + serves the website
├── web/                    # the website
│   ├── index.html
│   ├── css/style.css
│   └── js/  config.js, app.js (helpers + router), graph.js (SVG lineage graph), pages.js (7 pages), data.js (upload page), vendor/chart.umd.js
├── src/                    # config, db, intake (flexible CSV reader), cleaning, etl, lineage, metrics, report
├── scripts/                # run_etl.py, prepare_secom.py, generate_lineage_data.py
├── database/schema.sql
├── data/raw/  data/processed/  data/source/secom/ (original real data + SOURCE.md)
├── docs/screenshots/
├── render.yaml
├── requirements.txt
└── .env.example
```

### Common problems
| Problem | Fix |
|---|---|
| `uvicorn` is not recognized | Activate the venv first with `venv\Scripts\activate`. Always start it with `python -m uvicorn ...` |
| `ModuleNotFoundError: src` or `api` | Run the commands from inside the `lot-traceability-web` folder |
| Page says "Could not load data" | The API is not running. Start it with Step 7 |
| Supabase: `password authentication failed` | The password in `DATABASE_URL` is wrong, or you left the `[ ]` brackets in |
| Supabase: connection timeout | Use the **Session pooler** URI, not the "Direct connection" one |
| Website shows old numbers | Click **Refresh data** at the top right |
| Upload says "Could not tell which data type" | Choose the data type in the list yourself and upload again |
| Upload says a required column is missing | Pick the matching column in the box that appears, then click **Upload again** |
