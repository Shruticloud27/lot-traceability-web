"""
Generate the raw data files in data/raw/.

Creates:
  - suppliers.csv
  - raw_material_lots.csv           (goods receiving)
  - receiving_inspections.csv
  - production_batches.csv
  - batch_inputs.csv                (which lots / sub-batches went into which batch)
  - finished_products.csv
  - customer_returns.csv

The ERP-style files deliberately contain common data problems
(mixed lot ID formats like LOT-0001 / lot0001 / L1, reused and missing
lot IDs, mixed date formats, units inside numbers, duplicates ...)
so that the cleaning step has real work to do.

The products are the REAL tested units in data/raw/line_tests.csv (SECOM, UCI):
one final batch per production day, one finished product per tested unit,
and the real PASS/FAIL result decides which units were scrapped.

Run:  python scripts/prepare_secom.py   (once)
      python scripts/generate_lineage_data.py
"""
from datetime import date, timedelta
from pathlib import Path
import random

import numpy as np
import pandas as pd

RAW = Path(__file__).resolve().parents[1] / "data" / "raw"
RAW.mkdir(parents=True, exist_ok=True)

SEED = 42
rng = np.random.default_rng(SEED)
random.seed(SEED)

START = date(2008, 5, 26)

# ---------------------------------------------------------------- suppliers
SUPPLIERS = [
    ("SUP-01", "Apex Metals", "India", "Steel shaft bar", "kg"),
    ("SUP-02", "Bharat Castings", "India", "Aluminium housing", "pcs"),
    ("SUP-03", "Nordic Seals", "Sweden", "Rubber seal kit", "pcs"),
    ("SUP-04", "Shenzhen Circuits", "China", "Control PCB", "pcs"),
    ("SUP-05", "Precision Bearings", "Germany", "Ball bearing", "pcs"),
    ("SUP-06", "Kaveri Polymers", "India", "Resin compound", "kg"),
]
SUP_BY_MAT = {s[3]: s for s in SUPPLIERS}
# probability that a lot from this supplier is truly defective
BAD_LOT_P = {"SUP-01": 0.06, "SUP-02": 0.30, "SUP-03": 0.10,
             "SUP-04": 0.20, "SUP-05": 0.05, "SUP-06": 0.12}
QTY_RANGE = {"kg": (400, 1200), "pcs": (300, 900)}

LOT_FORMATS = ["LOT-{:04d}"] * 6 + ["lot{:04d}", "L{}", "Lot {}", "LOT_{:03d}", " LOT-{:04d} "]
DATE_FORMATS = ["%Y-%m-%d"] * 4 + ["%d/%m/%Y", "%d-%b-%Y"]


def messy_lot(n):
    return random.choice(LOT_FORMATS).format(n)


def messy_date(d):
    return d.strftime(random.choice(DATE_FORMATS))


def write(df, name):
    df.to_csv(RAW / name, index=False)
    print(f"  {name:<34} {len(df):>5} rows")


def main():
    print("Writing raw files to", RAW)

    # suppliers (one duplicate + inconsistent name case)
    sup = pd.DataFrame(SUPPLIERS, columns=["supplier_id", "supplier_name", "country", "material", "uom"])
    sup["approved_since"] = ["2019-04-01", "2021-07-15", "2018-01-10", "2022-09-01", "2017-06-20", "2020-11-05"]
    sup = pd.concat([sup, sup.iloc[[1]].assign(supplier_name="BHARAT CASTINGS ")], ignore_index=True)
    write(sup, "suppliers.csv")

    # ------------------------------------------------------------ lots
    lots = []  # true (clean) lots
    lot_no = 0
    for mat, s in SUP_BY_MAT.items():
        pass
    mats = list(SUP_BY_MAT)
    for i in range(117):
        lot_no += 1
        mat = mats[i % len(mats)]
        s = SUP_BY_MAT[mat]
        rec = START + timedelta(days=int(i * 1.05) + int(rng.integers(0, 3)))
        lots.append(dict(key=f"LOT-{lot_no:04d}", no=lot_no, sup=s[0], mat=mat, uom=s[4], rec=rec,
                         qty=int(rng.integers(*QTY_RANGE[s[4]])), bad=rng.random() < BAD_LOT_P[s[0]]))
    # re-used lot numbers: a different supplier (or same supplier months later) re-uses an old number
    for reuse_no, mat, rec in [(42, "Control PCB", date(2008, 8, 20)),
                               (77, "Aluminium housing", date(2008, 9, 10)),
                               (15, "Rubber seal kit", date(2008, 8, 5))]:
        s = SUP_BY_MAT[mat]
        lots.append(dict(key=f"LOT-{reuse_no:04d}-R2", no=reuse_no, sup=s[0], mat=mat, uom=s[4], rec=rec,
                         qty=int(rng.integers(*QTY_RANGE[s[4]])), bad=rng.random() < BAD_LOT_P[s[0]]))
    lots.sort(key=lambda x: x["rec"])
    for n, l in enumerate(lots, 1):
        l["grn"] = f"GRN-26-{n:04d}"

    rows = []
    for l in lots:
        qty = str(l["qty"])
        r = random.random()
        if r < 0.15:
            qty = f"{l['qty']} {l['uom']}"
        elif r < 0.18:
            qty = f"{l['qty']:,}"
        rows.append(dict(grn_no=l["grn"], lot_no=messy_lot(l["no"]),
                         supplier_id=random.choice([l["sup"]] * 5 + [l["sup"].lower(), l["sup"].replace("-", "")]),
                         material=l["mat"] if random.random() > 0.1 else l["mat"].upper(),
                         received_date=messy_date(l["rec"]), qty_received=qty, uom=l["uom"],
                         storage_location=random.choice(["RM-A1", "RM-A2", "RM-B1", "RM-B2", "QC-HOLD"])))
    lot_df = pd.DataFrame(rows)
    lot_df.loc[lot_df.sample(2, random_state=1).index, "qty_received"] = ["", "-50"]
    lot_df = pd.concat([lot_df, lot_df.sample(4, random_state=2)], ignore_index=True)  # duplicate rows
    write(lot_df, "raw_material_lots.csv")

    # ------------------------------------------------------------ receiving inspections
    insp = []
    iid = 0
    not_inspected = {lots[30]["key"], lots[88]["key"]}
    for l in lots:
        if l["key"] in not_inspected:
            l["status"] = "NOT INSPECTED"
            continue
        sample = 50 if l["uom"] == "pcs" else 10
        detected = l["bad"] and random.random() < 0.55
        d = l["rec"] + timedelta(days=int(rng.integers(0, 3)))
        if detected:
            defects = int(rng.integers(3, 9))
            res = random.choice(["FAIL", "Rejected", "REJ", "Conditional", "UAI"])
        else:
            defects = int(rng.integers(0, 3)) if l["bad"] else int(rng.integers(0, 2))
            res = random.choice(["PASS"] * 6 + ["Pass", "ACCEPTED", "ok"])
        iid += 1
        dtype = ""
        if defects:
            dtype = {"Aluminium housing": "Porosity", "Rubber seal kit": "Dimension out of tol",
                     "Control PCB": "Solder bridge", "Ball bearing": "Surface pitting",
                     "Steel shaft bar": "Hardness low", "Resin compound": "Viscosity high"}[l["mat"]]
        insp.append(dict(inspection_id=f"INS-{iid:04d}", lot_no=messy_lot(l["no"]), supplier_id=l["sup"],
                         inspection_date=messy_date(d), sample_size=sample, defects_found=defects,
                         defect_type=dtype, result=res,
                         inspector=random.choice(["R. Kulkarni", "S. Iyer", "A. Khan", "P. Desai"])))
        final = {"FAIL": "FAIL", "Rejected": "FAIL", "REJ": "FAIL", "Conditional": "CONDITIONAL", "UAI": "CONDITIONAL"}.get(res, "PASS")
        # some failed lots are sorted by supplier and re-inspected
        if final == "FAIL" and random.random() < 0.4:
            iid += 1
            insp.append(dict(inspection_id=f"INS-{iid:04d}", lot_no=messy_lot(l["no"]), supplier_id=l["sup"],
                             inspection_date=messy_date(d + timedelta(days=4)), sample_size=sample * 2,
                             defects_found=0, defect_type="", result="PASS (after sort)", inspector="QA Lead"))
            final = "PASS"
        l["status"] = final
    insp_df = pd.DataFrame(insp)
    write(insp_df, "receiving_inspections.csv")

    # ------------------------------------------------------------ production batches
    usable = lambda l, d, mat: l["mat"] == mat and l["rec"] <= d - timedelta(days=2) and l["status"] in ("PASS", "CONDITIONAL")

    def pick_lot(mat, d, recent=70):
        cands = [l for l in lots if usable(l, d, mat) and (d - l["rec"]).days <= recent]
        if not cands:
            cands = [l for l in lots if usable(l, d, mat)]
        return random.choice(cands[-4:])

    batches, inputs = [], []
    sa_list = []
    for k in range(24):
        bid = f"SA-{2001 + k}"
        d = date(2008, 7, 12) + timedelta(days=int(k * 3.8))
        batches.append(dict(batch_id=bid, batch_type="SUB-ASSEMBLY", product_family="Housing assembly HA-10",
                            line="L0", start=d, end=d + timedelta(days=1), qty=40))
        used = []
        for mat in ["Aluminium housing", "Rubber seal kit", "Ball bearing"]:
            n_l = 2 if random.random() < 0.25 else 1
            for _ in range(n_l):
                l = pick_lot(mat, d)
                if l["key"] in [u["key"] for u in used]:
                    continue
                used.append(l)
                inputs.append(dict(batch=bid, type="LOT", lot=l, qty=int(rng.integers(20, 60))))
        sa_list.append(dict(id=bid, start=d, lots=used))

    # one final batch per production day of the REAL line test data (SECOM)
    tests = pd.read_csv(RAW / "line_tests.csv", usecols=["unit_id", "test_time", "result"])
    tests["day"] = pd.to_datetime(tests["test_time"]).dt.date
    days = sorted(tests["day"].unique())
    fb_list = []
    for k, d in enumerate(days):
        bid = f"FB-{1001 + k}"
        fam = "Pump controller PC-100" if k % 3 else "Pump controller PC-200"
        line = ["L1", "L2"][k % 2]
        batches.append(dict(batch_id=bid, batch_type="FINAL", product_family=fam, line=line,
                            start=d, end=d, qty=int((tests["day"] == d).sum())))
        used = []
        sas = [s for s in sa_list if s["start"] <= d - timedelta(days=2)][-3:]
        for s in random.sample(sas, min(len(sas), 2 if random.random() < 0.35 else 1)):
            inputs.append(dict(batch=bid, type="BATCH", sub=s["id"], qty=15))
            used.extend(s["lots"])
        for mat in ["Steel shaft bar", "Control PCB", "Resin compound"]:
            l = pick_lot(mat, d)
            used.append(l)
            inputs.append(dict(batch=bid, type="LOT", lot=l, qty=int(rng.integers(5, 40))))
        fb_list.append(dict(id=bid, start=d, line=line, fam=fam, lots=used))

    # ---- inject lineage problems
    lot_by_key = {l["key"]: l for l in lots}
    rejected = [l for l in lots if l["status"] == "FAIL"]
    # (a) rejected lots consumed anyway
    for fb, rl in zip(fb_list[5:7], rejected[:2]):
        inputs.append(dict(batch=fb["id"], type="LOT", lot=rl, qty=10))
        fb["lots"].append(rl)
    # (b) lot used before it was received
    late = [l for l in lots if l["rec"] > fb_list[3]["start"] and l["mat"] == "Steel shaft bar"][0]
    inputs.append(dict(batch=fb_list[3]["id"], type="LOT", lot=late, qty=8))
    # (c) a lot number that does not exist
    inputs.append(dict(batch=fb_list[12]["id"], type="LOT", lot=dict(no=999, grn="", key="LOT-0999"), qty=12))
    # (d) a final batch with no recorded inputs
    orphan = fb_list[24]["id"]
    inputs = [x for x in inputs if x["batch"] != orphan]

    in_rows = []
    for n, x in enumerate(inputs, 1):
        bref = x["batch"]
        r = random.random()
        if r < 0.1:
            bref = bref.lower().replace("-", "")
        elif r < 0.15:
            bref = bref.replace("-", " ")
        if x["type"] == "BATCH":
            in_rows.append(dict(line_no=n, batch_id=bref, input_ref=x["sub"], grn_no="", qty_used=str(x["qty"]),
                                operator=random.choice(["Shift A", "Shift B", "Shift C"])))
            continue
        l = x["lot"]
        grn = l["grn"] if random.random() < 0.6 else ""
        uom = l.get("uom", "pcs")
        q = str(x["qty"]) if random.random() > 0.12 else f"{x['qty']}{uom}"
        in_rows.append(dict(line_no=n, batch_id=bref, input_ref=messy_lot(l["no"]), grn_no=grn, qty_used=q,
                            operator=random.choice(["Shift A", "Shift B", "Shift C"])))
    in_df = pd.DataFrame(in_rows)
    lot_rows = in_df[in_df["input_ref"].str.upper().str.contains("L") & (in_df["grn_no"] != "")].index
    # (e) missing lot IDs: some recoverable through the GRN number, some not
    rec_idx = list(lot_rows[:5])
    in_df.loc[rec_idx, "input_ref"] = random.choice(["", "N/A", "?"])
    lost_idx = in_df[(in_df["grn_no"] == "") & in_df["input_ref"].str.contains(r"\d")
                     & ~in_df["input_ref"].str.upper().str.startswith(("SA", "FB"))].index[3:6]
    in_df.loc[lost_idx, "input_ref"] = ["", "-", "unknown"]
    # (f) reused lot number referenced without GRN -> ambiguous link
    for key in ["LOT-0042-R2", "LOT-0077-R2", "LOT-0015-R2"]:
        l = lot_by_key[key]
        later = [fb for fb in fb_list if fb["start"] > l["rec"] + timedelta(days=3)]
        mat_type = "LOT"
        if l["mat"] in ("Aluminium housing", "Rubber seal kit"):
            sa = [s for s in sa_list if s["start"] > l["rec"] + timedelta(days=3)][0]
            in_df.loc[len(in_df)] = dict(line_no=len(in_df) + 1, batch_id=sa["id"], input_ref=f"L{l['no']}",
                                         grn_no="", qty_used="25", operator="Shift B")
            sa["lots"].append(l)
            for fb in fb_list:
                if any(i["batch"] == fb["id"] and i.get("sub") == sa["id"] for i in inputs if i["type"] == "BATCH"):
                    fb["lots"].append(l)
        else:
            fb = later[0]
            in_df.loc[len(in_df)] = dict(line_no=len(in_df) + 1, batch_id=fb["id"], input_ref=f"lot{l['no']:04d}",
                                         grn_no="", qty_used="12", operator="Shift A")
            fb["lots"].append(l)
    in_df = pd.concat([in_df, in_df.sample(3, random_state=3)], ignore_index=True)
    write(in_df, "batch_inputs.csv")

    b_df = pd.DataFrame([dict(batch_id=b["batch_id"] if random.random() > 0.08 else b["batch_id"].lower(),
                              batch_type=b["batch_type"], product_family=b["product_family"], line=b["line"],
                              start_date=messy_date(b["start"]), end_date=messy_date(b["end"]),
                              planned_qty=b["qty"], status=random.choice(["Closed"] * 8 + ["CLOSED", "closed "]))
                         for b in batches])
    write(b_df, "production_batches.csv")

    # ------------------------------------------------------------ finished products = real tested units
    products = []
    sn = 800000
    fb_by_day = {fb["start"]: fb for fb in fb_list}
    for _, u in tests.iterrows():
        fb = fb_by_day[u["day"]]
        n_bad = sum(1 for l in {x["key"]: x for x in fb["lots"]}.values() if l.get("bad"))
        bad_mats = sorted({l["mat"] for l in fb["lots"] if l.get("bad")})
        sn += 1
        products.append(dict(serial_no=f"SN-{sn}", batch=fb["id"], unit_id=u["unit_id"], fam=fb["fam"],
                             build=u["day"], fail=u["result"] == "FAIL", n_bad=n_bad, bad_mats=bad_mats))

    customers = ["Kirloskar Agro Pumps", "Shakti Irrigation", "AquaFlow Systems", "GreenField Water", "Ganga Pumps Ltd"]
    p_rows = []
    for i, p in enumerate(products):
        p["customer"] = random.choice(customers)
        b = p["batch"]
        if i in (37, 211, 388, 455, 501, 560, 590, 120):
            b = ""
        elif i in (99, 300, 470):
            b = "FB-1099"
        p_rows.append(dict(serial_no=p["serial_no"] if random.random() > 0.05 else p["serial_no"].lower().replace("-", ""),
                           batch_id=b, test_unit_id=p["unit_id"], product_family=p["fam"],
                           build_date=messy_date(p["build"]),
                           ship_status="Scrapped" if p["fail"] else random.choice(["Shipped"] * 9 + ["SHIPPED"]),
                           customer="" if p["fail"] else p["customer"]))
    write(pd.DataFrame(p_rows), "finished_products.csv")

    # ------------------------------------------------------------ customer returns
    REASON = {"Aluminium housing": "Leak at housing", "Rubber seal kit": "Leak at seal",
              "Control PCB": "No power / PCB fault", "Ball bearing": "Noise / vibration",
              "Steel shaft bar": "Shaft wear", "Resin compound": "Potting crack"}
    r_rows, rid = [], 0
    for p in products:
        if p["fail"]:
            continue
        if rng.random() < 0.008 + 0.035 * p["n_bad"]:
            rid += 1
            reason = REASON[random.choice(p["bad_mats"])] if p["bad_mats"] and random.random() < 0.85 \
                else random.choice(["Cosmetic damage", "No fault found"])
            rd = p["build"] + timedelta(days=int(rng.integers(20, 140)))
            serial = p["serial_no"]
            r = random.random()
            if r < 0.15:
                serial = serial.lower().replace("-", "")
            elif r < 0.25:
                serial = serial.replace("-", " ")
            r_rows.append(dict(return_id=f"RMA-{rid:04d}", serial_no=serial, batch_id="", customer=p["customer"],
                               return_date=messy_date(rd), reason=reason if random.random() > 0.2 else reason.upper(),
                               disposition=random.choice(["Replaced", "Repaired", "Credit issued", "replaced"]),
                               failure_confirmed=random.choice(["Y", "Y", "Y", "N"]) if reason != "No fault found" else "N"))
    for extra in [("SN-899999", ""), ("SN-900455", ""), ("", "FB-1012"), ("", "FB-1031")]:
        rid += 1
        r_rows.append(dict(return_id=f"RMA-{rid:04d}", serial_no=extra[0], batch_id=extra[1],
                           customer=random.choice(customers), return_date=messy_date(date(2008, 11, 1) + timedelta(days=rid % 60)),
                           reason=random.choice(["Leak at housing", "Noise / vibration"]), disposition="Replaced",
                           failure_confirmed="Y"))
    ret = pd.DataFrame(r_rows)
    ret = pd.concat([ret, ret.iloc[[2]]], ignore_index=True)
    write(ret, "customer_returns.csv")
    print("Done.")


if __name__ == "__main__":
    main()
