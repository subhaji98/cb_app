"""
Import CSV data into the SQLite database.
Run once: python import_csv.py
"""
import csv, os, sys
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(__file__))
from db import init_db, get_conn, execute, executemany, fetch_one

DATA_DIR = os.path.join(os.path.dirname(__file__), "data")


def run_all():
    init_db()
    print("Database initialized.")
    import_zonal_offices()
    import_outlets()
    import_staff()
    import_asset_categories()
    import_ticket_taxonomy()
    import_spare_parts()
    import_pm_from_before()
    print("All imports complete!")


def import_zonal_offices():
    zones = {"Zonal Office - Bengaluru":"BLR","Zonal Office - Delhi/NCR":"NCR",
             "Zonal Office - Chennai":"CHN","Zonal Office - Hyderabad":"HYD",
             "Zonal Office - Pune":"PUN","Zonal Office - Mumbai":"MUM"}
    for name, city in zones.items():
        execute("INSERT OR IGNORE INTO zonal_offices (name,city) VALUES (?,?)",(name,city))
    print(f"  Zonal offices: {len(zones)}")


def import_outlets():
    fp = os.path.join(DATA_DIR, "outlets.csv")
    if not os.path.exists(fp): print("  [SKIP] outlets.csv"); return
    rows = []
    with open(fp, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            code = (r.get("Outlet Code") or "").strip()
            city = (r.get("City") or "").strip()
            if not code or not city or code=="Outlet Code": continue
            rows.append((code, code, city, _city_to_zone(city), "Active"))
    executemany("INSERT OR IGNORE INTO outlets (code,name,city,zonal_office,status) VALUES (?,?,?,?,?)", rows)
    print(f"  Outlets: {len(rows)}")


def import_staff():
    fp = os.path.join(DATA_DIR, "user_master.csv")
    if not os.path.exists(fp): print("  [SKIP] user_master.csv"); return
    name_to_emp = {}
    raw = []
    with open(fp, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            nm = (r.get("Name") or "").strip()
            emp = (r.get("Employee No") or "").strip()
            if nm and emp: name_to_emp[nm] = emp
            raw.append(r)
    rows = []
    for r in raw:
        emp = _cint(r.get("Employee No", 0))
        if not emp: continue
        rows.append((emp, (r.get("Name") or "").strip(), (r.get("Job title") or "").strip(),
                      (r.get("Department") or "Maintenance").strip(), (r.get("Email") or "").strip(),
                      (r.get("Mobile") or "").strip(), _resolve_zone((r.get("Home") or "").strip()),
                      _cint(name_to_emp.get((r.get("Reports to") or "").strip())) or None))
    executemany("INSERT OR IGNORE INTO maintenance_staff (employee_no,name,job_title,department,email,mobile,zonal_office,reports_to) VALUES (?,?,?,?,?,?,?,?)", rows)
    print(f"  Staff: {len(rows)}")


def import_asset_categories():
    fp = os.path.join(DATA_DIR, "pm_before.csv")
    if not os.path.exists(fp): return
    cats = set()
    with open(fp, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            a = (r.get("Asset") or "").strip()
            if a: cats.add(a)
    for c in cats:
        execute("INSERT OR IGNORE INTO asset_categories (name,department) VALUES (?,?)", (c, "Maintenance"))
    print(f"  Asset categories: {len(cats)}")


def import_ticket_taxonomy():
    fp = os.path.join(DATA_DIR, "ticket_buckets.csv")
    if not os.path.exists(fp): print("  [SKIP]"); return
    rows = []
    with open(fp, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            dept = (r.get("Department") or "").strip()
            if dept: rows.append((dept, (r.get("Category") or "").strip(),
                                  (r.get("Sub Category 1") or "").strip(), (r.get("Sub Category 2") or "").strip()))
    executemany("INSERT INTO ticket_buckets (department,category,sub_category_1,sub_category_2) VALUES (?,?,?,?)", rows)
    print(f"  Ticket taxonomy: {len(rows)}")


def import_spare_parts():
    fp = os.path.join(DATA_DIR, "ticket_buckets.csv")
    if not os.path.exists(fp): return
    rows = []
    with open(fp, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if (r.get("Department") or "").strip() != "Spare Parts": continue
            cat = (r.get("Category") or "").strip()
            s1 = (r.get("Sub Category 1") or "").strip()
            if not s1: continue
            ptype = s1.split(" ",1)[1] if " " in s1 else s1
            rows.append((s1, s1, "Spare Parts", cat, ptype))
    executemany("INSERT OR IGNORE INTO spare_parts (part_code,description,department,category,sub_category_1) VALUES (?,?,?,?,?)", rows)
    print(f"  Spare parts: {len(rows)}")


def import_pm_from_before():
    fp = os.path.join(DATA_DIR, "pm_before.csv")
    if not os.path.exists(fp): print("  [SKIP]"); return
    conn = get_conn()
    tpl_cache = {}; tpl_count = 0; sched_count = 0
    fm = {"monthly":"Monthly","weekly":"Weekly","qtrly":"Qtrly","quarterly":"Qtrly","yearly":"Yearly","6 month":"6 Monthly"}
    fd = {"Weekly":7,"Monthly":30,"Qtrly":91,"6 Monthly":182,"Yearly":365}
    with open(fp, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            outlet = (r.get("Outlet") or "").strip()
            city = (r.get("City") or "").strip()
            asset = (r.get("Asset") or "").strip()
            task = (r.get("Task") or "").strip()
            freq = fm.get((r.get("Freq") or "").strip().lower(), "Monthly")
            last_done = (r.get("Last Done") or "").strip()
            if not outlet or not task or not asset: continue
            ck = (asset, task, freq)
            if ck not in tpl_cache:
                ex = conn.execute("SELECT id FROM pm_templates WHERE asset_category=? AND frequency=?", (asset,freq)).fetchone()
                if ex: tid = ex[0]
                else:
                    conn.execute("INSERT INTO pm_templates (template_name,asset_category,frequency,task_description) VALUES (?,?,?,?)",
                                 (f"{asset} - {task} ({freq})", asset, freq, task))
                    tid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]; tpl_count += 1
                tpl_cache[ck] = tid
            tid = tpl_cache[ck]
            if conn.execute("SELECT id FROM pm_schedules WHERE outlet=? AND template_id=? AND year=2026",(outlet,tid)).fetchone(): continue
            nd = _calc_next_due(freq, last_done, fd)
            zone = _city_to_zone(city)
            st = conn.execute("SELECT employee_no FROM maintenance_staff WHERE zonal_office=? LIMIT 1",(zone,)).fetchone()
            conn.execute("INSERT INTO pm_schedules (outlet,template_id,frequency,next_due_date,status,year,assigned_staff) VALUES (?,?,?,?,?,?,?)",
                         (outlet, tid, freq, nd, "Scheduled" if nd else "Due", 2026, st[0] if st else None))
            sched_count += 1
    conn.commit(); conn.close()
    print(f"  PM templates: {tpl_count}, PM schedules: {sched_count}")


def _calc_next_due(freq, last_done_str, fd):
    if not last_done_str: return date.today().isoformat()
    try:
        p = last_done_str.split("-")
        mm = {"Jan":1,"Feb":2,"Mar":3,"Apr":4,"May":5,"Jun":6,"Jul":7,"Aug":8,"Sep":9,"Oct":10,"Nov":11,"Dec":12}
        y = int(p[2]); y = y+2000 if y<100 else y
        ld = date(y, mm.get(p[1],1), int(p[0]))
        return (ld+timedelta(days=fd.get(freq,30))).isoformat()
    except: return date.today().isoformat()


def _city_to_zone(c):
    return {"BLR":"Zonal Office - Bengaluru","NCR":"Zonal Office - Delhi/NCR",
            "CHN":"Zonal Office - Chennai","HYD":"Zonal Office - Hyderabad",
            "PUN":"Zonal Office - Pune","MUM":"Zonal Office - Mumbai"}.get(c)


def _resolve_zone(h):
    if not h: return None
    if h.startswith("Zonal Office -"): return h
    m = {"Bengaluru":"Zonal Office - Bengaluru","Delhi":"Zonal Office - Delhi/NCR",
         "NCR":"Zonal Office - Delhi/NCR","Chennai":"Zonal Office - Chennai",
         "Hyderabad":"Zonal Office - Hyderabad","Pune":"Zonal Office - Pune","Mumbai":"Zonal Office - Mumbai"}
    for k,v in m.items():
        if k.lower() in h.lower(): return v
    return None


def _cint(v):
    try: return int(v)
    except: return 0


if __name__ == "__main__":
    run_all()
