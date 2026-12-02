-- =====================================================================
-- Manufacturing Supplier Lot Traceability - database schema
-- Works on PostgreSQL (Supabase) and SQLite.
-- The ETL runs this file automatically (CREATE TABLE IF NOT EXISTS),
-- you can also paste it into the Supabase SQL Editor and press Run.
-- =====================================================================

CREATE TABLE IF NOT EXISTS suppliers (
    supplier_id     VARCHAR(40) PRIMARY KEY,
    supplier_name   VARCHAR(200) NOT NULL,
    country         VARCHAR(100),
    material        VARCHAR(120),
    uom             VARCHAR(40),
    approved_since  DATE
);

-- one row per physical raw-material lot received at the plant
-- lot_key is the cleaned, unique ID (a re-used lot number gets a suffix, e.g. LOT-0042-R2)
CREATE TABLE IF NOT EXISTS raw_lots (
    lot_key           VARCHAR(40) PRIMARY KEY,
    lot_no            VARCHAR(40) NOT NULL,
    grn_no            VARCHAR(40) UNIQUE,
    supplier_id       VARCHAR(40) REFERENCES suppliers(supplier_id),
    material          VARCHAR(120),
    received_date     DATE,
    qty_received      DOUBLE PRECISION,
    uom               VARCHAR(40),
    storage_location  VARCHAR(40),
    is_reused_id      INTEGER DEFAULT 0,
    inspection_status VARCHAR(40)
);

CREATE TABLE IF NOT EXISTS receiving_inspections (
    inspection_id    VARCHAR(40) PRIMARY KEY,
    lot_key          VARCHAR(40) REFERENCES raw_lots(lot_key),
    lot_ref_raw      VARCHAR(60),
    supplier_id      VARCHAR(40),
    inspection_date  DATE,
    sample_size      INTEGER,
    defects_found    INTEGER,
    defect_rate      DOUBLE PRECISION,
    defect_type      VARCHAR(120),
    result           VARCHAR(40),
    inspector        VARCHAR(120)
);

CREATE TABLE IF NOT EXISTS production_batches (
    batch_id        VARCHAR(40) PRIMARY KEY,
    batch_type      VARCHAR(40),
    product_family  VARCHAR(120),
    line            VARCHAR(40),
    start_date      DATE,
    end_date        DATE,
    planned_qty     INTEGER,
    status          VARCHAR(40)
);

-- many-to-many link table: which input (a lot OR a sub-assembly batch) went into which batch
CREATE TABLE IF NOT EXISTS batch_inputs (
    input_line_id   INTEGER PRIMARY KEY,
    batch_id        VARCHAR(40) REFERENCES production_batches(batch_id),
    input_type      VARCHAR(40),          -- LOT or BATCH
    input_lot_key   VARCHAR(40) REFERENCES raw_lots(lot_key),
    input_batch_id  VARCHAR(40) REFERENCES production_batches(batch_id),
    raw_input_ref   VARCHAR(60),
    grn_no          VARCHAR(40),
    qty_used        DOUBLE PRECISION,
    link_status     VARCHAR(40),          -- CONFIRMED / RECOVERED / INFERRED / UNRESOLVED / MISSING
    operator        VARCHAR(60)
);

CREATE TABLE IF NOT EXISTS finished_products (
    serial_no       VARCHAR(80) PRIMARY KEY,
    batch_id        VARCHAR(80) REFERENCES production_batches(batch_id),
    batch_ref_raw   VARCHAR(120),
    test_unit_id    VARCHAR(80),          -- links the product to its line test (line_tests.unit_id)
    product_family  VARCHAR(200),
    build_date      DATE,
    ship_status     VARCHAR(60),
    customer        VARCHAR(200)
);

-- production line test, one row per tested unit (UCI SECOM data: result PASS / FAIL + 590 sensor readings)
CREATE TABLE IF NOT EXISTS line_tests (
    unit_id          VARCHAR(80) PRIMARY KEY,
    test_time        VARCHAR(60),
    result           VARCHAR(40),          -- PASS or FAIL
    sensors_measured INTEGER,
    missing_pct      DOUBLE PRECISION
);

-- one row per sensor: average reading of passed vs failed units
-- effect_size = |mean_fail - mean_pass| / standard deviation  (bigger = sensor separates failures better)
CREATE TABLE IF NOT EXISTS sensor_stats (
    sensor          VARCHAR(120) PRIMARY KEY,
    units_measured  INTEGER,
    mean_pass       DOUBLE PRECISION,
    mean_fail       DOUBLE PRECISION,
    effect_size     DOUBLE PRECISION,
    missing_pct     DOUBLE PRECISION
);

CREATE TABLE IF NOT EXISTS customer_returns (
    return_id          VARCHAR(40) PRIMARY KEY,
    serial_no          VARCHAR(40) REFERENCES finished_products(serial_no),
    serial_ref_raw     VARCHAR(60),
    batch_id           VARCHAR(40) REFERENCES production_batches(batch_id),
    customer           VARCHAR(160),
    return_date        DATE,
    reason             VARCHAR(120),
    disposition        VARCHAR(60),
    failure_confirmed  VARCHAR(40),
    link_status        VARCHAR(40)
);

-- the traceability graph: LOT -> SUB-ASSEMBLY BATCH -> FINAL BATCH -> PRODUCT -> RETURN
CREATE TABLE IF NOT EXISTS lineage_edges (
    edge_id      INTEGER PRIMARY KEY,
    parent_node  VARCHAR(200) NOT NULL,
    child_node   VARCHAR(200) NOT NULL,
    edge_type    VARCHAR(60),
    qty          DOUBLE PRECISION,
    confidence   VARCHAR(40)
);
CREATE INDEX IF NOT EXISTS ix_edges_parent ON lineage_edges(parent_node);
CREATE INDEX IF NOT EXISTS ix_edges_child  ON lineage_edges(child_node);

CREATE TABLE IF NOT EXISTS validation_results (
    check_id     INTEGER PRIMARY KEY,
    check_name   VARCHAR(120),
    entity_type  VARCHAR(40),
    entity_id    VARCHAR(120),
    node_id      VARCHAR(200),
    severity     VARCHAR(40),
    detail       VARCHAR(600)
);

CREATE TABLE IF NOT EXISTS dq_issues (
    issue_id      INTEGER PRIMARY KEY,
    source_file   VARCHAR(80),
    row_ref       VARCHAR(80),
    column_name   VARCHAR(80),
    issue_type    VARCHAR(80),
    raw_value     VARCHAR(240),
    action_taken  VARCHAR(320),
    severity      VARCHAR(40)
);

CREATE TABLE IF NOT EXISTS etl_runs (
    run_id         INTEGER PRIMARY KEY,
    run_at         VARCHAR(60),
    rows_read      INTEGER,
    rows_loaded    INTEGER,
    dq_issues      INTEGER,
    lineage_gaps   INTEGER
);
